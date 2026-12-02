"""Tiny keyless tools available to every agent as the "builtin" server.

Anything that needs an account belongs in an MCP server, not here.
"""

from __future__ import annotations

import html
import re
import time
from typing import Any

import feedparser
import httpx

_WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "heavy freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
    77: "snow grains", 80: "light showers", 81: "showers", 82: "violent showers", 85: "snow showers",
    86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "severe thunderstorm",
}


async def get_weather(location: str, days: int = 7, units: str = "fahrenheit") -> str:
    async with httpx.AsyncClient(timeout=20) as http:
        geo = (await http.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": location.split(",")[0].strip(), "count": 5},
        )).json().get("results") or []
        if not geo:
            return f"Location not found: {location}"
        # Prefer a match on the rest of the string (state/country), if given.
        hint = location.lower()
        g = next((r for r in geo if (r.get("admin1") or "").lower() in hint or (r.get("country") or "").lower() in hint), geo[0])
        fc = (await http.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto",
            "forecast_days": max(1, min(days, 14)), "temperature_unit": units,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        })).json()
    u = "°F" if units == "fahrenheit" else "°C"
    cur = fc.get("current", {})
    lines = [
        f"Weather for {g['name']}, {g.get('admin1', '')}, {g.get('country', '')}",
        f"Now: {cur.get('temperature_2m')}{u} (feels {cur.get('apparent_temperature')}{u}), "
        f"{_WMO.get(cur.get('weather_code'), '?')}, wind {cur.get('wind_speed_10m')} km/h",
    ]
    d = fc.get("daily", {})
    for i, day in enumerate(d.get("time", [])):
        lines.append(
            f"{day}: {_WMO.get(d['weather_code'][i], '?')}, high {d['temperature_2m_max'][i]}{u} "
            f"low {d['temperature_2m_min'][i]}{u}, precip {d['precipitation_probability_max'][i]}%, "
            f"sunrise {d['sunrise'][i][-5:]} sunset {d['sunset'][i][-5:]}"
        )
    return "\n".join(lines)


async def read_rss(url: str, limit: int = 8, max_age_hours: int = 48) -> str:
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "kindle-update/0.1"}) as http:
        text = (await http.get(url)).text
    feed = feedparser.parse(text)
    cutoff = time.time() - max_age_hours * 3600
    out = [f"Feed: {feed.feed.get('title', url)}"]
    for e in feed.entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        if ts and time.mktime(ts) < cutoff:
            continue
        summary = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", e.get("summary") or "")).split())[:300]
        img = next((m.get("url") for m in (e.get("media_thumbnail") or []) + (e.get("media_content") or []) if m.get("url")), None)
        img = img or next((l.get("href") for l in e.get("links", []) if str(l.get("type", "")).startswith("image/")), None)
        out.append(f"- {e.get('title', '').strip()}\n  link: {e.get('link', '')}" + (f"\n  image: {img}" if img else "") + f"\n  {summary}")
        if len(out) > limit:
            break
    return "\n".join(out) if len(out) > 1 else f"No entries in the last {max_age_hours}h for {url}"


BUILTIN_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_weather",
        "description": "Current conditions and daily forecast for a place name (e.g. 'Philadelphia, Pennsylvania').",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {"type": "string"},
                "days": {"type": "integer", "default": 7},
                "units": {"type": "string", "enum": ["fahrenheit", "celsius"], "default": "fahrenheit"},
            },
            "required": ["location"],
        },
        "fn": get_weather,
    },
    {
        "name": "read_rss",
        "description": "Recent entries (title, link, summary) from an RSS/Atom feed URL.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
                "max_age_hours": {"type": "integer", "default": 48},
            },
            "required": ["url"],
        },
        "fn": read_rss,
    },
]
