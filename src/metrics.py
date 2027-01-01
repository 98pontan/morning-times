"""Prometheus metrics, served at /metrics (inside the cluster only; the UI proxies just /api).

Counters count events in this process (they restart at 0 with the pod; Grafana uses increase()).
Gauges that must survive restarts are read from the database on every scrape (DatabaseCollector).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from prometheus_client import REGISTRY, Counter
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select

log = logging.getLogger(__name__)

IMPORTANT = 8  # importance (1-10) that counts as an important story

EMAILS_SENT = Counter("morning_times_emails_sent", "Emails sent", ["kind"])  # kind: brief, alert, report
EMAIL_FAILURES = Counter("morning_times_email_failures", "Emails that could not be sent", ["kind"])
BRIEFS = Counter("morning_times_briefs", "Briefs written, by who wrote them", ["generator"])
AI_REQUESTS = Counter("morning_times_ai_requests", "AI requests", ["provider", "method", "result"])
ARTICLES_INGESTED = Counter("morning_times_articles_ingested", "New articles stored")
INGEST_ERRORS = Counter("morning_times_ingest_errors", "Feeds that could not be fetched")
ALERTS_CREATED = Counter("morning_times_alerts_created", "Alerts created")


class DatabaseCollector:
    """Numbers from the database, computed when Prometheus scrapes."""

    def __init__(self):
        self.db = None

    def collect(self):
        if self.db is None:
            return
        from src.db.models import Article, Brief, Section, utcnow

        try:
            with self.db.session() as session:
                since = utcnow() - timedelta(hours=24)
                rows = session.execute(
                    select(Section.slug, func.count(Article.id), func.count(Article.id).filter(Article.importance >= IMPORTANT))
                    .join(Article, Article.section_id == Section.id)
                    .where(Article.published_at >= since)
                    .group_by(Section.slug)
                ).all()
                last_brief = session.scalar(select(func.max(Brief.created_at)))
                last_sent = session.scalar(select(func.max(Brief.sent_at)))
                last_article = session.scalar(select(func.max(Article.fetched_at)))
        except Exception:
            log.exception("Reading metrics from the database failed")
            return

        articles = GaugeMetricFamily("morning_times_articles_24h", "Articles published in the last 24 h", labels=["section"])
        important = GaugeMetricFamily(
            "morning_times_important_articles_24h",
            f"Articles from the last 24 h rated {IMPORTANT}/10 or higher", labels=["section"])
        for slug, total, top in rows:
            articles.add_metric([slug], total)
            important.add_metric([slug], top)
        yield articles
        yield important
        for name, doc, value in (
            ("morning_times_last_brief_timestamp_seconds", "When the newest brief was written", last_brief),
            ("morning_times_last_brief_sent_timestamp_seconds", "When a brief was last emailed", last_sent),
            ("morning_times_last_article_timestamp_seconds", "When the newest article was fetched", last_article),
        ):
            if value is not None:
                yield GaugeMetricFamily(name, doc, value=value.timestamp())


_collector = DatabaseCollector()
REGISTRY.register(_collector)


def watch_database(db) -> None:
    """Point the database metrics at the app's database (the last app created wins, e.g. in tests)."""
    _collector.db = db
