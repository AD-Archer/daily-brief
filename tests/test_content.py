"""Generators for the paper's content (puzzle, comics, events, trip, week, watch, money), charts and recipes."""

import asyncio
import string
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from kindle_update import charts
from kindle_update.generators import GeneratorState, puzzle
from kindle_update.generators.comics import strip_from_entry
from kindle_update.generators.events import choose, parse_jsonld_events, parse_sevendays, where_each_day
from kindle_update.generators.money_month import budget_rows, last_month, tidy
from kindle_update.generators.phantom import queue_flow
from kindle_update.generators.sports import record_trend
from kindle_update.generators.trip import journeys, next_stay, parse_flights
from kindle_update.generators.watch import clean, pick_film
from kindle_update.generators.week import _queue_at, change, money, weeks
from kindle_update.recipes import RECIPES, add_recipes, list_recipes
from kindle_update.settings import SettingsStore
from kindle_update.store import Store

TZ = ZoneInfo("America/New_York")


# --- puzzle ----------------------------------------------------------------------------------------------------


def test_puzzle_is_deterministic_per_date():
    d = date(2026, 12, 3)
    for kind in ("ladder", "anagrams", "cryptogram"):
        a, b = puzzle.puzzle_card("Puzzle", d, kind), puzzle.puzzle_card("Puzzle", d, kind)
        assert (a.title, a.body, a.items) == (b.title, b.body, b.items)
        assert puzzle.answer_lines(d, kind) == puzzle.answer_lines(d, kind)
    titles = {puzzle.puzzle_card("Puzzle", d + timedelta(days=i * 3), "ladder").title for i in range(5)}
    assert len(titles) > 1  # other dates, other puzzles


def test_puzzle_kinds_rotate():
    kinds = ["ladder", "anagrams", "cryptogram"]
    seen = [puzzle.kind_for(date(2026, 12, 1) + timedelta(days=i), kinds) for i in range(3)]
    assert sorted(seen) == sorted(kinds)


def test_ladder_steps_are_words_one_letter_apart():
    vocab = set(puzzle.words())
    for i in range(10):
        p = puzzle.ladder(date(2026, 1, 1) + timedelta(days=i))
        path = p["path"]
        assert path[0] == p["start"] and path[-1] == p["end"] and 4 <= len(path) - 1 <= 5
        assert all(w in vocab for w in path)
        assert all(sum(x != y for x, y in zip(a, b)) == 1 for a, b in zip(path, path[1:]))


def test_anagrams_unscramble_to_a_single_word():
    sets = Counter("".join(sorted(w)) for w in puzzle.words())
    for p in puzzle.anagrams(date(2026, 12, 1)):
        assert sorted(p["scrambled"]) == sorted(p["word"]) and p["scrambled"] != p["word"]
        assert sets["".join(sorted(p["word"]))] == 1


def test_cryptogram_is_a_derangement_of_the_quote():
    p = puzzle.cryptogram(date(2026, 12, 2))
    plain, cipher = p["quote"].upper(), p["cipher"]
    assert len(plain) == len(cipher)
    key = {}
    for a, b in zip(plain, cipher):
        if a in string.ascii_uppercase:
            assert a != b and key.setdefault(a, b) == b
        else:
            assert a == b
    assert len(set(key.values())) == len(key)
    shown, real = p["hint"].split(" = ")
    assert key[real] == shown


def test_puzzle_prints_the_previous_editions_answers(tmp_path):
    from kindle_update.generators import GeneratorContext

    store = Store(tmp_path / "paper.db")

    def ctx(day):
        return GeneratorContext(section="Puzzle", options={}, now=datetime(2026, 12, day, 6, 30, tzinfo=TZ), hub=None,
                                http=None, images=None, state=GeneratorState(store, "section.90-puzzle"),
                                cache_dir=tmp_path)

    first = asyncio.run(puzzle.build(ctx(1)))
    assert len(first) == 1
    again = asyncio.run(puzzle.build(ctx(1)))  # a rebuild the same day changes nothing
    assert [c.title for c in again] == [c.title for c in first]
    second = asyncio.run(puzzle.build(ctx(2)))
    assert len(second) == 2 and second[1].title.startswith("Yesterday's")
    kind = puzzle.kind_for(date(2026, 12, 1), puzzle.DEFAULT_OPTIONS["kinds"])
    assert second[1].items == puzzle.answer_lines(date(2026, 12, 1), kind)


