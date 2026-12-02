"""Where will I be? Weekly calendar scan → itinerary you review (kept in the store, see itinerary.py).

Flights are parsed deterministically ("Flight to Dublin (UA 228)"). Other hints (hotels, trips, conferences, all-day
events in another city) go to the small "utility" model in one call. Your confirmations, edits and dismissals are
kept across scans; only untouched "detected" stays are replaced.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from openai import AsyncOpenAI

from . import itinerary
from .agent import chat, parse_json
from .config import role_model, root
from .editor import load_sections
from .generators.weather import DEFAULT_OPTIONS as WEATHER_DEFAULTS, FLIGHT_RE, _match_place, _parse_dt
from .mcp_hub import MCPHub
from .store import open_store

KEPT = {"confirmed", "edited", "dismissed"}


def load_itinerary(cfg: dict[str, Any]) -> dict[str, Any]:
    return itinerary.load(root(cfg))


def save_itinerary(cfg: dict[str, Any], data: dict[str, Any]) -> None:
    itinerary.save(root(cfg), data)


def _weather_options(cfg: dict[str, Any]) -> dict[str, Any]:
    for s in load_sections(open_store(root(cfg))):
        if s.generator == "weather":
            return {**WEATHER_DEFAULTS, **s.options}
    return dict(WEATHER_DEFAULTS)


def _flights(events: list[dict[str, Any]], opts: dict[str, Any], tz) -> list[dict[str, Any]]:
    places = opts.get("places") or {}
    flights = []
    for e in events:
        m = FLIGHT_RE.search(e.get("summary") or "")
        s, en = _parse_dt(e.get("start", ""), tz), _parse_dt(e.get("end", ""), tz)
        if m and s and en:
            flights.append({"dest": _match_place(m.group(1), places) or m.group(1).strip(), "dep": s, "arr": en,
                            "summary": e.get("summary", "")})
    return sorted(flights, key=lambda f: f["dep"])


def _flight_stays(events: list[dict[str, Any]], opts: dict[str, Any], tz) -> list[dict[str, Any]]:
    flights = _flights(events, opts, tz)
    gap = timedelta(hours=float(opts.get("connection_hours", 12)))
    stays = []
    for i, f in enumerate(flights):
        nxt = flights[i + 1] if i + 1 < len(flights) else None
        if nxt and nxt["dep"] - f["arr"] < gap:
            continue  # a connection
        if f["dest"] == opts["home"] or f["dest"].split(",")[0] == opts["home"].split(",")[0]:
            continue  # coming home
        to = nxt["dep"].date() if nxt else f["arr"].date() + timedelta(days=7)
        stays.append({"place": f["dest"], "from": f["arr"].date().isoformat(), "to": to.isoformat(),
                      "source": f["summary"] + ("" if nxt else " (no return flight found; ends after a week)")})
    return stays


EXTRACT = """Today is {today}. {owner} lives in {home}. Below are calendar events for the next {days} days
(start, end, title, location). Flights are already handled; ignore them.

Find events that mean {owner} will physically be in a DIFFERENT city than {home}: hotel or Airbnb stays, trips,
conferences or events with a physical address elsewhere, all-day "in <city>" events. Ignore online meetings, bills,
sports fixtures, and anything in {home}. Merge overlapping evidence for the same city into one stay.

Reply with ONLY JSON: {{"stays": [{{"place": "City, Region or Country", "from": "YYYY-MM-DD", "to": "YYYY-MM-DD",
"source": "the event title(s) that show it"}}]}}. If none, {{"stays": []}}.

