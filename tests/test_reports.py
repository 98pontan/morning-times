"""Stock alerts with news, news per stock, and report previews."""

import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from src.ai import ReportPreview
from src.db.models import Alert, Section, WatchItem
from src.sections import PLUGINS, EconomySection, report_mode
from src.sections.market import Bar, MarketData, Quote
from src.services.render import report_facts

from tests.conftest import FakeSummarizer

ANALYSTS = {
    "company": {"currency": "SEK", "targetMeanPrice": 120.0, "targetLowPrice": 90.0, "targetHighPrice": 150.0},
    "eps_estimate_coming_quarter": {"avg": 6.16, "low": 5.01, "high": 6.75, "yearAgoEps": 4.73,
                                    "numberOfAnalysts": 6, "currency": "SEK"},
    "recommendations": {"now": {"strongBuy": 3, "buy": 7, "hold": 9, "sell": 1, "strongSell": 1}},
}


class Market(MarketData):
    def __init__(self, quotes=None, earnings=None):
        self.quotes, self.earnings = quotes or {}, earnings or {}

    def quote(self, symbol):
        return self.quotes.get(symbol)

    def next_earnings_date(self, symbol):
        return self.earnings.get(symbol)

    def history(self, symbols, period="2y", interval="1d"):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return {s: [Bar(t=start + timedelta(days=i), close=80 + i / 10) for i in range(300)] for s in symbols}

    def analyst_view(self, symbol):
        return ANALYSTS


class PreviewSummarizer(FakeSummarizer):
    def __init__(self):
        super().__init__()
        self.previews = []

    def report_preview(self, data):
        self.previews.append(data)
        return ReportPreview(headline=f"{data['company']['name']} rapporterar imorgon", intro="Intro.",
                             expectations="Väntat.", analysts="Köp.", outlook="Ljust.", watch_points=["Marginalen"])


def _volvo(services) -> WatchItem:
    with services.db.session() as session:
        return session.scalar(select(WatchItem).where(WatchItem.symbol == "VOLV-B.ST"))


def _set_report_preview(services, mode="analysis"):
    with services.db.session() as session:
        item = session.scalar(select(WatchItem).where(WatchItem.symbol == "VOLV-B.ST"))
        item.settings = {**item.settings, "report_alert": mode}


# ---- price-move alerts ----------------------------------------------------------------------

def test_weekend_check_does_not_alert_fridays_move_again():
    friday, sunday = date(2026, 12, 18), date(2026, 12, 20)
    market = Market({"VOLV-B.ST": Quote("VOLV-B.ST", 110, 100, "SEK", as_of=friday)})
    section = Section(slug="e", name="E", kind="economy", settings={"move_threshold_pct": 5})
    item = WatchItem(id=1, type="stock", name="Volvo", symbol="VOLV-B.ST", settings={}, enabled=True)
    on_friday = EconomySection(market, today=lambda: friday).check_alerts(section, [item])
    on_sunday = EconomySection(market, today=lambda: sunday).check_alerts(section, [item])
    assert [a.dedup_key for a in on_friday] == [a.dedup_key for a in on_sunday] == ["move:VOLV-B.ST:2026-12-18:up"]
    assert on_friday[0].subject == "Volvo +10.0% today"
    assert on_sunday[0].subject == "Volvo +10.0% on 2026-12-18"


def test_report_alert_choice_decides_between_nothing_notice_and_analysis():
    today = date(2026, 11, 10)
    market = Market(earnings={"VOLV-B.ST": date(2026, 11, 11)})
    section = Section(slug="e", name="E", kind="economy", settings={})
    plugin = EconomySection(market, today=lambda: today)

    def item(settings):
        return WatchItem(id=1, type="stock", name="Volvo", symbol="VOLV-B.ST", settings=settings, enabled=True)

    assert [a.kind for a in plugin.check_alerts(section, [item({})])] == ["earnings"]  # notice by default
    assert [a.kind for a in plugin.check_alerts(section, [item({"report_alert": "notice"})])] == ["earnings"]
    assert plugin.check_alerts(section, [item({"report_alert": "none"})]) == []
    assert plugin.check_alerts(section, [item({"report_alert": "analysis"})]) == []  # the preview email instead
    assert report_mode(item({"report_preview": True})) == "analysis"  # 0.2.4 setting
    assert report_mode(item({"report_alert": "odd"})) == "notice"


