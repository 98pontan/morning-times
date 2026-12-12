"""Pick the lead story at the top of a section: the biggest news in the time window, with a picture.

The score builds on the same importance rating (1-10) that decides alerts. For articles about the
reader's watches that is how much the news matters to them; for the rest it is the general news value
(see RATING_SYSTEM). On top of that:
- coverage: a story that several sources run is usually the big one (up to +2),
- the reader follows something in it (+1),
- it has a picture (+0.5), so a lead looks like a lead when the choice is otherwise close.
Ties go to the newest article.
"""

from __future__ import annotations

import html
import logging
import re
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser

from src.db.models import Article, utcnow
from src.sources import USER_AGENT, clean_text, is_web_url

log = logging.getLogger(__name__)

UNRATED_IMPORTANCE = 3  # not rated yet (the rating job runs every 30 minutes)
MAX_COVERAGE_BONUS = 2.0
WATCHED_BONUS = 1.0
IMAGE_BONUS = 0.5
PAGE_TIMEOUT_SECONDS = 4.0
PAGE_MAX_BYTES = 768 * 1024  # og: tags are in <head>; never read a whole huge page

_WORD = re.compile(r"\w+")
# Common words that say nothing about which story it is.
_STOPWORDS = frozenset("""
och att det som för med till den har inte från ett var kan efter när han hon de om på av är en
sig vill nya nytt efter under över inför mellan mot utan alla också bara efter sedan just där här
får fick ska skulle blir blev kommer kom vara varit även medan vilka vilket enligt säger sade
the and for with from that this have has was were will are not but after over into about says
nyheter nyheterna nyhet dagen dagens natten nattens morgonen kvällen kvällens veckan veckans live
senaste just idag igår imorgon today news latest
januari februari mars april juni juli augusti september oktober november december
måndag tisdag onsdag torsdag fredag lördag söndag
""".split())


def title_words(title: str) -> frozenset[str]:
    return frozenset(w for w in (m.lower() for m in _WORD.findall(title))
                     if len(w) >= 4 and w not in _STOPWORDS and not w.isdigit())


def same_story(a: frozenset[str], b: frozenset[str]) -> bool:
    """Two headlines about the same event: at least two telling words shared, and half of all of them.

    Strict on purpose: a name is often two words ("Ebba Busch"), and two different stories about the same
    person must not count as one. A missed match only costs the coverage bonus.
    """
    shared = len(a & b)
    return shared >= 2 and shared / len(a | b) >= 0.5


@dataclass
class Lead:
    article: Article
    score: float
    related: list[Article] = field(default_factory=list)  # the same story from other sources


def pick_lead(candidates: list[Article], pool: list[Article], watched_ids: set[int]) -> Lead | None:
    """The best lead among `candidates`. `pool` is all recent articles (all sections), for coverage.

    `watched_ids` are the articles about the viewer's own watches.
    """
    if not candidates:
        return None
    words = {a.id: title_words(a.title) for a in pool}
    for a in candidates:
        words.setdefault(a.id, title_words(a.title))

    best: Lead | None = None
    for article in candidates:
        mine = words[article.id]
        related: dict[str, Article] = {}  # one per source; the article's own source doesn't count
        if mine:
            for other in pool:
                if other.id == article.id or other.url == article.url or other.source_id == article.source_id:
                    continue
                name = other.source.name if other.source else str(other.source_id)
                if name not in related and same_story(mine, words[other.id]):
                    related[name] = other
        score = (
            (article.importance if article.importance is not None else UNRATED_IMPORTANCE)
            + min(MAX_COVERAGE_BONUS, float(len(related)))
            + (WATCHED_BONUS if article.id in watched_ids else 0.0)
            + (IMAGE_BONUS if article.image_url else 0.0)
        )
        if best is None or (score, article.published_at) > (best.score, best.article.published_at):
            best = Lead(article, score, sorted(related.values(), key=lambda a: a.published_at, reverse=True))
    return best


# ---- picture from the article page --------------------------------------------------------

class _MetaParser(HTMLParser):
    """Collects <meta property/name=... content=...> from the page head."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        a = dict(attrs)
        key = (a.get("property") or a.get("name") or "").lower()
        if key and a.get("content") and key not in self.meta:
            self.meta[key] = a["content"]

    def handle_endtag(self, tag):
        if tag == "head":
            raise _HeadDone


class _HeadDone(Exception):
    pass


@dataclass
class PageMeta:
    image_url: str | None = None
    description: str | None = None


def parse_page_meta(page: str) -> PageMeta:
    parser = _MetaParser()
    try:
        parser.feed(page)
    except _HeadDone:
        pass
    m = parser.meta
    image = next((html.unescape(u).strip() for u in (m.get("og:image:secure_url"), m.get("og:image"),
                                                      m.get("twitter:image")) if u), None)
    description = m.get("og:description") or m.get("description")
    return PageMeta(
        image_url=image[:1024] if is_web_url(image) else None,
        description=clean_text(description)[:2000] if description else None,
    )


def fetch_page_meta(url: str) -> PageMeta:
    """og:image and og:description of an article page. Paywalled pages still have them in <head>."""
    if not is_web_url(url):
        return PageMeta()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=PAGE_TIMEOUT_SECONDS) as response:
        if "html" not in response.headers.get("Content-Type", "text/html"):
            return PageMeta()
        raw = response.read(PAGE_MAX_BYTES)
        charset = response.headers.get_content_charset() or "utf-8"
    return parse_page_meta(raw.decode(charset, errors="replace"))


def ensure_image(article: Article, fetch=None) -> None:
    """Read the article page once when it becomes a lead: its og:image is usually large (feeds often
    carry thumbnails), and its description is often longer than the feed's, so the lead reads like an
    article. The feed's picture stays when the page has none or cannot be read; either way the page
    is only tried once.
    """
    if article.page_checked_at is not None:
        return
    try:
        meta = (fetch or fetch_page_meta)(article.url)
    except Exception as exc:
        log.info("Could not read %s for a picture: %s", article.url, exc)
        meta = PageMeta()
    article.page_checked_at = utcnow()
    article.image_url = meta.image_url or article.image_url
    if meta.description and len(meta.description) > len(article.summary or ""):
        article.summary = meta.description
