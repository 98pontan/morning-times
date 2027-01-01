"""Fetch articles from all enabled sources and tag them with the watch items they mention."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src import metrics
from src.db.database import Database
from src.db.models import Article, Section, Source, WatchItem, utcnow
from src.sections import get_plugin
from src.sources import FETCHERS, get_fetcher

log = logging.getLogger(__name__)

# Older articles are skipped: some feeds (EFN) list months of items, which only fill the database.
MAX_AGE = timedelta(days=7)


@dataclass
class IngestResult:
    sources: int = 0
    new_articles: int = 0
    errors: dict[str, str] = field(default_factory=dict)


class IngestService:
    def __init__(self, db: Database):
        self.db = db

    def run(self) -> IngestResult:
        with self.db.session() as session:
            source_ids = session.scalars(
                select(Source.id).join(Section)
                .where(Source.enabled, Section.enabled)
                .order_by(Section.position, Source.id)
            ).all()

        result = IngestResult(sources=len(source_ids))
        for source_id in source_ids:
            self.run_source(source_id, result)
        metrics.ARTICLES_INGESTED.inc(result.new_articles)
        metrics.INGEST_ERRORS.inc(len(result.errors))
        log.info("Ingest: %d new articles from %d sources (%d errors)",
                 result.new_articles, result.sources, len(result.errors))
        return result

    def run_source(self, source_id: int, result: IngestResult | None = None) -> IngestResult:
        """Fetch one source. One transaction per source, so a broken feed doesn't lose the others."""
        result = result or IngestResult(sources=1)
        with self.db.session() as session:
            source = session.get(Source, source_id)
            try:
                result.new_articles += self._ingest_source(session, source)
                source.last_error = None
            except Exception as exc:
                log.warning("Fetching %s failed: %s", source.url, exc)
                source.last_error = f"{type(exc).__name__}: {exc}"[:2000]
                result.errors[source.name] = source.last_error
            source.last_fetched_at = utcnow()
        return result

    def _ingest_source(self, session, source: Source) -> int:
        section = session.scalar(
            select(Section).where(Section.id == source.section_id).options(selectinload(Section.watch_items))
        )
        fetcher = get_fetcher(source.kind)
        # url -> (article, symbols whose feed listed it)
        fetched: dict[str, tuple] = {}
        if getattr(fetcher, "per_symbol", False):
            symbols = sorted({w.symbol for w in section.watch_items if w.enabled and w.type == "stock" and w.symbol})
            for symbol in symbols:
                for item in fetcher.fetch(source.url.format(symbol=quote(symbol))):
                    fetched.setdefault(item.url, (item, set()))[1].add(symbol)
        else:
            fetched = {item.url: (item, set()) for item in fetcher.fetch(source.url)}
        cutoff = utcnow() - MAX_AGE
        fetched = {url: v for url, v in fetched.items() if v[0].published_at >= cutoff}
        if not fetched:
            return 0
        plugin = get_plugin(section.kind)
        existing = set(session.scalars(
            select(Article.url).where(Article.section_id == section.id, Article.url.in_(list(fetched)))
        ))
        added = 0
        for url, (item, symbols) in fetched.items():
            if url in existing:
                continue
            article = Article(
                section_id=section.id, source_id=source.id, url=item.url, title=item.title,
                summary=item.summary, published_at=item.published_at,
                image_url=item.image_url,
            )
            article.watch_items = _with_stocks(plugin.match(article, section.watch_items), section.watch_items, symbols)
            session.add(article)
            added += 1
        return added


REMATCH_WINDOW = timedelta(days=2)


def _with_stocks(matched: list[WatchItem], items: list[WatchItem], symbols: set[str]) -> list[WatchItem]:
    """Keyword matches plus every enabled stock watch (any user's) with one of these tickers."""
    extra = [w for w in items if w.enabled and w.type == "stock" and w.symbol in symbols and w not in matched]
    return matched + extra


def rematch_section(session, section: Section) -> int:
    """Re-tag a section's recent articles after its watch items changed. Returns articles re-tagged."""
    plugin = get_plugin(section.kind)
    session.refresh(section, ["watch_items"])
    articles = session.scalars(
        select(Article)
        .where(Article.section_id == section.id, Article.published_at >= utcnow() - REMATCH_WINDOW)
        .options(selectinload(Article.watch_items), selectinload(Article.source))
    ).all()
    changed = 0
    for article in articles:
        matched = plugin.match(article, section.watch_items)
        if article.source and getattr(FETCHERS.get(article.source.kind), "per_symbol", False):
            # From a per-stock feed: keep the stock it was fetched for (and other users' watches of it).
            symbols = {w.symbol for w in article.watch_items if w.type == "stock"}
            matched = _with_stocks(matched, section.watch_items, symbols)
        if {w.id for w in matched} != {w.id for w in article.watch_items}:
            article.watch_items = matched
            changed += 1
    return changed