def test_price_move_alert_lists_the_stocks_news(env, monkeypatch):
    client, services = env
    client.post("/api/jobs/ingest")
    monkeypatch.setattr(PLUGINS["economy"], "market", Market({
        "VOLV-B.ST": Quote("VOLV-B.ST", 90, 100, "SEK"), "ERIC-B.ST": Quote("ERIC-B.ST", 90, 100, "SEK")}))
    services.alerts.run()
    with services.db.session() as session:
        bodies = {a.subject: a.body for a in session.scalars(select(Alert).where(Alert.kind == "stock_move"))}
    volvo = next(b for s, b in bodies.items() if s.startswith("Volvo"))
    ericsson = next(b for s, b in bodies.items() if s.startswith("Ericsson"))
    assert "Related news:\n- Volvo lämnar vinstvarning (Test, 9/10) https://example.com/volvo" in volvo
    assert "No news about the stock" in ericsson  # "Ericssonfonden" is not about Ericsson
    html = services.notifier.sent[-1][2]
    assert "• Volvo lämnar vinstvarning" in html


# ---- news for one stock ---------------------------------------------------------------------

def test_articles_and_lead_filtered_by_stock(env):
    client, _ = env
    client.post("/api/jobs/ingest")
    volvo = client.get("/api/articles?section=ekonomi&symbol=VOLV-B.ST").json()
    assert [a["title"] for a in volvo] == ["Volvo lämnar vinstvarning"]
    assert client.get("/api/articles?section=ekonomi&symbol=ERIC-B.ST").json() == []
    assert client.get("/api/lead?section=ekonomi&symbol=VOLV-B.ST").json()["article"]["title"] == "Volvo lämnar vinstvarning"
    assert client.get("/api/lead?section=ekonomi&symbol=ERIC-B.ST").json() is None


# ---- report previews ------------------------------------------------------------------------

def _reports(services, summarizer, earnings, today):
    services.reports.summarizer = summarizer
    services.reports.market = Market(earnings=earnings)
    services.reports.today = lambda: today
    return services.reports


def test_report_preview_sent_once_before_the_report(env):
    client, services = env
    client.post("/api/jobs/ingest")
    today = date(2026, 11, 10)
    summarizer = PreviewSummarizer()
    reports = _reports(services, summarizer, {"VOLV-B.ST": date(2026, 11, 11), "ERIC-B.ST": date(2026, 11, 11)}, today)

    assert reports.run() == 0  # a short notice by default, no analysis
    _set_report_preview(services, "none")
    assert reports.run() == 0
    _set_report_preview(services)
    assert reports.run() == 1  # only Volvo has it on
    assert reports.run() == 0  # once per report

    data = summarizer.previews[0]
    assert data["report_date"] == "2026-11-11" and data["days_until_report"] == 1
    assert data["analysts"] == ANALYSTS and data["price"]["last"] is not None
    assert [n["title"] for n in data["news"]] == ["Volvo lämnar vinstvarning"]
    subject, text, html = services.notifier.sent[-1]
    assert subject == "Volvo rapporterar imorgon"
    assert "Köp / behåll / sälj" in html and "10 / 9 / 2" in html and "Marginalen" in html
    assert "Väntad vinst/aktie: 6,16 SEK (i fjol 4,73)" in text
    with services.db.session() as session:
        assert session.scalar(select(Alert.kind).where(Alert.kind == "report_preview")) == "report_preview"


def test_report_preview_waits_until_the_notice_period(env):
    _, services = env
    _set_report_preview(services)
    reports = _reports(services, PreviewSummarizer(), {"VOLV-B.ST": date(2026, 11, 20)}, date(2026, 11, 10))
    assert reports.run() == 0
    reports.market = Market(earnings={"VOLV-B.ST": date(2026, 11, 9)})  # already published
    assert reports.run() == 0


def test_report_preview_without_ai_sends_the_numbers(env):
    _, services = env
    _set_report_preview(services)
    reports = _reports(services, FakeSummarizer(), {"VOLV-B.ST": date(2026, 11, 10)}, date(2026, 11, 10))
    assert reports.run() == 1  # FakeSummarizer has no report_preview: the rules text is sent
    subject, text, _ = services.notifier.sent[-1]
    assert subject == "Volvo rapporterar 2026-11-10"
    assert "6,16 SEK (spann 5,01–6,75, 6 analytiker)" in text and "Riktkurs i snitt 120 SEK" in text


