"""Location-aware weather from Open-Meteo, with no LLM involved.

Where you are on each day is worked out from your calendar:
1. `override` entries in the options (manual, highest priority)
2. Non-flight events mentioning one of your `places` aliases (e.g. "Launchpad" → Philadelphia) put you there that day
3. Flights ("Flight to Dublin (UA 228)", as Gmail creates them): you're at the destination after landing.
   Stops of less than `connection_hours` before the next flight are connections and are skipped.
4. Otherwise: `home`.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from ..models import Card
from ..itinerary import load as load_itinerary, place_on
from . import GeneratorContext

NAME = "weather"
DESCRIPTION = "Weather for wherever your calendar says you are, plus a week itinerary and what to wear. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "home": "Burlington, Vermont",
    "places": {
        "Burlington, Vermont": ["Burlington", "BTV"],
        "Philadelphia, Pennsylvania": ["Philadelphia", "Philly", "PHL", "Launchpad"],
        "Dublin, Ireland": ["Dublin", "DUB"],
    },
    "units": "fahrenheit",
    "days": 7,
    "connection_hours": 12,
    "photos": True,
    "calendars": None,  # list of calendar names to read; None = all
    "skip_calendars": ["NBA", "Sure Bills"],  # never contain your travel
    "override": [],  # e.g. [{from: 2026-12-10, to: 2026-12-14, place: "Philadelphia, Pennsylvania"}]
}

# Field types: text, number, bool, select, tags (list of strings), list (list of objects), places (place → nicknames),
# teams, server, date. The settings UI renders these as a form; YAML stays available.
OPTIONS_SCHEMA = [
    {"key": "home", "label": "Home", "type": "text", "help": "Where you are when your calendar doesn't say otherwise."},
    {"key": "places", "label": "Places you go", "type": "places",
     "help": "Each place, and the words in calendar events that mean you're there (airport codes, venues, offices)."},
    {"key": "override", "label": "I'll be somewhere else", "type": "list", "add_label": "Add dates",
     "help": "Beats the calendar for these days.",
     "fields": [{"key": "from", "label": "From", "type": "date"}, {"key": "to", "label": "To", "type": "date"},
                {"key": "place", "label": "Place", "type": "text", "wide": True}]},
    {"key": "units", "label": "Units", "type": "select", "choices": [["fahrenheit", "°F"], ["celsius", "°C"]]},
    {"key": "days", "label": "Days ahead", "type": "number", "min": 1, "max": 14},
    {"key": "photos", "label": "City photo", "type": "bool"},
    {"key": "connection_hours", "label": "Stops shorter than this many hours are connections", "type": "number", "min": 1, "max": 48},
    {"key": "skip_calendars", "label": "Calendars to ignore", "type": "tags"},
]

WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "showers", 81: "showers",
    82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
    96: "thunderstorms with hail", 99: "thunderstorms with hail",
}
SNOW = {71, 73, 75, 77, 85, 86}
FLIGHT_RE = re.compile(r"\bflight to\s+(.+?)\s*(?:\(|$)", re.I)


# --- where am I ----------------------------------------------------------------------------

def _parse_dt(s: str, tz) -> datetime | None:
    try:
        if len(s) == 10:  # all-day
            return datetime.fromisoformat(s).replace(tzinfo=tz)
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
    except (ValueError, AttributeError):
        return None


def _match_place(text: str, places: dict[str, list[str]]) -> str | None:
    t = text.lower()
    for place, aliases in places.items():
        for alias in [place.split(",")[0], *aliases]:
            if re.search(rf"\b{re.escape(alias.lower())}\b", t):
                return place
    return None


def itinerary(events: list[dict[str, Any]], opts: dict[str, Any], start: date, days: int, tz,
              reviewed: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """[{day, place, travel: "Fly to Dublin 7:30 PM" | None}] for each day."""
    home = opts["home"]
    places = opts.get("places") or {}
    flights = []
    for e in events:
        m = FLIGHT_RE.search(e.get("summary") or "")
        s, en = _parse_dt(e.get("start", ""), tz), _parse_dt(e.get("end", ""), tz)
        if m and s and en:
            dest = _match_place(m.group(1), places) or m.group(1).strip()
            flights.append({"dest": dest, "dep": s, "arr": en, "summary": e.get("summary", "")})
    flights.sort(key=lambda f: f["dep"])
    gap = timedelta(hours=float(opts.get("connection_hours", 12)))
    stays = [f for i, f in enumerate(flights)
             if i + 1 >= len(flights) or flights[i + 1]["dep"] - f["arr"] >= gap]

    day_places: dict[date, str] = {}
    for e in events:
        if FLIGHT_RE.search(e.get("summary") or ""):
            continue
        p = _match_place(f"{e.get('summary', '')} {e.get('location', '')}", places)
        s = _parse_dt(e.get("start", ""), tz)
        if p and s:
            day_places.setdefault(s.date(), p)

    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=tz)
        place = home
        landed = [f for f in stays if f["arr"] <= noon]
        if landed:
            place = landed[-1]["dest"]
        place = day_places.get(d, place)
        known = place_on(reviewed or {}, d)  # the itinerary you reviewed beats calendar guesses
        if known:
            place = known[0]
        for o in opts.get("override") or []:
            if str(o.get("from")) <= d.isoformat() <= str(o.get("to", o.get("from"))):
                place = o["place"]
        legs = [f for f in flights if f["dep"].date() == d]
        travel = to = None
        if legs:
            # Follow connections to the first real stay reached from today's first leg.
            final = next((f for f in stays if f["dep"] >= legs[0]["dep"]), legs[-1])
            to = final["dest"]
            travel = f"Fly to {to.split(',')[0]} at {legs[0]['dep']:%-I:%M %p}"
        out.append({"day": d, "place": place, "travel": travel, "to": to})
    return out


async def _events(ctx: GeneratorContext, start: datetime, end: datetime) -> list[dict[str, Any]]:
    cals = await ctx.tool("caldav_list-calendars")
    wanted = ctx.options.get("calendars")
    skip = set(ctx.options.get("skip_calendars") or [])
    cals = [c for c in cals if (not wanted or c.get("displayName") in wanted) and c.get("displayName") not in skip]
    gate = asyncio.Semaphore(2)  # CalDAV servers (Radicale) time out under parallel load

    async def one(c):
        async with gate:
            return await _one(c)

    async def _one(c):
        try:
            evs = await ctx.tool("caldav_list-events", {"calendarUrl": c["url"], "start": start.isoformat(),
                                                        "end": end.isoformat()})
            return evs if isinstance(evs, list) else []
        except Exception as e:  # noqa: BLE001
            ctx.log(f"    calendar {c.get('displayName')}: {e}")
            return []

    return [e for evs in await asyncio.gather(*(one(c) for c in cals)) for e in evs]


# --- forecasts ----------------------------------------------------------------------------

async def _geocode(ctx: GeneratorContext, place: str) -> dict[str, Any] | None:
    cache = ctx.cache_dir / "geocode.json"
    try:
        known = json.loads(cache.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        known = {}
    if place in known:
        return known[place]
    name, _, hint = place.partition(",")
    r = await ctx.http.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": name.strip(), "count": 10})
    results = r.json().get("results") or []
    hint = hint.strip().lower()
    g = next((x for x in results if hint and hint in f"{x.get('admin1', '')} {x.get('country', '')}".lower()),
             results[0] if results else None)
    if g:
        g = {k: g.get(k) for k in ("name", "latitude", "longitude", "admin1", "country", "country_code", "timezone")}
        known[place] = g
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(known, indent=1))
    return g


async def _forecast(ctx: GeneratorContext, g: dict[str, Any], days: int, units: str) -> dict[str, Any]:
    r = await ctx.http.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto",
        "forecast_days": min(16, days + 1), "temperature_unit": units, "wind_speed_unit": "mph",
        "current": "temperature_2m,apparent_temperature,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,"
                 "apparent_temperature_min,precipitation_probability_max,wind_speed_10m_max,sunrise,sunset",
        "hourly": "temperature_2m,precipitation_probability,weather_code",
    })
    r.raise_for_status()
    return r.json()


def _day(fc: dict[str, Any], d: date) -> dict[str, Any] | None:
    daily = fc.get("daily", {})
    try:
        i = daily["time"].index(d.isoformat())
    except (KeyError, ValueError):
        return None
    return {k: v[i] for k, v in daily.items()}


def _hour(fc: dict[str, Any], d: date, h: int) -> tuple[Any, Any]:
    hourly = fc.get("hourly", {})
    key = f"{d.isoformat()}T{h:02d}:00"
    try:
        i = hourly["time"].index(key)
        return hourly["temperature_2m"][i], hourly["precipitation_probability"][i]
    except (KeyError, ValueError):
        return None, None


def wear(day: dict[str, Any], units: str) -> str:
    """Rule-based clothing advice from the day's forecast."""
    f = (lambda c: c) if units == "fahrenheit" else (lambda c: c * 9 / 5 + 32)
    lo, hi = f(day["apparent_temperature_min"]), f(day["apparent_temperature_max"])
    rain = day.get("precipitation_probability_max") or 0
    code = day.get("weather_code")
    if hi < 25:
        base = "Heavy coat, hat and gloves"
    elif hi < 40:
        base = "Winter coat"
    elif hi < 55:
        base = "A warm jacket"
    elif hi < 68:
        base = "A light layer"
    else:
        base = "T-shirt weather"
    extras = []
    if code in SNOW and rain >= 40:
        extras.append("boots for the snow")
    elif rain >= 60:
        extras.append("an umbrella")
    elif rain >= 35:
        extras.append("maybe an umbrella")
    if (day.get("wind_speed_10m_max") or 0) >= 25:
        extras.append("something windproof")
    if hi - lo >= 18:
        extras.append("layers (big swing today)")
    return base + (", plus " + " and ".join(extras) if extras else "") + "."


