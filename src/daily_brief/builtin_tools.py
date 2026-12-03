"""Tiny keyless tools available to every agent as the "builtin" server.

Anything that needs an account belongs in an MCP server, not here.

web_search uses DuckDuckGo's plain HTML page (no key); results are cached in data/cache/search for a day, which
also keeps replays for section reuse stable within the day. fetch_page returns a page's readable text (trafilatura).
"""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import html
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import feedparser
import httpx

# Set by the newsroom to <project>/data/cache; None falls back to ./data/cache.
CACHE_DIR: Path | None = None
SEARCH_TTL = 24 * 3600
USER_AGENT = "daily-brief/0.1 (self-hosted e-reader newspaper; personal daily digest)"
DDG_URL = "https://html.duckduckgo.com/html/"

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
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "daily-brief/0.1"}) as http:
        text = (await http.get(url)).text
    feed = feedparser.parse(text)
    cutoff = time.time() - max_age_hours * 3600
    out = [f"Feed: {feed.feed.get('title', url)}"]
    for e in feed.entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        if ts and calendar.timegm(ts) < cutoff:
            continue
        summary = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", e.get("summary") or "")).split())[:300]
        img = next((m.get("url") for m in (e.get("media_thumbnail") or []) + (e.get("media_content") or []) if m.get("url")), None)
        img = img or next((l.get("href") for l in e.get("links", []) if str(l.get("type", "")).startswith("image/")), None)
        out.append(f"- {e.get('title', '').strip()}\n  link: {e.get('link', '')}" + (f"\n  image: {img}" if img else "") + f"\n  {summary}")
        if len(out) > limit:
            break
    return "\n".join(out) if len(out) > 1 else f"No entries in the last {max_age_hours}h for {url}"


def _cache_file(kind: str, key: str) -> Path:
    base = (CACHE_DIR or Path("data") / "cache") / kind
    return base / (hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")


def _cache_get(kind: str, key: str, ttl: int) -> Any:
    f = _cache_file(kind, key)
    try:
        if time.time() - f.stat().st_mtime < ttl:
            return json.loads(f.read_text())
    except (OSError, ValueError):
        pass
    return None


def _cache_put(kind: str, key: str, data: Any) -> None:
    f = _cache_file(kind, key)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, ensure_ascii=False))
    except OSError:
        pass


def _ddg_target(href: str) -> str:
    """DuckDuckGo sometimes links through //duckduckgo.com/l/?uddg=<target>."""
    if href.startswith("//"):
        href = "https:" + href
    u = urlparse(href)
    if u.netloc.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        return unquote(parse_qs(u.query).get("uddg", [""])[0])
    return href


def parse_ddg(page: str) -> list[dict[str, str]]:
    """Organic results (title, url, snippet) from DuckDuckGo's HTML results page; ads are dropped."""
    from lxml import html as lh

    if not page.strip():
        return []
    doc = lh.fromstring(page)
    out = []
    for r in doc.xpath('//div[contains(concat(" ", normalize-space(@class), " "), " result ")]'):
        if "result--ad" in r.get("class", "") or r.xpath('.//*[contains(@class, "badge--ad")]'):
            continue
        a = r.xpath('.//a[contains(@class, "result__a")]')
        if not a:
            continue
        url = _ddg_target(a[0].get("href") or "")
        if not url.startswith(("http://", "https://")) or "duckduckgo.com/y.js" in url:
            continue
        snip = r.xpath('.//*[contains(@class, "result__snippet")]')
        out.append({"title": " ".join(a[0].text_content().split()), "url": url,
                    "snippet": " ".join(snip[0].text_content().split()) if snip else ""})
    return out


async def web_search(query: str, max_results: int = 6) -> str:
    query = " ".join(str(query).split())[:300]
    if not query:
        return "TOOL ERROR: empty query"
    max_results = max(1, min(int(max_results or 6), 10))
    results = _cache_get("search", query.lower(), SEARCH_TTL)
    if results is None:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
            r = await http.post(DDG_URL, data={"q": query, "kl": "us-en"})
        if r.status_code != 200:
            return f"TOOL ERROR: search failed (HTTP {r.status_code})"
        results = parse_ddg(r.text)
        if not results and ("anomaly" in r.text.lower() or "captcha" in r.text.lower()):
            return "TOOL ERROR: the search engine is rate-limiting; try again later"
        _cache_put("search", query.lower(), results)
    if not results:
        return f"No results for: {query}"
    lines = [f"Search results for: {query}"]
    for i, x in enumerate(results[:max_results], 1):
        lines.append(f"{i}. {x['title']}\n   {x['url']}" + (f"\n   {x['snippet'][:240]}" if x["snippet"] else ""))
    return "\n".join(lines)


