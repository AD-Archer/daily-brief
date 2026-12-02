import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from kindle_update import intake
from kindle_update.builtin_tools import parse_ddg
from kindle_update.conditions import ConditionContext, days_match, evaluate, parse_days, real_meetings, validate
from kindle_update.editor import load_pages, load_sections, pages_for_day
from kindle_update.generators import GeneratorState
from kindle_update.generators.clippings import build as build_clippings, cap_words
from kindle_update.health import summarize
from kindle_update.markers import compare, mark_changes
from kindle_update.models import Card, Edition
from kindle_update.reuse import config_hash, dated_args, digest, record, replay
from kindle_update.store import Store

TZ = ZoneInfo("America/New_York")
WED = datetime(2026, 12, 2, 6, 30, tzinfo=TZ)
SAT = datetime(2026, 12, 5, 6, 30, tzinfo=TZ)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "paper.db")


def run(coro):
    return asyncio.run(coro)


# --- days and conditions -------------------------------------------------------------------------------------


def test_days_specs():
    assert parse_days(None) is None and parse_days("daily") is None
    assert parse_days("weekdays") == {0, 1, 2, 3, 4}
    assert parse_days(["sat", "Sunday"]) == {5, 6}
    assert parse_days("mon, wed") == {0, 2}
    assert days_match("weekends", SAT.date()) and not days_match("weekends", WED.date())
    with pytest.raises(ValueError):
        parse_days(["funday"])


ITIN = {"stays": [
    {"place": "Dublin, Ireland", "from": "2026-12-09", "to": "2026-12-12", "status": "confirmed"},
    {"place": "Paris", "from": "2026-12-03", "to": "2026-12-04", "status": "dismissed"},
]}


def test_trip_within_days_ignores_dismissed():
    cx = ConditionContext(now=WED, itinerary=ITIN)
    assert run(evaluate({"trip_within_days": 3}, cx)) == (False, "no trip within 3 days")
    ok, reason = run(evaluate({"trip_within_days": 7}, cx))
    assert ok and "Dublin" in reason
    # Already away counts too.
    assert run(evaluate({"trip_within_days": 0}, ConditionContext(now=datetime(2026, 12, 10, tzinfo=TZ), itinerary=ITIN)))[0]


EVENTS = [
    {"summary": "Office Hours (Euan)", "start": "2026-12-02T16:00:00.000Z", "end": "2026-12-02T17:00:00.000Z", "uid": "a"},
    {"summary": "Holiday", "start": "2026-12-02", "end": "2026-12-03", "uid": "b"},
    {"summary": "Focus time", "start": "2026-12-02T14:00:00.000Z", "end": "2026-12-02T15:00:00.000Z", "uid": "c"},
    {"summary": "Design review", "start": "2026-12-02T18:00:00.000Z", "end": "2026-12-02T19:00:00.000Z", "uid": "d",
     "status": "CANCELLED"},
    {"summary": "Old recurring", "start": "2026-06-23T13:00:00.000Z", "end": "2026-06-23T14:00:00.000Z", "uid": "e"},
    {"summary": "Conference day", "start": "2026-12-02T05:00:00.000Z", "end": "2026-12-03T05:00:00.000Z", "uid": "f"},
]


def test_real_meetings_filters_noise():
    assert real_meetings(EVENTS, WED.date(), TZ, exclude=["office hours"]) == []
    planning = {"summary": "Planning with Sam", "start": "2026-12-02T20:00:00Z", "end": "2026-12-02T20:30:00Z", "uid": "g"}
    got = real_meetings(EVENTS + [planning, dict(planning)], WED.date(), TZ, exclude=["office hours"])
    assert [e["summary"] for e in got] == ["Planning with Sam"]  # deduplicated
    assert [e["summary"] for e in real_meetings(EVENTS, WED.date(), TZ)] == ["Office Hours (Euan)"]