def test_send_report_preview_now(env):
    client, services = env
    summarizer = PreviewSummarizer()
    _reports(services, summarizer, {}, date(2026, 11, 10))
    volvo = _volvo(services)
    assert client.post(f"/api/watch-items/{volvo.id}/report-preview").status_code == 202
    for _ in range(100):
        if services.notifier.sent:
            break
        time.sleep(0.05)
    assert services.notifier.sent[-1][0] == "Volvo rapporterar imorgon"
    assert summarizer.previews[0]["report_date"] is None  # no date known: written anyway

    sections = client.get("/api/sections").json()
    lokalt = next(s for s in sections if s["slug"] == "lokalt")
    region = client.get(f"/api/sections/{lokalt['id']}/watch-items").json()[0]
    assert client.post(f"/api/watch-items/{region['id']}/report-preview").status_code == 422


def test_report_facts_come_from_the_data_not_the_ai():
    facts = dict(report_facts({"report_date": "2026-11-11", "price": {"last": 100.0, "returns_pct": {"ytd": 12.34}},
                               "analysts": ANALYSTS}))
    assert facts == {
        "Rapportdag": "2026-11-11",
        "Kurs": "100,00 SEK (+12,3 % i år)",
        "Riktkurs (snitt)": "120,00 SEK (+20 %)",
        "Köp / behåll / sälj": "10 / 9 / 2",
        "Väntad vinst/aktie": "6,16 SEK (i fjol 4,73)",
    }


# ---- feeds ------------------------------------------------------------------------------------

def _yahoo_article(symbol, title, age=timedelta(minutes=10)):
    from src.sources import FetchedArticle
    return FetchedArticle(f"https://finance.yahoo.com/{symbol}/{abs(hash(title))}", title, "", datetime.now(timezone.utc) - age)


def test_yahoo_feed_fetched_per_stock_and_tagged_with_it(env, monkeypatch):
    from src.sources import YAHOO_FINANCE_URL, YahooFinanceFetcher
    client, services = env
    fetched = []

    def fetch(self, url):
        fetched.append(url)
        if "VOLV-B.ST" in url:
            # Neither names Volvo; the second is also in Ericsson's feed.
            return [_yahoo_article("v", "Truck orders surge in Europe"), _yahoo_article("x", "Nordic markets rally")]
        return [_yahoo_article("x", "Nordic markets rally")]

    monkeypatch.setattr(YahooFinanceFetcher, "fetch", fetch)
    eko = next(s for s in client.get("/api/sections").json() if s["slug"] == "ekonomi")
    source = client.post(f"/api/sections/{eko['id']}/sources",
                         json={"name": "Yahoo Finance", "url": YAHOO_FINANCE_URL, "kind": "yahoo"}).json()
    services.ingest.run_source(source["id"])
    assert sorted(fetched) == [YAHOO_FINANCE_URL.format(symbol=s) for s in ("ERIC-B.ST", "VOLV-B.ST")]

    def watched():
        return {a["title"]: sorted(a["watched"]) for a in client.get("/api/articles?section=ekonomi").json()
                if a["source"] == "Yahoo Finance"}

    assert watched() == {"Truck orders surge in Europe": ["Volvo"], "Nordic markets rally": ["Ericsson", "Volvo"]}
    assert [a["title"] for a in client.get("/api/articles?section=ekonomi&symbol=VOLV-B.ST").json()
            if a["source"] == "Yahoo Finance"] == ["Truck orders surge in Europe", "Nordic markets rally"]
    # Changing watch items re-tags by keyword; the stock an article was fetched for stays.
    client.post(f"/api/sections/{eko['id']}/watch-items", json={"type": "keyword", "name": "Riksbanken"})
    assert watched()["Truck orders surge in Europe"] == ["Volvo"]


def test_old_feed_items_are_skipped(env, monkeypatch):
    from src.sources import RssFetcher
    client, services = env
    monkeypatch.setattr(RssFetcher, "fetch", lambda self, url: [
        _yahoo_article("a", "Nytt", timedelta(hours=2)), _yahoo_article("b", "Från i våras", timedelta(days=200))])
    client.post("/api/jobs/ingest")
    titles = {a["title"] for a in client.get("/api/articles?hours=720&limit=500").json()}
    assert "Nytt" in titles and "Från i våras" not in titles