def extract_article(page: str, url: str) -> tuple[str, str]:
    """(title, readable text) of an HTML page."""
    import trafilatura

    text = trafilatura.extract(page, url=url, include_comments=False, include_tables=False, favor_precision=True) or ""
    meta = trafilatura.extract_metadata(page, default_url=url)
    title = (getattr(meta, "title", None) or "") if meta else ""
    return title.strip(), re.sub(r"\n{3,}", "\n\n", text).strip()


async def fetch_page(url: str, max_chars: int = 6000) -> str:
    if not str(url).startswith(("http://", "https://")):
        return "TOOL ERROR: url must start with http:// or https://"
    max_chars = max(500, min(int(max_chars or 6000), 20000))
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
        r = await http.get(url)
    if r.status_code != 200:
        return f"TOOL ERROR: HTTP {r.status_code} for {url}"
    if "html" not in r.headers.get("content-type", "html"):
        return f"TOOL ERROR: not a web page ({r.headers.get('content-type')})"
    title, text = await asyncio.to_thread(extract_article, r.text, str(r.url))
    if not text:
        return f"No readable text found at {url}"
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + f"\n…[cut, {len(text) - max_chars} more chars]"
    return f"{title}\n{r.url}\n\n{text}" if title else f"{r.url}\n\n{text}"


def _project_root() -> Path:
    """The paper's project folder (the newsroom sets CACHE_DIR to <root>/data/cache)."""
    return PROJECT_ROOT or (CACHE_DIR.parent.parent if CACHE_DIR else Path("."))


# Set by the newsroom/CLI when known; otherwise derived from CACHE_DIR.
PROJECT_ROOT: Path | None = None


async def get_itinerary() -> str:
    """Where the reader will be: the reviewed stays (not dismissed), oldest first."""
    from .itinerary import load

    stays = [s for s in load(_project_root()).get("stays", []) if s.get("status") != "dismissed"]
    if not stays:
        return "No trips in the itinerary."
    return "\n".join(f"- {s.get('place')}: {s.get('from')} to {s.get('to')} ({s.get('status', 'detected')}"
                     + (f", from: {s['source']}" if s.get("source") else "") + ")" for s in stays)


def edition_digest(data: dict[str, Any], max_body: int = 150) -> str:
    """A compact Markdown digest of one saved edition (headline, then each section's card titles and gist)."""
    lines = [f"## {data.get('date')}: {data.get('headline', '')}"]
    if data.get("dek"):
        lines.append(str(data["dek"]))
    by_section: dict[str, list[dict[str, Any]]] = {}
    for c in data.get("cards", []):
        if c.get("kind") != "lead":
            by_section.setdefault(str(c.get("section", "")), []).append(c)
    for name, cards in by_section.items():
        lines.append(f"### {name}")
        for c in sorted(cards, key=lambda c: c.get("priority", 2)):
            text = "\n".join(ln for ln in str(c.get("body") or "").splitlines() if not ln.lstrip().startswith("|"))
            body = " ".join(re.sub(r"[*#>_`]+", " ", text).split())
            body = body if len(body) <= max_body else body[:max_body].rsplit(" ", 1)[0] + "…"
            items = "; ".join(str(i)[:80] for i in (c.get("items") or [])[:3])
            lines.append(f"- {c.get('title', '')}" + (f": {body}" if body else "") + (f" [{items}]" if items else ""))
    return "\n".join(lines)


async def read_editions(days: int = 7, section: str = "") -> str:
    from .store import open_store

    days = max(1, min(int(days or 7), 31))
    store = open_store(_project_root())
    today = time.strftime("%Y-%m-%d")  # today's edition is the one being written: leave it out
    eds = sorted((e for e in store.list_editions(limit=days + 1) if e.get("date", "") < today),
                 key=lambda e: e.get("date", ""))[-days:]
    if not eds:
        return "No past editions."
    want = section.strip().lower()
    out = []
    for ed in eds:
        if want:
            ed = {**ed, "cards": [c for c in ed.get("cards", []) if want in str(c.get("section", "")).lower()]}
        out.append(edition_digest(ed))
    return "\n\n".join(out)