def test_meeting_today_and_combinators():
    calls = []

    async def fetch(server, calendars, skip):
        calls.append((server, skip))
        return EVENTS

    cx = ConditionContext(now=WED, itinerary=ITIN, fetch_events=fetch, default_skip_calendars=["NBA"])
    assert run(evaluate({"meeting_today": {"exclude": ["office hours"]}}, cx)) == (False, "no meetings today")
    ok, reason = run(evaluate({"meeting_today": True}, cx))
    assert ok and "Office Hours" in reason
    assert len(calls) == 1 and calls[0] == ("homeserver", ["NBA"])  # fetched once per build

    assert run(evaluate({"any": [{"trip_within_days": 3}, {"weekday": "weekdays"}]}, cx))[0]
    assert not run(evaluate({"all": [{"trip_within_days": 7}, {"weekday": ["sat"]}]}, cx))[0]
    assert run(evaluate({"not": {"weekday": "weekends"}}, cx))[0]
    assert not run(evaluate({"day_of_month": [1]}, cx))[0]
    assert run(evaluate({"day_of_month": [-1]}, ConditionContext(now=datetime(2026, 12, 31, tzinfo=TZ))))[0]
    # several keys = all must hold, the reason names the one that failed
    assert run(evaluate({"weekday": "weekdays", "trip_within_days": 2}, cx)) == (False, "no trip within 2 days")


def test_meeting_today_without_calendar_is_false():
    ok, reason = run(evaluate({"meeting_today": True}, ConditionContext(now=WED)))
    assert not ok and "calendar unavailable" in reason


def test_validate_rejects_unknown_conditions():
    validate({"any": [{"trip_within_days": 7}, {"meeting_today": {"exclude": ["x"]}}]})
    with pytest.raises(ValueError):
        validate({"raining": True})


def test_sections_and_pages_load_days(store):
    store.put_section("10-a", {"title": "A", "weekdays": ["mon"]}, "a")
    store.put_section("20-b", {"title": "B", "days": "weekends", "when": {"trip_within_days": 7},
                               "reuse_if_unchanged": False}, "b")
    a, b = load_sections(store)
    assert a.weekdays == ["mon"] and b.days == "weekends" and b.when == {"trip_within_days": 7}
    assert not b.reuse_if_unchanged and a.reuse_if_unchanged
    store.put_section("30-c", {"title": "C", "when": {"bogus": 1}}, "c")
    with pytest.raises(ValueError, match="30-c"):
        load_sections(store)

    store.set_doc("pages", [{"id": "work", "title": "Work", "days": "weekdays"},
                            {"id": "sports", "title": "Sports", "lead_on": "weekends"}])
    pages = load_pages(store)
    assert pages[0]["days"] == "weekdays"
    assert [p["id"] for p in pages_for_day(pages, SAT.date())] == ["sports", "work"]
    assert [p["id"] for p in pages_for_day(pages, WED.date())] == ["work", "sports"]


def test_front_page_note_knows_weekends():
    from kindle_update.editor import _weekly_note

    assert "weekend" in _weekly_note(SAT) and "weekday" in _weekly_note(WED)


# --- reuse ---------------------------------------------------------------------------------------------------


def test_config_hash_ignores_placement_only():
    meta = {"title": "Work", "tools": ["x"], "order": 30, "page": "work"}
    h = config_hash(meta, "brief", "m")
    assert h == config_hash({**meta, "order": 31, "page": "day", "when": {"trip_within_days": 1}}, "brief", "m")
    assert h != config_hash(meta, "brief changed", "m")
    assert h != config_hash(meta, "brief", "other-model")
    assert h != config_hash({**meta, "tools": ["y"]}, "brief", "m")


def test_replay_detects_changes():
    calls = [record("github.search_issues", {"q": "is:open"}, "3 issues"), record("hs.stats", {}, "42")]
    results = {"github.search_issues": "3 issues", "hs.stats": "42"}

    async def call(name, args):
        return results.get(name)

    assert run(replay(calls, call)) == (True, "2 tool results unchanged")
    results["hs.stats"] = "43"
    assert run(replay(calls, call)) == (False, "hs.stats returned new data")
    del results["hs.stats"]
    assert run(replay(calls, call))[0] is False
    assert run(replay([], call)) == (False, "the last run made no tool calls")
    assert run(replay([record("a.b", {}, "TOOL ERROR: x")], call))[0] is False