# --- charts ----------------------------------------------------------------------------------------------------


def _img(data: bytes) -> Image.Image:
    im = Image.open(BytesIO(data))
    im.load()
    return im


def test_charts_are_greyscale_600_wide():
    for data in (charts.line_chart([3, 5, None, 4, 8], ["a", "", "", "", "e"], title="T", note="n"),
                 charts.line_chart([], [], title="empty"),
                 charts.bar_chart([1, 0, 4], ["M", "T", "W"], highlight=[2], legend="l"),
                 charts.hbar_chart([("Food", 420.0, 250.0), ("Rent", 835.0, 835.0), ("Misc", 12.0, None)])):
        im = _img(data)
        assert im.format == "JPEG" and im.mode == "L" and im.width == charts.WIDTH
        assert im.getextrema()[0] < 60  # there is ink on the page


def test_nice_ticks_and_numbers():
    assert charts.nice_ticks(0, 610) == [0, 200, 400, 600, 800] or charts.nice_ticks(0, 610)[-1] >= 610
    t = charts.nice_ticks(-3, 12)
    assert t[0] <= -3 and t[-1] >= 12
    assert charts.fmt_num(1500, "$") == "$1.5k" and charts.fmt_num(-40, "$") == "-$40" and charts.fmt_num(2.5) == "2.5"


# --- recipes ---------------------------------------------------------------------------------------------------


def test_recipes_are_added_once_and_never_overwrite(tmp_path):
    settings = SettingsStore(tmp_path)  # a fresh project is seeded with example sections and pages
    settings.save_section("90-puzzle", {"title": "My own puzzle", "page": "day", "generator": "puzzle"}, "")
    first = add_recipes(settings)
    assert "90-puzzle" not in first["added"] and any(s.startswith("90-puzzle") for s in first["skipped"])
    assert set(first["added"]) == {r["slug"] for r in RECIPES} - {"90-puzzle"}
    pages = {p["id"] for p in settings.db.get_doc("pages")}
    assert {"life", "review", "back"} <= pages
    assert settings.db.get_section("90-puzzle")[0]["title"] == "My own puzzle"  # untouched

    # A recipe section the reader renamed is not added again either.
    meta, body = settings.db.get_section("92-comics")
    settings.db.put_section("93-strips", meta, body, rename_from="92-comics")
    second = add_recipes(settings)
    assert second["added"] == [] and second["pages_added"] == []
    assert all(r["added"] for r in list_recipes(settings.list_sections()))


def test_recipes_are_valid_sections(tmp_path):
    from kindle_update.conditions import parse_days, validate
    from kindle_update.generators import available_generators

    gens = available_generators()
    for r in RECIPES:
        validate(r["meta"].get("when"))
        parse_days(r["meta"].get("days"))
        if r["meta"].get("generator"):
            mod = gens[r["meta"]["generator"]]
            assert set(r["meta"].get("options", {})) <= set(mod.DEFAULT_OPTIONS)
            assert {f["key"] for f in mod.OPTIONS_SCHEMA} <= set(mod.DEFAULT_OPTIONS)
        else:
            assert r["prompt"] and r["meta"]["tools"]


# --- parsing ---------------------------------------------------------------------------------------------------


FLIGHTS = [
    {"summary": "Flight to Washington (UA 4473)", "start": "2026-12-03T00:30:00.000Z", "end": "2026-12-03T02:25:00.000Z",
     "location": "Burlington BTV"},
    {"summary": "Flight to Dublin (UA 228)", "start": "2026-12-03T03:15:00.000Z", "end": "2026-12-03T10:20:00.000Z",
     "location": "Washington IAD"},
    {"summary": "Flight to Dublin (UA 228)", "start": "2026-12-03T03:15:00.000Z", "end": "2026-12-03T10:20:00.000Z",
     "location": "Washington IAD"},  # the same event from a second calendar
    {"summary": "Flight to Newark (UA 316)", "start": "2026-12-09T13:35:00.000Z", "end": "2026-12-09T21:25:00.000Z",
     "location": "Dublin DUB"},
    {"summary": "Flight to Burlington (UA 424)", "start": "2026-12-10T02:55:00.000Z", "end": "2026-12-10T04:15:00.000Z",
     "location": "Newark EWR"},
    {"summary": "Team sync", "start": "2026-12-03T16:00:00Z", "end": "2026-12-03T17:00:00Z"},
]