async def feed_unread(limit: int = 30, poll: bool = True) -> str:
    """Unread items from the reader's own feed subscriptions (feeds.py), newest first."""
    from . import feeds
    from .store import open_store

    store = open_store(_project_root())
    subs = feeds.subscriptions(store)
    if not subs:
        return "No feed subscriptions yet (add a 'Your feeds' section, or use subscribe_feed)."
    if poll:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
            await feeds.poll(store, http, subs, log=lambda _m: None)
    items = store.unread_feed_items([f["url"] for f in subs], feeds.since(24 * 7), limit=max(1, min(int(limit), 100)))
    if not items:
        return "Nothing unread in the feeds."
    return "\n".join(f"[{i['id']}] {i['title']} ({i['feed_title']}, {i['published'][:10]})\n    {i['url']}"
                     + (f"\n    {i['summary'][:200]}" if i["summary"] else "") for i in items)


async def feed_article(item_id: int, max_chars: int = 12000) -> str:
    """The whole article behind one feed item (by the id feed_unread shows)."""
    from . import feeds
    from .store import open_store

    it = open_store(_project_root()).get_feed_item(int(item_id))
    if not it:
        return f"TOOL ERROR: no feed item {item_id}"
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
        text = await feeds.article(http, it["url"]) or it["summary"]
    max_chars = max(1000, min(int(max_chars or 12000), 40000))
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + "\n…[cut]"
    return f"{it['title']}\n{it['feed_title']} | {it['url']}\n\n{text}"


async def mark_feed_read(item_ids: list[int]) -> str:
    """Mark feed items as read so the paper won't print them."""
    from .store import open_store

    ids = [int(i) for i in item_ids or []]
    open_store(_project_root()).mark_feed_items_read(ids)
    return f"Marked {len(ids)} item(s) read."


BUILTIN_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_itinerary",
        "description": "The reader's reviewed travel itinerary: each stay's place and dates (YYYY-MM-DD).",
        "parameters": {"type": "object", "properties": {}},
        "fn": get_itinerary,
    },
    {
        "name": "read_editions",
        "description": "Past editions of this paper, newest last: each day's headline and every section's card "
                       "titles with a short gist. Optionally only sections whose name contains `section`.",
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "default": 7, "maximum": 31, "description": "How many recent editions"},
                "section": {"type": "string", "default": "", "description": "e.g. 'Phantom' or 'Money'"},
            },
        },
        "fn": read_editions,
    },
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
    {
        "name": "feed_unread",
        "description": "Unread items from the reader's own RSS subscriptions (the paper's feed reader), newest "
                       "first, with ids. Items the paper already printed are not listed.",
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 30, "maximum": 100},
                "poll": {"type": "boolean", "default": True, "description": "Check the feeds for new items first"},
            },
        },
        "fn": feed_unread,
    },
    {
        "name": "feed_article",
        "description": "The whole article behind one feed item, by its id from feed_unread.",
        "parameters": {
            "type": "object",
            "properties": {"item_id": {"type": "integer"}, "max_chars": {"type": "integer", "default": 12000}},
            "required": ["item_id"],
        },
        "fn": feed_article,
    },
    {
        "name": "mark_feed_read",
        "description": "Mark feed items as read (by id) so the paper won't print them.",
        "parameters": {
            "type": "object",
            "properties": {"item_ids": {"type": "array", "items": {"type": "integer"}}},
            "required": ["item_ids"],
        },
        "fn": mark_feed_read,
    },
    {
        "name": "web_search",
        "description": "Search the web (DuckDuckGo). Returns titles, URLs and short snippets; "
                       "use fetch_page to read a result.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 6, "maximum": 10},
            },
            "required": ["query"],
        },
        "fn": web_search,
    },
    {
        "name": "fetch_page",
        "description": "The readable text of a web page (the article without menus or ads), with its title.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "default": 6000},
            },
            "required": ["url"],
        },
        "fn": fetch_page,
    },
]