# --- page --------------------------------------------------------------------------------

async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    units = opts.get("units", "fahrenheit")
    u = "°F" if units == "fahrenheit" else "°C"
    days = int(opts.get("days", 7))
    tz = ctx.now.tzinfo
    today = ctx.now.date()

    try:
        events = await _events(ctx, ctx.now - timedelta(days=30), ctx.now + timedelta(days=days + 1))
    except Exception as e:  # noqa: BLE001 - no calendar: just use home
        ctx.notes.append(f"Weather: calendar unavailable, assuming {opts['home']} ({e})")
        events = []
    reviewed = load_itinerary(ctx.project_root) if ctx.project_root else {}
    plan = itinerary(events, opts, today, days, tz, reviewed)

    places = list(dict.fromkeys([p["place"] for p in plan] + [p["to"] for p in plan if p["to"]]))
    geos = dict(zip(places, await asyncio.gather(*(_geocode(ctx, p) for p in places))))
    valid = {p: g for p, g in geos.items() if g}
    fcs = dict(zip(valid, await asyncio.gather(*(_forecast(ctx, g, days, units) for g in valid.values()))))

    cards: list[Card] = []
    here = plan[0]
    fc = fcs.get(here["place"])
    if not fc:
        return [Card(section=ctx.section, title="Weather unavailable", body=f"Couldn't forecast {here['place']}.",
                     kind="brief", priority=3)]
    d0 = _day(fc, today)
    cur = fc.get("current", {})
    city = here["place"].split(",")[0]
    parts = []
    for label, h in (("Morning", 8), ("Afternoon", 14), ("Evening", 19)):
        t, p = _hour(fc, today, h)
        if t is not None:
            parts.append(f"{label if not parts else label.lower()} {round(t)}°"
                         + (f" ({p}% chance of rain)" if p and p >= 30 else ""))
    body = [f"**{wear(d0, units)}**", ", ".join(parts) + "." if parts else "",
            f"Sunrise {d0['sunrise'][-5:]}, sunset {d0['sunset'][-5:]}."]
    body = [b for b in body if b]
    if here["travel"]:
        dest_fc = fcs.get(here["to"])
        dd = _day(dest_fc, today + timedelta(days=1)) if dest_fc else None
        line = f"**{here['travel']}.**"
        if dd:
            line += (f" {here['to'].split(',')[0]} tomorrow: {WMO.get(dd['weather_code'], '?')}, "
                     f"{round(dd['temperature_2m_min'])}–{round(dd['temperature_2m_max'])}{u}.")
        body.insert(0, line)
    img, cap = (None, "")
    if opts.get("photos", True):
        img, cap = await ctx.images.wikipedia(here["to"] or here["place"])
    cards.append(Card(
        section=ctx.section, kind="stat", priority=1,
        title=f"{city}: {round(cur.get('temperature_2m', d0['temperature_2m_max']))}{u} now, "
              f"{WMO.get(d0['weather_code'], '?')}, high {round(d0['temperature_2m_max'])}{u}",
        body="\n\n".join(body), image=img or "", image_caption=cap,
    ))

    # Packing card for any trip in the window.
    away = [p for p in plan if p["place"] != opts["home"]]
    if away:
        dest = away[0]["place"]
        dfc = fcs.get(dest)
        ds = [x for x in (_day(dfc, p["day"]) for p in away if p["place"] == dest) if x] if dfc else []
        if ds:
            lo = min(x["temperature_2m_min"] for x in ds)
            hi = max(x["temperature_2m_max"] for x in ds)
            wet = sum(1 for x in ds if (x["precipitation_probability_max"] or 0) >= 50)
            pack = wear({"apparent_temperature_min": min(x["apparent_temperature_min"] for x in ds),
                         "apparent_temperature_max": max(x["apparent_temperature_max"] for x in ds),
                         "precipitation_probability_max": max(x["precipitation_probability_max"] or 0 for x in ds),
                         "weather_code": ds[0]["weather_code"], "wind_speed_10m_max": max(x["wind_speed_10m_max"] or 0 for x in ds)},
                        units)
            cards.append(Card(
                section=ctx.section, priority=2,
                title=f"Packing for {dest.split(',')[0]}",
                body=f"{round(lo)}–{round(hi)}{u} over {len(ds)} day{'s' * (len(ds) > 1)}, "
                     + (f"rain likely on {wet} of them. " if wet else "mostly dry. ") + pack,
            ))

    # The week, as a table.
    rows = ["| Day | Where | Sky | High / low | Rain |", "|---|---|---|---|---|"]
    for p in plan:
        f = fcs.get(p["place"])
        x = _day(f, p["day"]) if f else None
        if not x:
            continue
        where = p["place"].split(",")[0] + (", travel day" if p["travel"] else "")
        rows.append(f"| {p['day']:%a} | {where} | {WMO.get(x['weather_code'], '?')} | "
                    f"{round(x['temperature_2m_max'])}° / {round(x['temperature_2m_min'])}° | "
                    f"{x['precipitation_probability_max'] or 0}% |")
    cards.append(Card(section=ctx.section, title="The week ahead", body="\n".join(rows), priority=2))
    return cards