def test_result_digest_ignores_volatile_fields():
    from kindle_update.reuse import result_digest

    a = '{"generated_at": "2026-12-02T07:41:49Z", "stats": {"ships": 4}}'
    b = '{"generated_at": "2026-12-02T07:41:53Z", "stats": {"ships": 4}}'
    assert result_digest(a) == result_digest(b)
    assert result_digest(a) != result_digest(b.replace("4", "5"))
    assert result_digest('{"v": 1, "seq": 9}', ["seq"]) == result_digest('{"v": 1, "seq": 10}', ["seq"])
    assert result_digest("Report\ngenerated at: 07:41:49\n3 items") == result_digest("Report\ngenerated at: 07:42:00\n3 items")


def test_dated_args():
    assert dated_args([{"args": {"start": "2026-12-02T00:00:00"}}])
    assert not dated_args([{"args": {"q": "is:pr is:open"}}])
    assert digest("a") == digest("a") != digest("b")


def test_store_keeps_runs_for_reuse(store):
    store.add_section_run({"build_id": "b1", "date": "2026-12-01", "slug": "30-work", "status": "ok",
                           "calls": [record("a.b", {}, "x")], "output": [{"title": "T"}], "config_hash": "h"})
    store.add_section_run({"build_id": "b2", "date": "2026-12-02", "slug": "30-work", "status": "failed"})
    last = store.last_section_run("30-work")
    assert last["config_hash"] == "h" and last["output"] == [{"title": "T"}] and last["calls"][0]["tool"] == "a.b"
    assert [r["status"] for r in store.section_runs(since_date="2026-12-02")] == ["failed"]


# --- change markers ------------------------------------------------------------------------------------------


def test_change_markers():
    prev = [Card("Work", "PR #12 needs review", "Alice asked for review on the auth fix.", origin="30-work"),
            Card("Work", "Deploy Friday", "Release train leaves at 3pm.", origin="30-work"),
            Card("Front", "Today at a glance", kind="lead")]
    same = Card("Work", "PR #12 needs review", "Alice asked for review on the auth fix.", origin="30-work")
    upd = Card("Work", "Deploy Friday", "Release moved to 5pm; two blockers left.", origin="30-work")
    new = Card("Work", "Outage in billing", "Payments failed for 20 minutes overnight.", origin="30-work")
    other = Card("Sports", "Eagles win", "31-17 over Dallas.")
    lead = Card("Front", "Today at a glance", kind="lead")
    cards = [same, upd, new, other, lead]
    mark_changes(cards, prev)
    assert [c.status for c in cards] == ["same", "updated", "new", "new", ""]

    fresh = [Card("Work", "x")]
    mark_changes(fresh, None)  # no previous edition: not compared
    assert fresh[0].status == ""
    assert compare(Card("W", "Same title", "body"), [Card("W", "Same title", "completely different words here")]) == "updated"


def test_card_status_is_backward_compatible():
    old = Edition.from_dict({"date": "2026-01-01", "title": "t", "headline": "h",
                             "cards": [{"section": "S", "title": "T"}]})
    assert old.cards[0].status == ""
    assert Card.from_dict({"title": "x", "status": "new"}).status == "new"


# --- health --------------------------------------------------------------------------------------------------


def test_health_summary():
    runs = [
        {"build_id": "1", "date": "2026-12-01", "slug": "35-money", "title": "Money", "status": "failed",
         "reason": "sure_get_budget: timeout", "source": "homeserver", "duration": 3},
        {"build_id": "2", "date": "2026-12-02", "slug": "35-money", "title": "Money", "status": "ok", "cards": 2,
         "duration": 200, "tool_errors": [{"tool": "homeserver.sure_get_bills", "error": "500"}],
         "prompt_tokens": 1000, "completion_tokens": 200},
        {"build_id": "2", "date": "2026-12-02", "slug": "60-trip", "title": "Trip", "status": "skipped",
         "reason": "no trip within 7 days"},
    ]
    h = summarize(runs)
    money = next(s for s in h["sections"] if s["slug"] == "35-money")
    assert money["statuses"] == {"failed": 1, "ok": 1} and money["tokens"] == 1200 and money["slow_runs"] == 1
    assert money["sources_at_fault"]["homeserver"] == 2
    assert any("Money failed 1 of 2" in p and "homeserver" in p for p in h["problems"])
    assert any("slow" in p for p in h["problems"])


# --- web search ----------------------------------------------------------------------------------------------