def test_flights_group_into_journeys():
    legs = parse_flights(FLIGHTS, TZ)
    assert [l["number"] for l in legs] == ["UA 4473", "UA 228", "UA 316", "UA 424"]
    assert legs[0]["origin"][0] == "BTV" and legs[1]["dest"] == "Dublin"
    trips = journeys(legs)
    assert [[l["number"] for l in j] for j in trips] == [["UA 4473", "UA 228"], ["UA 316", "UA 424"]]


def test_next_stay_ignores_dismissed_and_far_trips():
    itin = {"stays": [{"place": "Nowhere", "from": "2026-12-03", "to": "2026-12-04", "status": "dismissed"},
                      {"place": "Dublin, Ireland", "from": "2026-12-03", "to": "2026-12-09", "status": "confirmed"},
                      {"place": "New York, NY", "from": "2027-01-09", "to": "2027-01-09"}]}
    assert next_stay(itin, date(2026, 12, 2), 3)["place"] == "Dublin, Ireland"
    assert next_stay(itin, date(2026, 12, 5), 3)["place"] == "Dublin, Ireland"  # under way
    assert next_stay(itin, date(2026, 12, 20), 3) is None


SEVENDAYS_HTML = """<ul>
<li class="fdn-pres-item"><p class="fdn-teaser-headline"><a href="https://community.sevendaysvt.com/event/a-1">Jazz Night</a></p>
<p class="fdn-teaser-subheadline">Thu., Dec. 3, 7:30 p.m.</p>
<a class="fdn-event-teaser-location-link" href="#">Radio Bean</a>
<p class="fdn-teaser-infoline"><span>8 N. Winooski Ave., Burlington</span><span class="uk-text-muted">Burlington</span></p>
<a class="fdn-teaser-tag-link" href="#">Music</a></li>
<li class="fdn-pres-item"><p class="fdn-teaser-headline"><a href="https://community.sevendaysvt.com/event/b-2">Gallery</a></p>
<p class="fdn-teaser-subheadline">Ongoing</p></li>
</ul>"""

EVENTBRITE_HTML = """<script type="application/ld+json">{"@context": "https://schema.org", "@type": "ItemList",
"itemListElement": [{"@type": "ListItem", "position": 1, "item": {"@type": "Event", "name": "Messiah",
"startDate": "2026-12-03", "url": "https://www.eventbrite.ie/e/1", "location": {"@type": "Place",
"name": "St. Andrew's", "address": {"addressLocality": "Dublin 2"}}}},
{"@type": "ListItem", "position": 2, "item": {"@type": "Event", "name": "Webinar: growth",
"startDate": "2026-12-04", "eventAttendanceMode": "https://schema.org/OnlineEventAttendanceMode"}}]}</script>"""


def test_parse_event_listings():
    sd = parse_sevendays(SEVENDAYS_HTML, 2026)
    assert sd == [{"name": "Jazz Night", "day": date(2026, 12, 3), "time": "7:30 p.m.", "venue": "Radio Bean",
                   "area": "Burlington", "category": "Music", "url": "https://community.sevendaysvt.com/event/a-1"}]
    eb = parse_jsonld_events(EVENTBRITE_HTML)
    assert [(e["name"], e["day"], e["online"]) for e in eb] == [("Messiah", date(2026, 12, 3), False),
                                                               ("Webinar: growth", date(2026, 12, 4), True)]
    picked = choose(eb + sd, [date(2026, 12, 3), date(2026, 12, 4)], 5, ["webinar"])
    assert [e["name"] for e in picked] == ["Messiah", "Jazz Night"]


def test_events_follow_the_itinerary():
    itin = {"stays": [{"place": "Dublin, Ireland", "from": "2026-12-03", "to": "2026-12-09", "status": "confirmed"}]}
    plan = where_each_day({"home": "Burlington, Vermont"}, itin, date(2026, 12, 2), 7)
    assert plan["Burlington, Vermont"] == [date(2026, 12, 2)]
    assert len(plan["Dublin, Ireland"]) == 6


