"""HTML and plain-text rendering for emails (and later the frontend)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.ai import BriefContent, ReportPreview
from src.sections.weather import local_text

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


class Renderer:
    def __init__(self):
        self.env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))

    def brief_html(self, day: date, brief: BriefContent, articles: dict[int, dict],
                   section_names: dict[str, str], generator: str, weather: dict | None = None) -> str:
        note = "with Claude" if generator == "claude" else "from headlines (AI summaries are off)"
        return self.env.get_template("brief.html").render(
            day=day.isoformat(), brief=brief, articles=articles,
            section_names=section_names, generator_note=note, weather=weather, local_text=_local_text,
            temp=_temp,
        )

    @staticmethod
    def brief_text(day: date, brief: BriefContent, articles: dict[int, dict], weather: dict | None = None) -> str:
        lines = [f"The Morning Times · {day.isoformat()}", "", brief.headline, ""]
        if brief.intro:
            lines += [brief.intro, ""]
        if weather and (weather["places"] or weather["warnings"]):
            lines += ["VÄDER", ""]
            for p in weather["places"]:
                if p["error"]:
                    continue
                lines.append(f"{p['name']}: {p['symbol_text']}, {_temp(p['min_temp'])} till {_temp(p['max_temp'])}, "
                             f"{p['precipitation'] or 0:.1f} mm")
            for w in weather["warnings"]:
                lines.append(f"! {w['level_name']}: {w['event']}, {w['area_name']} "
                             f"({_local_text(w['start'])} – {_local_text(w['end'])})")
            lines.append("")
        for section in brief.sections:
            lines += [section.title.upper(), ""]
            if section.summary:
                lines += [section.summary, ""]
            for h in section.highlights:
                a = articles.get(h.article_id)
                if a:
                    lines.append(f"- {h.text} ({a['url']})")
            lines.append("")
        return "\n".join(lines)

    def alerts_html(self, subject: str, alerts: list) -> str:
        return self.env.get_template("alerts.html").render(subject=subject, alerts=alerts)

    def report_html(self, preview: ReportPreview, data: dict, generator: str) -> str:
        note = "Skrivet utan AI." if generator == "rules" else f"Skrivet med AI ({generator}) utifrån siffrorna nedan."
        return self.env.get_template("report.html").render(p=preview, data=data, facts=report_facts(data),
                                                           generator_note=note)

    @staticmethod
    def report_text(preview: ReportPreview, data: dict) -> str:
        lines = [f"The Morning Times · Inför rapporten · {data['company']['name']}", "", preview.headline, "",
                 preview.intro, ""]
        lines += [f"{label}: {value}" for label, value in report_facts(data)] + [""]
        for title, text in (("FÖRVÄNTNINGARNA", preview.expectations), ("VAD ANALYTIKERNA TYCKER", preview.analysts),
                            ("FRAMTIDSUTSIKTER", preview.outlook)):
            if text:
                lines += [title, "", text, ""]
        if preview.watch_points:
            lines += ["ATT HÅLLA KOLL PÅ", ""] + [f"- {p}" for p in preview.watch_points] + [""]
        lines.append("Analytikerdata från Yahoo Finance. Information, inte investeringsråd.")
        return "\n".join(lines)


def _num(value, digits: int = 2) -> str:
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def report_facts(data: dict) -> list[tuple[str, str]]:
    """The key numbers shown above the AI text, straight from the data (never from the AI)."""
    facts = []
    company = data.get("analysts", {}).get("company", {})
    currency = company.get("currency", "")
    if data.get("report_date"):
        facts.append(("Rapportdag", data["report_date"]))
    price = data.get("price") or {}
    if price.get("last") is not None:
        ytd = price.get("returns_pct", {}).get("ytd")
        facts.append(("Kurs", f"{_num(price['last'])} {currency}" + (f" ({ytd:+.1f} % i år)".replace(".", ",") if ytd is not None else "")))
    if company.get("targetMeanPrice") and price.get("last"):
        upside = (company["targetMeanPrice"] / price["last"] - 1) * 100
        facts.append(("Riktkurs (snitt)", f"{_num(company['targetMeanPrice'])} {currency} ({upside:+.0f} %)"))
    recs = data.get("analysts", {}).get("recommendations", {}).get("now")
    if recs:
        buy, sell = recs.get("strongBuy", 0) + recs.get("buy", 0), recs.get("sell", 0) + recs.get("strongSell", 0)
        facts.append(("Köp / behåll / sälj", f"{buy} / {recs.get('hold', 0)} / {sell}"))
    eps = data.get("analysts", {}).get("eps_estimate_coming_quarter", {})
    if eps.get("avg") is not None:
        facts.append(("Väntad vinst/aktie", f"{_num(eps['avg'])} {eps.get('currency', currency)}"
                      + (f" (i fjol {_num(eps['yearAgoEps'])})" if eps.get("yearAgoEps") is not None else "")))
    return facts


def _temp(value: float | None) -> str:
    return "–" if value is None else f"{round(value):d}°"


def _local_text(value: str | None) -> str:
    return local_text(datetime.fromisoformat(value)) if value else "?"