Events:
{events}"""


async def _model_stays(cfg: dict[str, Any], events: list[dict[str, Any]], opts: dict[str, Any], today: date,
                       days: int) -> list[dict[str, Any]]:
    model = role_model(cfg, "utility")
    rows = []
    for e in events:
        title = (e.get("summary") or "").strip()
        loc = (e.get("location") or "").strip()
        if not title or FLIGHT_RE.search(title) or "meet.google" in loc or "zoom.us" in loc:
            continue
        rows.append(f"{e.get('start', '')[:16]} → {e.get('end', '')[:16]} | {title[:90]} | {loc[:80]}")
    if not model or not rows:
        return []
    llm = cfg.get("llm") or {}
    client = AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none", timeout=90)
    paper = cfg.get("paper") or {}
    prompt = EXTRACT.format(today=today.isoformat(), owner=paper.get("owner", "the reader"), home=opts["home"],
                            days=days, events="\n".join(rows[:300]))
    resp = await chat(client, role="utility", model=model, messages=[{"role": "user", "content": prompt}])
    data = parse_json(resp.choices[0].message.content or "{}")
    out = []
    for s in data.get("stays", []):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(s.get("from", ""))) and s.get("place"):
            out.append({"place": str(s["place"]), "from": str(s["from"]), "to": str(s.get("to") or s["from"]),
                        "source": str(s.get("source", ""))[:200]})
    return out


def _overlaps(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return a["from"] <= b["to"] and b["from"] <= a["to"]


async def scan(cfg: dict[str, Any], days: int = 60, log=print) -> dict[str, Any]:
    """Scan the calendar and merge new detections into the itinerary. Returns a summary."""
    opts = _weather_options(cfg)
    tz = ZoneInfo((cfg.get("paper") or {}).get("timezone", "UTC"))
    now = datetime.now(tz)
    server = opts.get("server", "homeserver")
    skip = set(opts.get("skip_calendars") or [])
    async with MCPHub({server: (cfg.get("mcp_servers") or {}).get(server, {})}, verbose=False) as hub:
        if server in hub.errors:
            raise RuntimeError(f"Calendar server '{server}' unavailable: {hub.errors[server]}")
        cals = await hub.call_json(server, "caldav_list-calendars")
        gate = asyncio.Semaphore(2)

        async def one(c: dict[str, Any]) -> list[dict[str, Any]]:
            async with gate:
                try:
                    r = await hub.call_json(server, "caldav_list-events", {
                        "calendarUrl": c["url"], "start": (now - timedelta(days=14)).isoformat(),
                        "end": (now + timedelta(days=days)).isoformat()})
                    return r if isinstance(r, list) else []
                except Exception as e:  # noqa: BLE001
                    log(f"calendar {c.get('displayName')}: {e}")
                    return []

        events = [e for evs in await asyncio.gather(*(one(c) for c in cals if c.get("displayName") not in skip))
                  for e in evs]
    log(f"Read {len(events)} events")

    found = _flight_stays(events, opts, tz)
    try:
        extra = await _model_stays(cfg, events, opts, now.date(), days)
    except Exception as e:  # noqa: BLE001
        log(f"Model pass skipped: {e}")
        extra = []
    for s in extra:  # flights are more reliable; drop model stays that overlap a flight stay for the same place
        if not any(_overlaps(s, f) and s["place"].split(",")[0] == f["place"].split(",")[0] for f in found):
            found.append(s)
    found = [s for s in found if s["to"] >= now.date().isoformat()]

    data = load_itinerary(cfg)
    kept = [s for s in data["stays"] if s.get("status") in KEPT]
    added = 0
    stays = list(kept)
    for s in found:
        if any(_overlaps(s, k) and s["place"].split(",")[0] == k["place"].split(",")[0] for k in kept):
            continue  # you already decided about this one
        s = {**s, "status": "detected",
             "id": re.sub(r"[^a-z0-9]+", "-", f"{s['place'].split(',')[0]}-{s['from']}".lower()).strip("-")}
        stays.append(s)
        added += 1
    data["stays"] = [s for s in stays if s["to"] >= (now.date() - timedelta(days=30)).isoformat()]
    data["last_scan"] = now.isoformat(timespec="minutes")
    # Departure times, so the scheduler can build the paper before you leave (travelplan.py).
    data["flights"] = [{"dep": f["dep"].isoformat(timespec="minutes"), "arr": f["arr"].isoformat(timespec="minutes"),
                        "dest": f["dest"], "summary": f["summary"]}
                       for f in _flights(events, opts, tz) if f["dep"] >= now - timedelta(days=1)]
    save_itinerary(cfg, data)
    return {"events": len(events), "detected": added, "stays": data["stays"], "last_scan": data["last_scan"]}


def set_stay(cfg: dict[str, Any], stay_id: str | None, changes: dict[str, Any]) -> dict[str, Any]:
    """Create (stay_id None) or change a stay. Any user change marks it edited/confirmed so scans keep it."""
    data = load_itinerary(cfg)
    if stay_id is None:
        place, frm = str(changes.get("place", "")).strip(), str(changes.get("from", ""))
        if not place or not frm:
            raise ValueError("A stay needs a place and a start date.")
        stay = {"id": re.sub(r"[^a-z0-9]+", "-", f"{place.split(',')[0]}-{frm}".lower()).strip("-"),
                "place": place, "from": frm, "to": str(changes.get("to") or frm), "source": "Added by you",
                "status": "edited"}
        data["stays"].append(stay)
    else:
        stay = next((s for s in data["stays"] if s.get("id") == stay_id), None)
        if not stay:
            raise ValueError(f"No stay with id {stay_id}")
        if changes.get("delete"):
            data["stays"].remove(stay)
            save_itinerary(cfg, data)
            return {"deleted": stay_id}
        for k in ("place", "from", "to", "note", "depart"):
            if k in changes and changes[k] is not None:
                stay[k] = str(changes[k])
        if changes.get("status") in ("confirmed", "dismissed", "detected", "edited"):
            stay["status"] = changes["status"]
        elif any(k in changes for k in ("place", "from", "to")):
            stay["status"] = "edited"
    save_itinerary(cfg, data)
    return stay


def stays_json(cfg: dict[str, Any]) -> str:
    return json.dumps(load_itinerary(cfg), ensure_ascii=False)
