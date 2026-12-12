from datetime import datetime, timedelta, timezone

from src.db.models import Article
from src.services import lead as lead_module
from src.services.lead import PageMeta, ensure_image, parse_page_meta, pick_lead, same_story, title_words
from src.sources import RssFetcher

NOW = datetime(2026, 12, 12, 8, tzinfo=timezone.utc)


def art(id, title, importance=None, source_id=1, image=None, minutes_ago=0, url=None):
    return Article(id=id, title=title, summary="", url=url or f"https://example.com/{id}", source_id=source_id,
                   importance=importance, image_url=image, published_at=NOW - timedelta(minutes=minutes_ago))


def test_rss_images_from_media_enclosure_and_img():
    feed = """<?xml version="1.0"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel><title>T</title>
<item><title>A</title><link>https://e.se/a</link><media:content url="https://img.e.se/a.jpg" medium="image"/></item>
<item><title>B</title><link>https://e.se/b</link><enclosure url="https://img.e.se/b.jpg" type="image/jpeg" length="1"/></item>
<item><title>C</title><link>https://e.se/c</link><description>&lt;img src="https://img.e.se/c.jpg"&gt; Text</description></item>
<item><title>D</title><link>https://e.se/d</link><enclosure url="https://e.se/d.mp3" type="audio/mpeg" length="1"/></item>
</channel></rss>"""
    assert [a.image_url for a in RssFetcher.parse(feed)] == [
        "https://img.e.se/a.jpg", "https://img.e.se/b.jpg", "https://img.e.se/c.jpg", None]


def test_same_story_ignores_filler_words():
    a = title_words("Ebba Busch blir utrikesminister")
    assert same_story(a, title_words("Klart: Ebba Busch ny utrikesminister i regeringen"))
    assert not same_story(a, title_words("Ebba Busch kritiserar elpriset"))  # same person, other story
    # Daily round-ups share only dates and filler words.
    assert not same_story(title_words("Nyheter från dagen: 11 december"), title_words("Nattens nyheter 11 december"))


def test_lead_prefers_importance_then_coverage_then_watched():
    busch = art(1, "Ebba Busch blir utrikesminister", importance=9, source_id=1)
    quiz = art(2, "Veckans nyhetsquiz", importance=2, source_id=1, image="https://img/q.jpg")
    budget = art(3, "Regeringen lägger fram vårbudgeten", importance=8, source_id=1)
    elsewhere = [art(10, "Ebba Busch ny utrikesminister", source_id=2), art(11, "Busch tar över som utrikesminister", source_id=3)]
    lead = pick_lead([busch, quiz, budget], [busch, quiz, budget, *elsewhere], watched_ids=set())
    assert lead.article is busch and lead.score == 11  # 9 + two other sources
    assert {a.id for a in lead.related} == {10, 11}

    # A watched story gets a nudge, and an unrated article counts as ordinary news.
    lead = pick_lead([art(4, "Volvo bygger fabrik", importance=7), art(5, "Kort om vädret")], [], watched_ids={4})
    assert lead.article.id == 4 and lead.score == 8


def test_lead_tie_goes_to_newest():
    old, new = art(1, "Gammal nyhet", importance=6, minutes_ago=90), art(2, "Färsk nyhet", importance=6)
    assert pick_lead([old, new], [], set()).article is new


def test_page_meta_and_ensure_image_once():
    page = """<html><head><meta property="og:image" content="https://img.dn.se/busch.jpg?w=1200&amp;h=630">
<meta property="og:description" content="Kristdemokraternas partiledare tar över UD efter regeringsombildningen.">
</head><body><meta property="og:image" content="https://wrong.jpg"></body></html>"""
    meta = parse_page_meta(page)
    assert meta.image_url == "https://img.dn.se/busch.jpg?w=1200&h=630"

    article = art(1, "Ebba Busch blir utrikesminister")
    calls = []
    ensure_image(article, fetch=lambda url: calls.append(url) or meta)
    ensure_image(article, fetch=lambda url: calls.append(url) or meta)
    assert article.image_url == meta.image_url and len(calls) == 1
    assert article.summary.startswith("Kristdemokraternas")

    # The page's picture replaces a feed thumbnail; when the page fails the thumbnail stays, and it is not retried.
    thumb = art(2, "Sajt som inte svarar", image="https://img/thumb-240.jpg")
    ensure_image(thumb, fetch=lambda url: (_ for _ in ()).throw(TimeoutError("slow")))
    assert thumb.image_url == "https://img/thumb-240.jpg" and thumb.page_checked_at is not None
    ensure_image(thumb, fetch=lambda url: calls.append(url) or meta)
    assert len(calls) == 1


def test_lead_endpoint(env, monkeypatch):
    client, services = env
    monkeypatch.setattr(lead_module, "fetch_page_meta", lambda url: PageMeta("https://img.example.com/x.jpg"))
    assert client.get("/api/lead?section=ekonomi").json() is None
    client.post("/api/jobs/ingest")
    services.alerts._market_alerts = lambda: 0
    client.post("/api/jobs/alerts")  # FakeSummarizer: 9 for the profit warning, 3 for the rest

    body = client.get("/api/lead?section=ekonomi").json()
    assert body["article"]["title"] == "Volvo lämnar vinstvarning"
    assert body["article"]["watched"] == ["Volvo"]
    assert body["article"]["image_url"] == "https://img.example.com/x.jpg"
    # Only the lead's page is looked up; the list shows the picture once it is known.
    by_title = {a["title"]: a["image_url"] for a in client.get("/api/articles?section=ekonomi").json()}
    assert by_title == {"Volvo lämnar vinstvarning": "https://img.example.com/x.jpg",
                        "Regn i Göteborg hela veckan": None, "Ericssonfonden delar ut stipendier": None}
