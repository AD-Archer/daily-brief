"""Trip briefing for the next stay in the reviewed itinerary. No AI.

Run it only when a trip is close: `when: {trip_within_days: 3}`. It prints:
- the flights there and back from the calendar ("Flight to Dublin (UA 228)" events, as Gmail adds them, with the
  departure airport as the location), each time in the airport's own timezone and, abroad, in home time too;
  connections and their length
- the stay's weather (Open-Meteo, the weather generator's helpers) with packing advice
- time difference and the local time now, currency and plug type for trips abroad (small built-in tables)
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..itinerary import load as load_itinerary
from ..models import Card
from . import GeneratorContext
from .weather import FLIGHT_RE, WMO, _day, _events, _forecast, _geocode, _parse_dt, wear

NAME = "trip"
DESCRIPTION = ("Briefing for your next trip: flights in both timezones, connections, weather and packing, "
               "time difference, currency and plugs. No AI.")
DEFAULT_OPTIONS: dict[str, Any] = {
    "within_days": 3,  # only brief on a stay starting within this many days (or under way)
    "home": "Burlington, Vermont",
    "units": "fahrenheit",
    "skip_calendars": ["NBA", "Sure Bills"],
}
OPTIONS_SCHEMA = [
    {"key": "within_days", "label": "Brief me this many days before a trip", "type": "number", "min": 0, "max": 14},
    {"key": "home", "label": "Home", "type": "text", "help": "Used for home time and to tell trips abroad."},
    {"key": "units", "label": "Units", "type": "select", "choices": [["fahrenheit", "°F"], ["celsius", "°C"]]},
    {"key": "skip_calendars", "label": "Calendars to ignore", "type": "tags"},
]

# IATA code -> (city, IANA timezone). Unknown airports fall back to geocoding the city in the event.
AIRPORTS: dict[str, tuple[str, str]] = {
    "BTV": ("Burlington", "America/New_York"), "PHL": ("Philadelphia", "America/New_York"),
    "JFK": ("New York", "America/New_York"), "LGA": ("New York", "America/New_York"),
    "EWR": ("Newark", "America/New_York"), "BOS": ("Boston", "America/New_York"),
    "IAD": ("Washington", "America/New_York"), "DCA": ("Washington", "America/New_York"),
    "BWI": ("Baltimore", "America/New_York"), "ATL": ("Atlanta", "America/New_York"),
    "CLT": ("Charlotte", "America/New_York"), "MIA": ("Miami", "America/New_York"),
    "MCO": ("Orlando", "America/New_York"), "DTW": ("Detroit", "America/Detroit"),
    "ORD": ("Chicago", "America/Chicago"), "MDW": ("Chicago", "America/Chicago"),
    "DFW": ("Dallas", "America/Chicago"), "IAH": ("Houston", "America/Chicago"),
    "AUS": ("Austin", "America/Chicago"), "MSP": ("Minneapolis", "America/Chicago"),
    "DEN": ("Denver", "America/Denver"), "PHX": ("Phoenix", "America/Phoenix"),
    "LAS": ("Las Vegas", "America/Los_Angeles"), "LAX": ("Los Angeles", "America/Los_Angeles"),
    "SFO": ("San Francisco", "America/Los_Angeles"), "SEA": ("Seattle", "America/Los_Angeles"),
    "YUL": ("Montreal", "America/Toronto"), "YYZ": ("Toronto", "America/Toronto"),
    "YVR": ("Vancouver", "America/Vancouver"), "DUB": ("Dublin", "Europe/Dublin"),
    "SNN": ("Shannon", "Europe/Dublin"), "LHR": ("London", "Europe/London"),
    "LGW": ("London", "Europe/London"), "MAN": ("Manchester", "Europe/London"),
    "EDI": ("Edinburgh", "Europe/London"), "CDG": ("Paris", "Europe/Paris"),
    "AMS": ("Amsterdam", "Europe/Amsterdam"), "FRA": ("Frankfurt", "Europe/Berlin"),
    "MUC": ("Munich", "Europe/Berlin"), "BER": ("Berlin", "Europe/Berlin"),
    "ZRH": ("Zurich", "Europe/Zurich"), "MAD": ("Madrid", "Europe/Madrid"),
    "BCN": ("Barcelona", "Europe/Madrid"), "LIS": ("Lisbon", "Europe/Lisbon"),
    "FCO": ("Rome", "Europe/Rome"), "CPH": ("Copenhagen", "Europe/Copenhagen"),
    "KEF": ("Reykjavik", "Atlantic/Reykjavik"), "HND": ("Tokyo", "Asia/Tokyo"),
    "NRT": ("Tokyo", "Asia/Tokyo"), "SIN": ("Singapore", "Asia/Singapore"),
    "HKG": ("Hong Kong", "Asia/Hong_Kong"), "DEL": ("Delhi", "Asia/Kolkata"),
    "BOM": ("Mumbai", "Asia/Kolkata"), "DXB": ("Dubai", "Asia/Dubai"),
    "SYD": ("Sydney", "Australia/Sydney"), "MEX": ("Mexico City", "America/Mexico_City"),
}

# ISO country code -> (currency, plug types, voltage). Only used for trips abroad.
COUNTRIES: dict[str, tuple[str, str, str]] = {
    "US": ("US dollar (USD)", "A and B", "120 V"), "CA": ("Canadian dollar (CAD)", "A and B", "120 V"),
    "MX": ("Mexican peso (MXN)", "A and B", "127 V"), "IE": ("Euro (EUR)", "G (three rectangular pins)", "230 V"),
    "GB": ("Pound sterling (GBP)", "G (three rectangular pins)", "230 V"), "FR": ("Euro (EUR)", "C and E", "230 V"),
    "DE": ("Euro (EUR)", "C and F", "230 V"), "NL": ("Euro (EUR)", "C and F", "230 V"),
    "BE": ("Euro (EUR)", "C and E", "230 V"), "ES": ("Euro (EUR)", "C and F", "230 V"),
    "PT": ("Euro (EUR)", "C and F", "230 V"), "IT": ("Euro (EUR)", "C, F and L", "230 V"),
    "AT": ("Euro (EUR)", "C and F", "230 V"), "CH": ("Swiss franc (CHF)", "C and J", "230 V"),
    "DK": ("Danish krone (DKK)", "C, E, F and K", "230 V"), "SE": ("Swedish krona (SEK)", "C and F", "230 V"),
    "NO": ("Norwegian krone (NOK)", "C and F", "230 V"), "FI": ("Euro (EUR)", "C and F", "230 V"),
    "IS": ("Icelandic krona (ISK)", "C and F", "230 V"), "PL": ("Polish zloty (PLN)", "C and E", "230 V"),
    "CZ": ("Czech koruna (CZK)", "C and E", "230 V"), "GR": ("Euro (EUR)", "C and F", "230 V"),
    "JP": ("Japanese yen (JPY)", "A and B", "100 V"), "SG": ("Singapore dollar (SGD)", "G", "230 V"),
    "HK": ("Hong Kong dollar (HKD)", "G", "220 V"), "IN": ("Indian rupee (INR)", "C, D and M", "230 V"),
    "AE": ("UAE dirham (AED)", "G", "230 V"), "AU": ("Australian dollar (AUD)", "I", "230 V"),
    "NZ": ("New Zealand dollar (NZD)", "I", "230 V"), "KR": ("South Korean won (KRW)", "C and F", "220 V"),
    "BR": ("Brazilian real (BRL)", "C and N", "127/220 V"),
}
_CODE_RE = re.compile(r"\b([A-Z]{3})\b")


def next_stay(itin: dict[str, Any], today: date, within_days: int) -> dict[str, Any] | None:
    """The stay under way or starting soonest (within `within_days`), ignoring dismissed ones."""
    horizon = (today + timedelta(days=within_days)).isoformat()
    stays = [s for s in itin.get("stays") or [] if s.get("status") != "dismissed"
             and str(s.get("to") or s.get("from", "")) >= today.isoformat() and str(s.get("from", "")) <= horizon]
    return min(stays, key=lambda s: str(s.get("from", ""))) if stays else None


def _airport(text: str) -> tuple[str, str, str] | None:
    """(code, city, tz) from text like "Burlington BTV"."""
    for code in _CODE_RE.findall(text or ""):
        if code in AIRPORTS:
            return (code, *AIRPORTS[code])
    return None


def parse_flights(events: list[dict[str, Any]], tz) -> list[dict[str, Any]]:
    """Flight events as legs: {dep, arr (UTC-aware), dest, origin_code, number, summary}, sorted, deduplicated."""
    legs, seen = [], set()
    for e in events:
        summary = str(e.get("summary") or "")
        m = FLIGHT_RE.search(summary)
        dep, arr = _parse_dt(str(e.get("start", "")), tz), _parse_dt(str(e.get("end", "")), tz)
        if not m or not dep or not arr or len(str(e.get("start", ""))) == 10:
            continue
        key = (summary, dep.isoformat())
        if key in seen:
            continue
        seen.add(key)
        num = re.search(r"\(([^)]+)\)", summary)
        origin = _airport(str(e.get("location") or ""))
        legs.append({"dep": dep, "arr": arr, "dest": m.group(1).strip(), "summary": summary,
                     "number": num.group(1) if num else "", "origin": origin,
                     "origin_text": str(e.get("location") or "").strip()})
    legs.sort(key=lambda f: f["dep"])
    return legs


def journeys(legs: list[dict[str, Any]], connection_hours: float = 12) -> list[list[dict[str, Any]]]:
    """Group legs into journeys: a stop shorter than `connection_hours` is a connection."""
    out: list[list[dict[str, Any]]] = []
    for leg in legs:
        if out and leg["dep"] - out[-1][-1]["arr"] < timedelta(hours=connection_hours):
            out[-1].append(leg)
        else:
            out.append([leg])
    return out


def _clock(dt: datetime) -> str:
    return f"{dt:%-I:%M %p}".replace(":00 ", " ")


def _when(dt: datetime, ref: date) -> str:
    """"7:30 PM" today, else "Thu 10:20 AM"."""
    return _clock(dt) if dt.date() == ref else f"{dt:%a} {_clock(dt)}"


def _offset_text(dest_tz: ZoneInfo, home_tz, at: datetime) -> tuple[str, float]:
    a = at.astimezone(dest_tz).utcoffset() or timedelta()
    b = at.astimezone(home_tz).utcoffset() or timedelta()
    hours = (a - b).total_seconds() / 3600
    if not hours:
        return "Same time as home", 0
    h = f"{abs(hours):g} hour{'s' * (abs(hours) != 1)}"
    return f"{h} {'ahead of' if hours > 0 else 'behind'} home", hours


def _duration(td: timedelta) -> str:
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


async def _leg_tz(ctx: GeneratorContext, leg: dict[str, Any], dest_geo_tz: str | None) -> tuple[Any, Any]:
    """(origin tz, arrival tz) for a leg."""
    home_tz = ctx.now.tzinfo
    origin_tz = ZoneInfo(leg["origin"][2]) if leg["origin"] else home_tz
    dest_code = next((c for c, (city, _) in AIRPORTS.items() if city.lower() == leg["dest"].lower()), None)
    if dest_code:
        return origin_tz, ZoneInfo(AIRPORTS[dest_code][1])
    g = await _geocode(ctx, leg["dest"])
    if g and g.get("timezone"):
        return origin_tz, ZoneInfo(g["timezone"])
    return origin_tz, ZoneInfo(dest_geo_tz) if dest_geo_tz else home_tz


async def _journey_lines(ctx: GeneratorContext, journey: list[dict[str, Any]], dest_tz: str | None) -> list[str]:
    home_tz = ctx.now.tzinfo
    today = ctx.now.date()
    lines = []
    for i, leg in enumerate(journey):
        o_tz, a_tz = await _leg_tz(ctx, leg, dest_tz)
        dep, arr = leg["dep"].astimezone(o_tz), leg["arr"].astimezone(a_tz)
        origin = leg["origin"][0] if leg["origin"] else (leg["origin_text"] or "?")
        line = f"**{leg['number'] or 'Flight'}** {origin} {_when(dep, today)}"
        if dep.utcoffset() != dep.astimezone(home_tz).utcoffset():
            line += f" ({_when(dep.astimezone(home_tz), dep.date())} home time)"
        line += f" to {leg['dest']} {_when(arr, dep.date())}"
        if arr.utcoffset() != arr.astimezone(home_tz).utcoffset():
            line += f" ({_when(arr.astimezone(home_tz), dep.date())} home time)"
        line += f", {_duration(leg['arr'] - leg['dep'])}"
        lines.append(line)
        if i + 1 < len(journey):
            gap = journey[i + 1]["dep"] - leg["arr"]
            tight = " **(tight)**" if gap < timedelta(minutes=60) else ""
            lines.append(f"Connection in {leg['dest']}: {_duration(gap)}{tight}")
    return lines


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    units = opts.get("units", "fahrenheit")
    u = "°F" if units == "fahrenheit" else "°C"
    today = ctx.now.date()
    itin = load_itinerary(ctx.project_root) if ctx.project_root else {}
    stay = next_stay(itin, today, int(opts.get("within_days", 3)))
    if not stay:
        return []
    place = str(stay["place"])
    city = place.split(",")[0]
    start, end = date.fromisoformat(stay["from"]), date.fromisoformat(stay.get("to") or stay["from"])

    try:
        events = await _events(ctx, ctx.now - timedelta(days=2),
                               datetime.combine(end + timedelta(days=2), datetime.min.time(), ctx.now.tzinfo))
    except Exception as e:  # noqa: BLE001
        ctx.notes.append(f"Trip briefing: calendar unavailable ({e})")
        events = []
    legs = [f for f in parse_flights(events, ctx.now.tzinfo) if f["arr"] >= ctx.now - timedelta(hours=6)]
    trips = journeys(legs)
    out_j = next((j for j in trips if j[-1]["arr"].date() <= start + timedelta(days=1)
                  and j[-1]["arr"].date() >= start - timedelta(days=2)), None)
    back_j = next((j for j in trips if j is not out_j and j[0]["dep"].date() >= end - timedelta(days=1)), None)

    geo = await _geocode(ctx, place)
    dest_tz = ZoneInfo(geo["timezone"]) if geo and geo.get("timezone") else None
    home_geo = await _geocode(ctx, opts["home"])
    abroad = bool(geo and home_geo and geo.get("country_code") and geo.get("country_code") != home_geo.get("country_code"))

    cards: list[Card] = []
    # --- getting there -----------------------------------------------------------------------------
    days_to = (start - today).days
    when = ("starts today" if days_to == 0 else "starts tomorrow" if days_to == 1
            else f"starts {start:%A}" if days_to > 1 else "is under way")
    title = f"{city}, {start:%b} {start.day} to {end:%b} {end.day}"
    body = [f"Your {city} trip {when}."]
    items: list[str] = []
    if out_j and out_j[0]["dep"] > ctx.now - timedelta(hours=1):
        first = out_j[0]["dep"].astimezone(ctx.now.tzinfo)
        body = [f"**You fly {('tonight' if first.hour >= 17 else 'today') if first.date() == today else first.strftime('%A')} "
                f"at {_clock(first)}.** {body[0]}"]
        title = f"{city} trip: you fly {'today' if first.date() == today else first.strftime('%A')} at {_clock(first)}"
        items = await _journey_lines(ctx, out_j, dest_tz.key if dest_tz else None)
        total = out_j[-1]["arr"] - out_j[0]["dep"]
        body.append(f"Total travel time {_duration(total)}.")
    elif not legs:
        body.append("No flights on the calendar for this trip.")
    cards.append(Card(section=ctx.section, kind="stat", priority=1, title=title, body=" ".join(body), items=items))

    # --- the place -----------------------------------------------------------------------------------
    facts: list[str] = []
    if dest_tz:
        diff, hours = _offset_text(dest_tz, ctx.now.tzinfo, ctx.now)
        local = ctx.now.astimezone(dest_tz)
        facts.append(f"Local time as this was printed: {local:%a} {_clock(local)}. {diff}.")
        if hours:
            facts.append(f"At 9 AM in {city} it is {_clock((datetime(2000, 1, 1, 9) - timedelta(hours=hours)))} at home.")
    country = COUNTRIES.get(str((geo or {}).get("country_code") or "").upper())
    if abroad and country:
        cur, plugs, volts = country
        home_c = COUNTRIES.get(str((home_geo or {}).get("country_code") or "").upper())
        facts.append(f"Money: {cur}.")
        plug_line = f"Plugs: type {plugs}, {volts}."
        if home_c and home_c[1] != plugs:
            plug_line += " Pack an adapter" + (" (most laptop and phone chargers handle the voltage)." if home_c[2] != volts else ".")
        facts.append(plug_line)
        facts.append("Passport, and check it is valid for the whole stay.")
    if facts:
        cards.append(Card(section=ctx.section, priority=2, title=f"Know before you go: {city}", items=facts))

    # --- weather and packing --------------------------------------------------------------------------
    if geo:
        try:
            days = (end - today).days + 1
            fc = await _forecast(ctx, geo, max(1, min(15, days)), units)
        except Exception as e:  # noqa: BLE001
            fc = None
            ctx.notes.append(f"Trip briefing: no forecast for {place} ({e})")
        ds = [(d, _day(fc, d)) for d in (start + timedelta(days=i) for i in range((end - start).days + 1))] if fc else []
        ds = [(d, x) for d, x in ds if x]
        if ds:
            rows = ["| Day | Sky | High / low | Rain |", "|---|---|---|---|"]
            for d, x in ds:
                rows.append(f"| {d:%a %-d} | {WMO.get(x['weather_code'], '?')} | {round(x['temperature_2m_max'])}° / "
                            f"{round(x['temperature_2m_min'])}° | {x['precipitation_probability_max'] or 0}% |")
            xs = [x for _, x in ds]
            pack = wear({"apparent_temperature_min": min(x["apparent_temperature_min"] for x in xs),
                         "apparent_temperature_max": max(x["apparent_temperature_max"] for x in xs),
                         "precipitation_probability_max": max(x["precipitation_probability_max"] or 0 for x in xs),
                         "weather_code": max(xs, key=lambda x: x["precipitation_probability_max"] or 0)["weather_code"],
                         "wind_speed_10m_max": max(x["wind_speed_10m_max"] or 0 for x in xs)}, units)
            wet = sum(1 for x in xs if (x["precipitation_probability_max"] or 0) >= 50)
            lo, hi = min(x["temperature_2m_min"] for x in xs), max(x["temperature_2m_max"] for x in xs)
            missing = (end - start).days + 1 - len(ds)
            pack = pack.replace(" (big swing today)", "")
            summary = ((f"Rain likely on {wet} of {len(ds)} days" if wet else "Mostly dry")
                       + (f" (the forecast covers {len(ds)} of {len(ds) + missing} days)" if missing else "") + ".")
            cards.append(Card(section=ctx.section, priority=2, title=f"Pack for {city}: {round(lo)} to {round(hi)}{u}",
                              body=f"**{pack}** {summary}\n\n" + "\n".join(rows)))

    # --- coming home --------------------------------------------------------------------------------
    if back_j:
        lines = await _journey_lines(ctx, back_j, None)
        first = back_j[0]["dep"].astimezone(dest_tz or ctx.now.tzinfo)
        cards.append(Card(section=ctx.section, kind="brief", priority=3,
                          title=f"Home: {first:%A %b} {first.day}, {_clock(first)} from {back_j[0]['origin'][0] if back_j[0]['origin'] else city}",
                          items=lines))
    return cards
