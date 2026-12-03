"""Edition versions (several builds a day), the built-in feed reader, and puzzle cards."""

import asyncio
import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from daily_brief import feeds as reader
from daily_brief.generators import GeneratorState
from daily_brief.generators import feeds as feeds_gen
from daily_brief.generators.puzzle import puzzle_card
from daily_brief.models import Edition, edition_id
from daily_brief.store import Store

TZ = ZoneInfo("America/New_York")
WED = datetime(2026, 12, 2, 6, 30, tzinfo=TZ)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "paper.db")


def run(coro):
    return asyncio.run(coro)


# --- versions ---------------------------------------------------------------------------------------------------


def test_edition_ids():
    assert edition_id("2026-12-02") == "2026-12-02" and edition_id("2026-12-02", 1) == "2026-12-02"
    assert edition_id("2026-12-02", 3) == "2026-12-02-v3"
    ed = Edition.from_dict({"date": "2026-12-02", "title": "T", "headline": "H", "cards": [], "unknown": 1})
    assert ed.version == 1 and ed.id == "2026-12-02"


def test_versions_in_the_store(store):
    assert store.next_edition_version("2026-12-02") == 1
    store.save_edition({"date": "2026-12-01", "cards": []})
    store.save_edition({"date": "2026-12-02", "cards": [], "headline": "first"})
    assert store.next_edition_version("2026-12-02") == 2
    store.save_edition({"date": "2026-12-02", "version": 2, "cards": [], "headline": "second"})
    assert store.get_edition()["headline"] == "second"
    assert store.get_edition("2026-12-02")["headline"] == "second"  # a date means its latest version
    assert store.get_edition("2026-12-02-v1")["headline"] == "first"
    assert store.get_edition("2026-12-02-v2")["headline"] == "second"
    assert store.get_edition("2026-12-02-v9") is None
    assert store.edition_dates() == ["2026-12-01", "2026-12-02", "2026-12-02-v2"]
    assert [e.get("version", 1) for e in store.list_editions()] == [2, 1, 1]
    store.save_edition({"date": "2026-12-02", "version": 2, "cards": [], "headline": "rerun"})  # --only rerun
    assert len(store.list_editions()) == 3 and store.get_edition()["headline"] == "rerun"


def test_versions_migration_keeps_old_editions(tmp_path):
    """A database from before versions (editions keyed by date) keeps every edition under the same id."""
    from daily_brief import store as store_mod

    db = tmp_path / "paper.db"
    con = sqlite3.connect(db)
    con.executescript(store_mod.MIGRATIONS[0])
    con.execute("INSERT INTO editions VALUES ('2026-11-30', '{\"date\": \"2026-11-30\", \"cards\": []}', NULL, 'x')")
    con.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT)")
    con.execute("INSERT INTO schema_migrations VALUES (1, 'x')")
    con.commit()
    con.close()
    s = Store(db)
    assert s.get_edition("2026-11-30")["date"] == "2026-11-30" and s.edition_dates() == ["2026-11-30"]
    assert s.next_edition_version("2026-11-30") == 2


# --- the feed reader ------------------------------------------------------------------------------------------

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Example Blog</title>
<item><title>Newest post</title><link>https://example.com/3</link><guid>3</guid>
  <pubDate>Wed, 02 Dec 2026 10:00:00 GMT</pubDate><description>Third &lt;b&gt;post&lt;/b&gt;.</description></item>
<item><title>Middle post</title><link>https://example.com/2</link><guid>2</guid>
  <pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate><description>Second post.</description></item>
<item><title>Old post</title><link>https://example.com/1</link><guid>1</guid>
  <pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate><description>First post.</description></item>
