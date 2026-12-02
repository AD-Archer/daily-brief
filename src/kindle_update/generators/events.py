"""Things to do this week wherever you'll be: home, or the itinerary's destination on the days you're there. No AI.

Sources per place (`sources`, keyless, checked live when this was written):
- `sevendays`: Seven Days' staff picks for the week (community.sevendaysvt.com, Vermont)
- `eventbrite`: an Eventbrite city listing ("vt--burlington", "pa--philadelphia", "ireland--dublin"), read from the
  page's schema.org data
- `rss`: any feed of event posts (`value` = the feed URL)
When every source for a place fails or is empty, the builtin web search lists a few "things to do" pages instead.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from ..itinerary import load as load_itinerary, place_on
from ..models import Card
from . import GeneratorContext

NAME = "events"
DESCRIPTION = "Things to do this week where you'll be (home or your trip): Seven Days picks, Eventbrite, any events feed. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "home": "Burlington, Vermont",
    "days": 7,
    "per_place": 6,
    "sources": [
        {"place": "Burlington, Vermont", "kind": "sevendays", "value": "Burlington, Chittenden, Winooski"},
        {"place": "Burlington, Vermont", "kind": "eventbrite", "value": "vt--burlington"},
        {"place": "Philadelphia, Pennsylvania", "kind": "eventbrite", "value": "pa--philadelphia"},
        {"place": "Dublin, Ireland", "kind": "eventbrite", "value": "ireland--dublin"},
    ],
    "skip_words": ["webinar", "online", "virtual", "networking", "speed dating", "singles", "scavenger hunt",
                   "kindness spree"],
}
OPTIONS_SCHEMA = [
    {"key": "home", "label": "Home", "type": "text"},
    {"key": "days", "label": "Days ahead", "type": "number", "min": 1, "max": 14},
    {"key": "per_place", "label": "Events per place", "type": "number", "min": 1, "max": 15},
    {"key": "sources", "label": "Where to look", "type": "list", "add_label": "Add a source",
     "help": "kind: sevendays (value: areas to keep, comma-separated), eventbrite (value: city slug from "
             "eventbrite.com/d/<slug>/) or rss (value: feed URL).",
     "fields": [{"key": "place", "label": "Place", "type": "text", "wide": True},
                {"key": "kind", "label": "Kind", "type": "text"},
                {"key": "value", "label": "Slug or URL", "type": "text", "wide": True}]},
    {"key": "skip_words", "label": "Skip events whose name mentions", "type": "tags"},
]
SEVENDAYS = "https://community.sevendaysvt.com/vermont/EventSearch"
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_SD_DATE = re.compile(r"\b([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2})\b(?:,\s*([\d:]+\s*[ap]\.?m\.?))?")


def _clean(s: Any) -> str:
    return " ".join(str(s or "").split())


def parse_sevendays(page: str, year: int) -> list[dict[str, Any]]:
    """Events from a Seven Days EventSearch page: name, day, time text, venue, area, url, category."""
    from lxml import html as lh

    doc = lh.fromstring(page)
    out = []
    for li in doc.xpath('//li[contains(@class, "fdn-pres-item")]'):
        a = li.xpath('.//p[contains(@class, "fdn-teaser-headline")]//a')
        when = li.xpath('.//p[contains(@class, "fdn-teaser-subheadline")]')
        if not a or not when:
            continue
        text = _clean(when[0].text_content())
        m = _SD_DATE.search(text)
        if not m or m.group(1).lower() not in MONTHS:
            continue
        try:
            day = date(year, MONTHS[m.group(1).lower()], int(m.group(2)))
        except ValueError:
            continue
        venue = li.xpath('.//a[contains(@class, "fdn-event-teaser-location-link")]')
        area = li.xpath('.//p[contains(@class, "fdn-teaser-infoline")]//span[contains(@class, "uk-text-muted")]')
        tag = li.xpath('.//a[contains(@class, "fdn-teaser-tag-link")]')
        out.append({"name": _clean(a[0].text_content()), "day": day, "time": _clean(m.group(3) or ""),
                    "venue": _clean(venue[0].text_content()) if venue else "",
                    "area": _clean(area[0].text_content()) if area else "",
                    "category": _clean(tag[0].text_content()) if tag else "", "url": a[0].get("href", "")})
    return out


def parse_jsonld_events(page: str) -> list[dict[str, Any]]:
    """schema.org Event objects in a page's JSON-LD (Eventbrite's city listings carry an ItemList of them)."""
    out = []
    for raw in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else [data]
        stack = list(nodes)
        while stack:
            n = stack.pop(0)
            if not isinstance(n, dict):
                continue
            if n.get("@type") == "ItemList":
                stack += [x.get("item", x) for x in n.get("itemListElement") or [] if isinstance(x, dict)]
            elif n.get("@type") == "Event":
                try:
                    day = date.fromisoformat(str(n.get("startDate", ""))[:10])
                except ValueError:
                    continue
                loc = n.get("location") or {}
                online = "Online" in str(n.get("eventAttendanceMode", "")) or loc.get("@type") == "VirtualLocation"
                addr = loc.get("address") or {}
                out.append({"name": _clean(n.get("name")), "day": day, "time": "", "venue": _clean(loc.get("name")),
                            "area": _clean(addr.get("addressLocality") if isinstance(addr, dict) else ""),
                            "category": "", "url": n.get("url", ""), "online": online,
                            "about": _clean(n.get("description"))[:140]})
    return out


async def _get(ctx: GeneratorContext, url: str, **params: Any) -> str:
    r = await ctx.http.get(url, params=params or None)
    r.raise_for_status()
    return r.text


async def fetch_source(ctx: GeneratorContext, src: dict[str, Any], start: date) -> list[dict[str, Any]]:
    kind, value = str(src.get("kind", "")).lower(), str(src.get("value") or "")
    if kind == "sevendays":
        page = await _get(ctx, SEVENDAYS, feature="Staff Picks", narrowByDate="This Week")
        events = parse_sevendays(page, start.year)
        if start.weekday() >= 4:  # late in the week: next week's picks too
            events += parse_sevendays(await _get(ctx, SEVENDAYS, feature="Staff Picks", narrowByDate="Next Week"),
                                      start.year)
        for e in events:  # December listing January dates
            if e["day"] < start - timedelta(days=180):
                e["day"] = e["day"].replace(year=e["day"].year + 1)
        areas = [a.strip().lower() for a in value.split(",") if a.strip()]
        if areas:  # the picks cover the whole state: keep the ones near you
            events = [e for e in events if any(a in f"{e['venue']} {e['area']}".lower() for a in areas)]
        return events
    if kind == "eventbrite":
        out = parse_jsonld_events(await _get(ctx, f"https://www.eventbrite.com/d/{value}/events--this-week/"))
        if start.weekday() >= 4:
            out += parse_jsonld_events(await _get(ctx, f"https://www.eventbrite.com/d/{value}/events--next-week/"))
        return out
    if kind == "rss":
        import feedparser

        feed = feedparser.parse(await _get(ctx, value))
        out = []
        for e in feed.entries:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            out.append({"name": _clean(e.get("title")), "day": date(*ts[:3]) if ts else start, "time": "",
                        "venue": "", "area": "", "category": "", "url": e.get("link", "")})
        return out
    raise ValueError(f"unknown source kind '{kind}'")


def where_each_day(opts: dict[str, Any], itin: dict[str, Any], start: date, days: int) -> dict[str, list[date]]:
    """{place: [days you're there]} over the window, from the reviewed itinerary (home otherwise)."""
    out: dict[str, list[date]] = {}
    for i in range(days):
        d = start + timedelta(days=i)
        hit = place_on(itin, d)
        out.setdefault(hit[0] if hit else opts["home"], []).append(d)
    return out


def _match(place: str, src_place: str) -> bool:
    a, b = place.split(",")[0].strip().lower(), str(src_place).split(",")[0].strip().lower()
    return a == b


def choose(events: list[dict[str, Any]], days: list[date], n: int, skip: list[str]) -> list[dict[str, Any]]:
    """Events on the given days, in person, without skip words, deduplicated by name; spread across the days."""
    wanted = set(days)
    seen: set[str] = set()
    pool = []
    for e in sorted(events, key=lambda e: (e["day"], e.get("rank", 0))):  # curated sources first
        key = re.sub(r"\W+", " ", e["name"].lower()).strip()
        if (e["day"] not in wanted or e.get("online") or not key or key in seen
                or any(w.lower() in e["name"].lower() for w in skip)):
            continue
        seen.add(key)
        pool.append(e)
    # Round-robin over days so one busy evening doesn't fill the list.
    by_day: dict[date, list[dict[str, Any]]] = {}
    for e in pool:
        by_day.setdefault(e["day"], []).append(e)
    out: list[dict[str, Any]] = []
    while len(out) < n and any(by_day.values()):
        for d in sorted(by_day):
            if by_day[d] and len(out) < n:
                out.append(by_day[d].pop(0))
    return sorted(out, key=lambda e: e["day"])


def line(e: dict[str, Any], today: date) -> str:
    d = e["day"]
    when = "Today" if d == today else "Tomorrow" if d == today + timedelta(days=1) else f"{d:%a %b} {d.day}"
    if e.get("time"):
        when += f", {e['time']}"
    where = ", ".join(x for x in (e.get("venue"), e.get("area")) if x and x not in e["name"])
    name = f"[{e['name']}]({e['url']})" if e.get("url") else e["name"]
    return f"**{when}**: {name}" + (f" ({where})" if where else "")


async def _search_fallback(city: str) -> list[str]:
    from ..builtin_tools import web_search

    text = await web_search(f"things to do in {city} this week", 5)
    items = []
    for m in re.finditer(r"^\d+\. (.+)\n\s+(https?://\S+)", text, re.M):
        items.append(f"[{m.group(1)}]({m.group(2)})")
    return items


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    today = ctx.now.date()
    itin = load_itinerary(ctx.project_root) if ctx.project_root else {}
    plan = where_each_day(opts, itin, today, int(opts["days"]))
    cards: list[Card] = []
    for place, days in plan.items():
        city = place.split(",")[0]
        srcs = [s for s in opts.get("sources") or [] if _match(place, s.get("place", ""))]
        results = await asyncio.gather(*(fetch_source(ctx, s, today) for s in srcs), return_exceptions=True)
        events: list[dict[str, Any]] = []
        for i, (s, r) in enumerate(zip(srcs, results)):
            if isinstance(r, BaseException):
                ctx.log(f"    events: {s.get('kind')} for {city} failed: {r}")
            else:
                events += [{**e, "rank": i} for e in r]
        picked = choose(events, days, int(opts["per_place"]), list(opts.get("skip_words") or []))
        span = (f"{days[0]:%a %b} {days[0].day}" + (f" to {days[-1]:%a %b} {days[-1].day}" if len(days) > 1 else ""))
        away = place != opts["home"]
        if picked:
            if away:
                title = f"In {city}, {span}"
            elif days == [today]:
                title = f"Around {city} today"
            elif len(days) < int(opts["days"]):
                title = f"Around {city}, {span}"
            else:
                title = f"Around {city} this week"
            cards.append(Card(section=ctx.section, priority=2 if away else 3, title=title,
                              items=[line(e, today) for e in picked]))
            continue
        try:
            found = await _search_fallback(city)
        except Exception as e:  # noqa: BLE001
            ctx.notes.append(f"Local events: nothing found for {city} ({e})")
            continue
        if found:
            cards.append(Card(section=ctx.section, priority=3, title=f"What's on in {city}",
                              body="No listings came through; these guides cover the week.", items=found[:4]))
    return cards