def test_parse_ddg():
    page = """<html><body>
    <div class="result results_links result--ad"><a class="result__a" href="https://ads.example/x">Ad</a></div>
    <div class="result results_links web-result"><h2><a class="result__a"
       href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa%3Fb%3D1&rut=x">Example <b>A</b></a></h2>
       <a class="result__snippet">Snippet <b>one</b>.</a></div>
    <div class="result results_links web-result"><a class="result__a" href="https://example.org/">B</a></div>
    </body></html>"""
    assert parse_ddg(page) == [
        {"title": "Example A", "url": "https://example.com/a?b=1", "snippet": "Snippet one."},
        {"title": "B", "url": "https://example.org/", "snippet": ""},
    ]


# --- clippings and highlights --------------------------------------------------------------------------------


def test_clipping_intake_and_generator(store, tmp_path, monkeypatch):
    async def fake_fetch(url, root):
        return {"url": url, "title": "Long read", "site": "example.com", "text": "Para one.\nPara two is here.",
                "image": "", "error": ""}

    monkeypatch.setattr(intake, "fetch_clipping", fake_fetch)
    clip = run(intake.add_clipping(store, tmp_path, "https://example.com/story", "for the train"))
    assert clip["status"] == "pending" and clip["words"] == 6
    with pytest.raises(ValueError):
        run(intake.add_clipping(store, tmp_path, "ftp://nope", ""))
    run(intake.add_clipping(store, tmp_path, "https://example.com/second", ""))

    class Ctx:
        section = "Read Later"
        options = {"max_per_edition": 1, "max_words": 100, "photos": True}
        now = WED
        state = GeneratorState(store, "section.70-clippings")

    cards = run(build_clippings(Ctx()))
    assert len(cards) == 1 and cards[0].title == "Long read" and cards[0].link == "https://example.com/story"
    assert cards[0].body.startswith("*for the train*") and "Para one.\n\nPara two is here." in cards[0].body
    # Delivered today: a rebuild the same day prints it again, tomorrow moves on to the next one.
    assert [c.title for c in run(build_clippings(Ctx()))] == ["Long read"]
    Ctx.now = datetime(2026, 12, 3, 6, 30, tzinfo=TZ)
    assert [c.link for c in run(build_clippings(Ctx()))] == ["https://example.com/second"]
    assert [c["status"] for c in store.list_clippings()] == ["delivered", "delivered"]
    first = store.list_clippings()[-1]["id"]
    assert store.delete_clipping(first) and not store.delete_clipping(first)
    assert [c["url"] for c in store.list_clippings()] == ["https://example.com/second"]


def test_cap_words():
    text = "one two three\n\nfour five six\n\nseven"
    assert cap_words(text, 100) == (text, False)
    assert cap_words(text, 6) == ("one two three\n\nfour five six", True)
    assert cap_words("a b c d", 2) == ("a b", True)


def test_readwise_highlights(store):
    payload = {"highlights": [
        {"text": "It was a bright cold day in April.", "title": "1984", "author": "George Orwell",
         "source_type": "koreader", "category": "books", "note": "", "location": 3, "location_type": "order",
         "highlighted_at": "2026-12-01T21:00:00Z"},
        {"text": "", "title": "skip me"},
    ]}
    resp = intake.save_highlights(store, payload)
    assert resp[0]["title"] == "1984" and len(resp[0]["modified_highlights"]) == 1
    payload["highlights"][0]["note"] = "the clocks"
    intake.save_highlights(store, payload)  # same highlight again: stored once, note updated
    rows = store.list_highlights()
    assert len(rows) == 1 and rows[0]["note"] == "the clocks" and rows[0]["location"] == "3"
    assert rows[0]["source"] == "koreader"


def test_token_aliases():
    seen = {}

    async def app(scope, receive, send):
        seen["auth"] = dict(scope["headers"]).get(b"authorization")

    mw = intake.TokenAliases(app)
    run(mw({"type": "http", "path": "/api/v2/highlights", "headers": [(b"authorization", b"Token abc")]}, None, None))
    assert seen["auth"] == b"Bearer abc"
    run(mw({"type": "http", "path": "/api/clippings/add", "headers": [], "query_string": b"url=x&token=t1"}, None, None))
    assert seen["auth"] == b"Bearer t1"
    # The query token only works on the clipping link.
    run(mw({"type": "http", "path": "/api/settings", "headers": [], "query_string": b"token=t1"}, None, None))
    assert seen["auth"] is None
