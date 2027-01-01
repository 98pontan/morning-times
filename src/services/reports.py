"""Report previews: an AI-written email before a watched company publishes its quarterly report.

Turned on per stock (watch item settings.report_alert = "analysis"). Sent once per report, on the day the
report is `earnings_notice_days` (section setting, default 1) or fewer days away, at scheduler.report_time.
The email covers what the market expects for the quarter, what analysts think (consensus, price
targets, rating changes), the longer-term outlook and recent news. Analyst data comes from Yahoo Finance.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src import metrics
from src.ai import ReportPreview, Summarizer, SummarizerError
from src.db.database import Database
from src.db.models import Alert, Section, User, WatchItem, utcnow
from src.notifier import Notifier
from src.sections.base import report_mode
from src.sections.market import MarketData, YFinanceMarketData
from src.services.alerts import related_articles
from src.services.market import build_row
from src.services.render import Renderer
from src.settings import Settings

log = logging.getLogger(__name__)

NEWS_WINDOW = timedelta(days=21)
NEWS_LIMIT = 12


class ReportService:
    def __init__(self, db: Database, summarizer: Summarizer, notifier: Notifier, settings: Settings,
                 renderer: Renderer, market: MarketData | None = None, default_alerts: bool = True):
        self.db = db
        self.summarizer = summarizer
        self.notifier = notifier
        self.settings = settings
        self.renderer = renderer
        self.market = market or YFinanceMarketData()
        self.default_alerts = default_alerts

    def today(self) -> date:
        return datetime.now(ZoneInfo(self.settings.scheduler.timezone)).date()

    def run(self) -> int:
        """Send the previews that are due. Returns how many were sent."""
        today = self.today()
        sent = 0
        with self.db.session() as session:
            sections = session.scalars(
                select(Section).where(Section.enabled, Section.kind == "economy")
                .options(selectinload(Section.watch_items))
            ).all()
            report_dates: dict[str, date | None] = {}
            previews: dict[str, tuple[ReportPreview, str, dict]] = {}  # one AI text per symbol and run
            for section in sections:
                notice_days = int(section.settings.get("earnings_notice_days", 1))
                for item in section.watch_items:
                    if not self._wanted(item):
                        continue
                    if item.symbol not in report_dates:
                        report_dates[item.symbol] = self._report_date(item.symbol)
                    report_date = report_dates[item.symbol]
                    if report_date is None or not 0 <= (report_date - today).days <= notice_days:
                        continue
                    key = self._key(item.owner_id, f"report:{item.symbol}:{report_date.isoformat()}")
                    if session.scalar(select(Alert.id).where(Alert.dedup_key == key)):
                        continue
                    if item.symbol not in previews:
                        previews[item.symbol] = self._write(session, item, report_date, today)
                    if self._send(session, item, key, *previews[item.symbol]):
                        sent += 1
        if sent:
            log.info("Report previews: %d sent", sent)
        return sent

    def start(self, item_id: int) -> None:
        """Write and email a preview for one stock now, whatever the report date (the "send now" button)."""
        def work():
            try:
                with self.db.session() as session:
                    item = session.get(WatchItem, item_id)
                    if item is None or not item.symbol:
                        return
                    today = self.today()
                    preview = self._write(session, item, self._report_date(item.symbol), today)
                    self._send(session, item, self._key(item.owner_id, f"report-now:{item.symbol}:{utcnow().isoformat()}"),
                               *preview)
            except Exception:
                log.exception("Report preview for watch item %s failed", item_id)

        threading.Thread(target=work, name=f"report-{item_id}", daemon=True).start()

    # ---- helpers ------------------------------------------------------------------------

    def _wanted(self, item: WatchItem) -> bool:
        return (item.enabled and item.type == "stock" and bool(item.symbol)
                and report_mode(item) == "analysis"
                and (item.owner_id is not None or self.default_alerts))

    @staticmethod
    def _key(owner_id: int | None, key: str) -> str:
        return (key if owner_id is None else f"u{owner_id}:{key}")[:256]

    def _report_date(self, symbol: str) -> date | None:
        try:
            return self.market.next_earnings_date(symbol)
        except Exception:
            log.warning("No report date for %s", symbol, exc_info=True)
            return None

    def collect(self, session, item: WatchItem, report_date: date | None, today: date) -> dict:
        """Everything the AI gets: dates, price development, analyst data and recent news."""
        data: dict = {
            "today": today.isoformat(),
            "today_weekday": today.strftime("%A"),
            "report_date": report_date.isoformat() if report_date else None,
            "report_weekday": report_date.strftime("%A") if report_date else None,
            "days_until_report": (report_date - today).days if report_date else None,
            "company": {"name": item.name, "symbol": item.symbol},
        }
        try:
            bars = self.market.history([item.symbol], "2y", "1d").get(item.symbol, [])
        except Exception:
            log.warning("No price history for %s", item.symbol, exc_info=True)
            bars = []
        if bars:
            row = build_row(item.name, item.symbol, bars)
            data["price"] = {
                "last": round(row.last, 2) if row.last else None,
                "as_of": row.as_of.date().isoformat() if row.as_of else None,
                "change_last_day_pct": _round(row.change_pct),
                "returns_pct": {k: _round(v) for k, v in row.returns.items()},
                "high_52w": _round(row.high_52w), "low_52w": _round(row.low_52w),
            }
        try:
            data["analysts"] = self.market.analyst_view(item.symbol)
        except Exception:
            log.warning("No analyst data for %s", item.symbol, exc_info=True)
            data["analysts"] = {}
        data["news"] = [
            {"title": a.title, "summary": a.summary[:300], "source": a.source.name if a.source else "",
             "published": a.published_at.date().isoformat(), "importance": a.importance}
            for a in related_articles(session, item.id, utcnow() - NEWS_WINDOW, NEWS_LIMIT)
        ]
        return data

    def _write(self, session, item: WatchItem, report_date: date | None, today: date) -> tuple[ReportPreview, str, dict]:
        data = self.collect(session, item, report_date, today)
        try:
            return self.summarizer.report_preview(data), self.summarizer.name, data
        except (SummarizerError, NotImplementedError):
            log.exception("Writing the report preview for %s with AI failed; sending the numbers only", item.symbol)
            return rules_preview(data), "rules", data

    def _send(self, session, item: WatchItem, key: str, preview: ReportPreview, generator: str, data: dict) -> bool:
        recipients = None
        if item.owner_id is not None:
            user = session.get(User, item.owner_id)
            if not user or not user.email:
                log.warning("User %s has no email; skipping the report preview for %s", item.owner_id, item.symbol)
                return False
            recipients = [user.email]
        try:
            self.notifier.send(preview.headline, self.renderer.report_text(preview, data),
                               self.renderer.report_html(preview, data, generator), recipients=recipients)
        except Exception:
            metrics.EMAIL_FAILURES.labels("report").inc()
            log.exception("Sending the report preview for %s failed; will retry next run", item.symbol)
            return False
        metrics.EMAILS_SENT.labels("report").inc()
        now = utcnow()
        # Recorded as an alert: it shows in the alert list and is not sent twice.
        session.add(Alert(dedup_key=key, kind="report_preview", subject=preview.headline[:512],
                          body=preview.intro, watch_item_id=item.id, user_id=item.owner_id,
                          created_at=now, sent_at=now))
        session.flush()
        log.info("Report preview for %s sent (%s)", item.symbol, generator)
        return True


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _sv(value: float | None, digits: int = 1) -> str:
    return "–" if value is None else f"{value:.{digits}f}".replace(".", ",")


def rules_preview(data: dict) -> ReportPreview:
    """Without AI: the key numbers in plain sentences."""
    name = data["company"]["name"]
    when = data["report_date"] or "ett datum som inte är känt än"
    company = data["analysts"].get("company", {})
    eps = data["analysts"].get("eps_estimate_coming_quarter", {})
    recs = data["analysts"].get("recommendations", {}).get("now", {})
    currency = company.get("currency", "")
    expectations = (f"Analytikerna väntar sig en vinst per aktie på {_sv(eps.get('avg'), 2)} {currency} "
                    f"(spann {_sv(eps.get('low'), 2)}–{_sv(eps.get('high'), 2)}, {eps.get('numberOfAnalysts', '?')} analytiker), "
                    f"mot {_sv(eps.get('yearAgoEps'), 2)} för ett år sedan." if eps else "Inga analytikerprognoser finns för kvartalet.")
    analysts = (f"Köp: {recs.get('strongBuy', 0) + recs.get('buy', 0)}, behåll: {recs.get('hold', 0)}, "
                f"sälj: {recs.get('sell', 0) + recs.get('strongSell', 0)}. Riktkurs i snitt {_sv(company.get('targetMeanPrice'), 0)} "
                f"{currency} (från {_sv(company.get('targetLowPrice'), 0)} till {_sv(company.get('targetHighPrice'), 0)})."
                if recs or company.get("targetMeanPrice") else "Ingen analytikerkonsensus finns.")
    return ReportPreview(
        headline=f"{name} rapporterar {when}",
        intro=f"{name} ({data['company']['symbol']}) publicerar sin rapport {when}. Texten är skriven utan AI.",
        expectations=expectations,
        analysts=analysts,
        outlook=f"P/E framåt: {_sv(company.get('forwardPE'))}." if company.get("forwardPE") else "",
        watch_points=[n["title"] for n in data["news"][:4]],
    )


__all__ = ["ReportService", "rules_preview"]