</channel></rss>"""

OPML = """<?xml version="1.0"?><opml version="2.0"><body>
<outline text="Tech"><outline text="Example" title="Example Blog" type="rss" xmlUrl="https://example.com/feed"/>
<outline text="Other" xmlUrl="https://other.org/rss"/></outline>
<outline text="Dup" xmlUrl="https://example.com/feed"/></body></opml>"""


def test_parse_opml_and_merge():
    feeds = reader.parse_opml(OPML)
    assert feeds == [{"name": "Example Blog", "url": "https://example.com/feed"},
                     {"name": "Other", "url": "https://other.org/rss"}]
    merged, added = reader.merge_subscriptions([{"name": "", "url": "https://other.org/rss"}], feeds)
    assert added == 1 and [f["url"] for f in merged] == ["https://other.org/rss", "https://example.com/feed"]
    with pytest.raises(ValueError):
        reader.parse_opml("not xml <")


def test_parse_feed_items():
    items = reader.parse_feed(RSS, "https://example.com/feed")
    assert [i["title"] for i in items] == ["Newest post", "Middle post", "Old post"]
    assert items[0]["feed_title"] == "Example Blog" and items[0]["summary"] == "Third post ."
    assert items[0]["published"].startswith("2026-12-02T10:00")


def test_unread_and_printed(store):
    items = reader.parse_feed(RSS, "https://example.com/feed")
    assert store.add_feed_items(items) == 3 and store.add_feed_items(items) == 0
    unread = store.unread_feed_items(["https://example.com/feed"])
    assert [i["title"] for i in unread] == ["Newest post", "Middle post", "Old post"]
    ids = {i["title"]: i["id"] for i in unread}
    store.mark_feed_items_printed([ids["Newest post"]], "2026-12-02")
    # The next edition skips it; rebuilding the same edition can print it again.
    assert [i["title"] for i in store.unread_feed_items(edition="2026-12-02-v2")] == ["Middle post", "Old post"]
    assert len(store.unread_feed_items(edition="2026-12-02")) == 3
    # Rebuilding that edition and printing something else releases the first pick.
    store.mark_feed_items_printed([ids["Middle post"]], "2026-12-02")
    assert [i["title"] for i in store.unread_feed_items(edition="x")] == ["Newest post", "Old post"]
    store.mark_feed_items_read([ids["Old post"]])
    assert [i["title"] for i in store.unread_feed_items(edition="x")] == ["Newest post"]
    assert [i["title"] for i in store.unread_feed_items(since="2026-12-02T00:00:00+00:00", edition="x")] == \
        ["Newest post"]


class FakeResponse:
    def __init__(self, text, status=200, ctype="application/rss+xml"):
        self.text, self.status_code, self.headers, self.url = text, status, {"content-type": ctype}, "https://x"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHttp:
    async def get(self, url, timeout=None):
        if url.endswith("/feed"):
            return FakeResponse(RSS)
        if url.endswith("/broken"):
            return FakeResponse("", 500)
        return FakeResponse("<html><body><p>Article body for " + url + ".</p></body></html>", ctype="text/html")


class FakeImages:
    async def from_url(self, url, crop=True):
        return None

    async def og_image(self, url):
        return None


def _ctx(store, edition, **opts):
    class Ctx:
        section = "Your feeds"
        options = {**feeds_gen.DEFAULT_OPTIONS, "ai_pick": False, "max_age_hours": 24 * 3650,
                   "feeds": [{"name": "", "url": "https://example.com/feed"}, {"name": "B", "url": "https://b/broken"}],
                   **opts}
        now = WED
        http = FakeHttp()
        images = FakeImages()
        state = GeneratorState(store, "section.80-your-feeds")
        cfg = {}
        notes: list = []
        log = staticmethod(lambda m: None)

    Ctx.edition = edition
    return Ctx()


def test_feeds_generator_without_ai(store, monkeypatch):
    async def fake_article(http, url):
        return f"Whole text of {url}.\nSecond paragraph."

    monkeypatch.setattr(reader, "article", fake_article)
    ctx = _ctx(store, "2026-12-02", full_articles=1, summaries=1, headlines=5)
    cards = run(feeds_gen.build(ctx))
    assert [c.title for c in cards] == ["Newest post", "Middle post", "Also in your feeds"]
    assert "Whole text of https://example.com/3." in cards[0].body and cards[0].items == ["Example Blog"]
    assert cards[1].kind == "brief" and cards[1].body == "Second post."
    assert cards[2].items == ["[Old post](https://example.com/1) (Example Blog)"]
    assert any("feed B" in n for n in ctx.notes)  # one broken feed is a note, not a failure
    # A second edition the same day has nothing left; rebuilding the first prints the same again.
    assert run(feeds_gen.build(_ctx(store, "2026-12-02-v2"))) == []
    assert [c.title for c in run(feeds_gen.build(_ctx(store, "2026-12-02", full_articles=1, summaries=1)))][:2] == \
        ["Newest post", "Middle post"]


def test_feeds_generator_ai_pick(store, monkeypatch):
    async def fake_article(http, url):
        return f"Text of {url}."

    async def fake_pick(cfg, items, full, summaries, interests="", feed_notes=None):
        by = {i["title"]: i["id"] for i in items}
        return [by["Old post"]], [by["Newest post"]]

    async def fake_summarize(cfg, texts, max_words=900):
        return {i: "A two sentence summary. It says things." for i in texts}

    monkeypatch.setattr(reader, "article", fake_article)
    monkeypatch.setattr(reader, "pick", fake_pick)
    monkeypatch.setattr(reader, "summarize", fake_summarize)
    cards = run(feeds_gen.build(_ctx(store, "2026-12-02", ai_pick=True, full_articles=1, summaries=1, headlines=0)))
    assert [(c.title, c.kind) for c in cards] == [("Old post", "card"), ("Newest post", "brief")]
    assert cards[1].body == "A two sentence summary. It says things."
    # The unpicked item stays unread for the next edition.
    assert [i["title"] for i in store.unread_feed_items(edition="2026-12-03")] == ["Middle post"]


def test_ai_that_picks_nothing_still_fills_the_slots(store, monkeypatch):
    async def fake_article(http, url):
        return f"Text of {url}."

    async def lazy_pick(*a, **k):
        return [], []

    async def no_summaries(*a, **k):
        return {}

    monkeypatch.setattr(reader, "article", fake_article)
    monkeypatch.setattr(reader, "pick", lazy_pick)
    monkeypatch.setattr(reader, "summarize", no_summaries)
    cards = run(feeds_gen.build(_ctx(store, "2026-12-02", ai_pick=True, full_articles=2, summaries=1, headlines=0)))
    assert [(c.title, c.kind) for c in cards] == [("Newest post", "card"), ("Middle post", "card"), ("Old post", "brief")]


def test_allocate_respects_feed_modes():
    items = [{"id": 1, "feed_url": "a"}, {"id": 2, "feed_url": "h"}, {"id": 3, "feed_url": "f"},
             {"id": 4, "feed_url": "s"}, {"id": 5, "feed_url": "a"}, {"id": 6, "feed_url": "f"}]
    modes = {"a": "auto", "h": "headlines", "f": "full", "s": "summary"}
    # Always-full feeds take the article slots first; the AI can't put a headlines-only item anywhere but headlines.
    assert reader.allocate(items, modes, [2, 5], [2, 1], 2, 2, 5) == ([3, 6], [1, 4], [2, 5])
    # With slots to spare, AI picks come next, then the newest that each mode allows.
    assert reader.allocate(items, modes, [5], [], 3, 1, 0) == ([3, 6, 5], [4], [])  # summary feeds fill summaries first
    assert reader.allocate(items, modes, [], [], 9, 0, 0) == ([3, 6, 1, 5], [], [])


def test_pick_passes_feed_notes(monkeypatch):
    seen = {}

    async def fake_ask(cfg, prompt):
        seen["prompt"] = prompt
        return {"full": [1], "summarize": []}

    monkeypatch.setattr(reader, "_ask", fake_ask)
    monkeypatch.setattr(reader, "_client", lambda cfg: (object(), "m"))
    items = [{"id": 1, "feed_title": "gbatemp", "title": "Switch homebrew", "summary": ""}]
    run(reader.pick({}, items, 1, 0, "", {"gbatemp": "Switch homebrew and emulation; skip GTA rumours"}))
    assert "From gbatemp: Switch homebrew and emulation; skip GTA rumours" in seen["prompt"]


def test_feed_mode_headlines_only(store, monkeypatch):
    async def fake_article(http, url):
        return "Text."

    monkeypatch.setattr(reader, "article", fake_article)
    ctx = _ctx(store, "2026-12-02", full_articles=2, summaries=2, headlines=5,
               feeds=[{"name": "", "url": "https://example.com/feed", "mode": "headlines"}])
    cards = run(feeds_gen.build(ctx))
    assert [c.title for c in cards] == ["Also in your feeds"] and len(cards[0].items) == 3


def test_pick_validates_model_ids(monkeypatch):
    async def fake_ask(cfg, prompt):
        return {"full": [2, "2", 99, "x"], "summarize": [2, 3, 1]}

    monkeypatch.setattr(reader, "_ask", fake_ask)
    monkeypatch.setattr(reader, "_client", lambda cfg: (object(), "m"))
    items = [{"id": i, "feed_title": "F", "title": f"T{i}", "summary": ""} for i in (1, 2, 3)]
    assert run(reader.pick({}, items, 1, 1)) == ([2], [3])


def test_no_model_means_no_pick(monkeypatch):
    monkeypatch.setattr(reader, "_client", lambda cfg: (None, None))
    assert run(reader.pick({}, [], 1, 1)) is None and run(reader.summarize({}, {1: "x"})) == {}


# --- puzzles --------------------------------------------------------------------------------------------------


def test_puzzle_cards_are_centred_blocks():
    for kind in ("ladder", "anagrams", "cryptogram"):
        c = puzzle_card("Puzzle", date(2026, 12, 2), kind)
        assert c.kind == "puzzle" and c.items
    crypto = puzzle_card("Puzzle", date(2026, 12, 2), "cryptogram")
    assert all(len(line.strip("*")) <= 22 or " " not in line.strip("*") for line in crypto.items)
