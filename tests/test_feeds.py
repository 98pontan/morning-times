"""Every feed the app ships with still works: the sources in seed.yaml (and so in migrations 0006/0007),
the SVT regional editions a regional section can pick, and Yahoo Finance per stock.

Uses the internet, so it only runs with `pytest --network` (e.g. `pytest --network tests/test_feeds.py`).
Sources added in the app live only in that environment's database and are not checked here; their
fetch errors show under Settings -> Källor.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from src.sections.regions import REGIONS
from src.sources import get_fetcher

SEED = yaml.safe_load((Path(__file__).resolve().parents[1] / "seed.yaml").read_text())
# Stocks to try the per-stock feeds with: a Swedish and a US ticker.
YAHOO_SYMBOLS = ["VOLV-B.ST", "TSM"]
# Ingest skips older items (src/services/ingest.py MAX_AGE); a feed with nothing newer adds nothing.
FRESH = timedelta(days=7)


def _feeds() -> list:
    feeds, seen = [], set()
    for section in SEED["sections"]:
        for source in section.get("sources", []):
            kind = source.get("kind", "rss")
            urls = [source["url"].format(symbol=s) for s in YAHOO_SYMBOLS] if kind == "yahoo" else [source["url"]]
            for url in urls:
                if url not in seen:
                    seen.add(url)
                    feeds.append(pytest.param(kind, url, id=f"{source['name']} {url.split('s=')[-1].split('&')[0] if kind == 'yahoo' else ''}".strip()))
    for region in REGIONS:
        if region.url not in seen:
            seen.add(region.url)
            feeds.append(pytest.param("rss", region.url, id=region.source_name))
    return feeds


@pytest.mark.network
@pytest.mark.parametrize("kind,url", _feeds())
def test_feed_has_recent_articles(kind, url):
    articles = get_fetcher(kind).fetch(url)
    assert articles, f"{url} returned no articles"
    newest = max(a.published_at for a in articles)
    assert newest >= datetime.now(timezone.utc) - FRESH, f"{url}: newest article is from {newest:%Y-%m-%d}"
    assert all(a.url.startswith(("https://", "http://")) and a.title for a in articles)