def test_comic_strip_and_alt_text():
    e = {"summary": '<img src="https://imgs.xkcd.com/comics/home_advice.png" title="Hi, I can &quot;recommend&quot;" '
                    'alt="Home Advice" />'}
    assert strip_from_entry(e) == {"image": "https://imgs.xkcd.com/comics/home_advice.png",
                                   "alt": 'Hi, I can "recommend"'}
    wp = {"content": [{"value": '<img src="https://s.w.org/images/core/emoji/1f4ac.png"><img '
                                'src="https://example.com/a.png" alt="PBF-Me_Ow">'}]}
    assert strip_from_entry(wp) == {"image": "https://example.com/a.png", "alt": ""}
    assert strip_from_entry({"summary": "no image"}) is None


def test_money_is_rounded_and_account_numbers_masked():
    assert tidy("Chime ...1234 had $47.11 in fees") == "Chime had $47 in fees"
    assert tidy("card x9876 paid $1,419.68 on 2026-11-01") == "card paid $1,420 on 2026-11-01"
    assert money("-$1,391.91") == -1391.91 and money(None) == 0
    assert last_month(date(2026, 12, 1)) == date(2026, 11, 1) and last_month(date(2027, 1, 1)) == date(2026, 12, 1)
    rows = budget_rows([{"name": "Income", "actual": "$9.00", "budgeted": "$0.00"},
                        {"name": "Food", "actual": "$421.61", "budgeted": "$250.00"},
                        {"name": "Groceries", "actual": "$151.53", "budgeted": "$0.00"},
                        {"name": "Fun", "actual": "$0.00", "budgeted": "$0.00"}])
    assert rows == [("Food", 421.61, 250.0), ("Groceries", 151.53, None)]


def test_week_ranges_and_changes():
    a, b, pa, pb = weeks(date(2026, 11, 30))  # a Monday
    assert (a, b, pa, pb) == (date(2026, 11, 23), date(2026, 11, 29), date(2026, 11, 16), date(2026, 11, 22))
    assert weeks(date(2026, 12, 2))[0] == date(2026, 11, 23)
    assert change(10, 7) == "+3" and change(455, 582, "$") == "-$127" and change(3, 3) == "same"
    hist = {"2026-11-23": {"review": 400}, "2026-11-30": {"review": 580}}
    assert _queue_at(hist, date(2026, 11, 29)) == 580 and _queue_at(hist, date(2026, 11, 22)) == 400
    assert _queue_at(hist, date(2026, 11, 10)) is None


def test_queue_flow_counts_in_and_out():
    c = Counter({"submission.shipped": 10, "submission.changes_done": 2, "submission.approved": 4,
                 "submission.rejected": 1, "submission.changes_requested": 3, "submission.withdrawn": 1,
                 "submission.pii_dispatched": 7})
    assert queue_flow(c) == 3


def test_record_trend():
    def game(d, us_won, them_won=False):
        return {"date": d, "competitions": [{"competitors": [
            {"team": {"id": "1"}, "winner": us_won}, {"team": {"id": "2"}, "winner": them_won}]}]}

    trend = record_trend([game("2026-10-01T00:00Z", True), game("2026-10-03T00:00Z", False, True),
                          game("2026-10-05T00:00Z", True)], "1")
    assert trend == [("2026-10-01", 1), ("2026-10-03", 0), ("2026-10-05", 1)]


def test_watch_picks_vary_by_day_and_skip_recent():
    films = [{"title": f"<<untrusted:radarr.title>>Film {i}<</>>", "ids": {"imdb": f"tt{i:07d}"},
              "acquisition": {"addedAt": "2026-11-01T00:00:00Z"}} for i in range(20)]
    assert clean(films[0]["title"]) == "Film 0"
    today = date(2026, 12, 5)
    a = pick_film(films, {}, today, 60)
    assert a == pick_film(films, {}, today, 60)  # same day, same pick
    seen = {f["ids"]["imdb"]: "2026-12-01" for f in films[:19]}
    assert pick_film(films, seen, today, 60)["ids"]["imdb"] == "tt0000019"
    assert pick_film(films, {f["ids"]["imdb"]: "2026-12-01" for f in films}, today, 60) is None


def test_hero_skips_charts_and_uncropped_images():
    from kindle_update.models import Card, Edition
    ed = Edition(date="2026-12-02", title="T", headline="H", cards=[
        Card(section="Work", title="chart", image="img/chart-abc.jpg", priority=1),
        Card(section="Back", title="strip", image="img/full-abc.jpg", priority=1),
        Card(section="News", title="photo", image="img/abc.jpg", priority=3),
    ])
    assert ed.hero.title == "photo"
    ed.cards = ed.cards[:2]
    assert ed.hero is None
