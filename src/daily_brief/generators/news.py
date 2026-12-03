"""Real news from RSS feeds, grouped into desks, with photos and optional full article text. No LLM.

Each feed becomes its own heading on the page (World, US, Tech…). With `full_text: N`, the top N stories of each
desk include the article itself (extracted with trafilatura), so you can actually read the news on the Kindle.
"""

from __future__ import annotations

import asyncio
import calendar
import html
import re
import time
from typing import Any

import feedparser

from ..models import Card
from . import GeneratorContext

NAME = "news"
DESCRIPTION = "Headlines from your RSS feeds by desk, with photos and optional full article text to read. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "feeds": [
        {"desk": "World", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "count": 4},
        {"desk": "U.S.", "url": "https://feeds.npr.org/1001/rss.xml", "count": 3},
        {"desk": "Tech", "url": "https://hnrss.org/frontpage?points=300", "count": 3},
    ],
    "max_age_hours": 36,
    "full_text": 1,  # top N stories per desk include the article text (0 = headlines only)
    "max_words": 700,  # cap on article text
    "photos": 1,  # photos for the top N stories per desk
}


OPTIONS_SCHEMA = [
    {"key": "feeds", "label": "Desks", "type": "list", "add_label": "Add desk",
     "help": "Each desk is a heading on The News page, filled from an RSS feed.",
     "fields": [{"key": "desk", "label": "Desk", "type": "text"},
                {"key": "url", "label": "RSS feed URL", "type": "text", "wide": True},
                {"key": "count", "label": "Stories", "type": "number", "min": 1, "max": 15}]},
    {"key": "full_text", "label": "Full articles per desk", "type": "number", "min": 0, "max": 10,
     "help": "The top stories of each desk include the whole article to read."},
    {"key": "max_words", "label": "Words per article (max)", "type": "number", "min": 100, "max": 5000},
    {"key": "photos", "label": "Photos per desk", "type": "number", "min": 0, "max": 10},
    {"key": "max_age_hours", "label": "Skip stories older than (hours)", "type": "number", "min": 1},
]


def _clean(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())


def _first_image(e: Any) -> str | None:
    for m in (e.get("media_thumbnail") or []) + (e.get("media_content") or []):
        if m.get("url"):
            return m["url"]
    return next((l.get("href") for l in e.get("links", []) if str(l.get("type", "")).startswith("image/")), None)


def _is_page_chrome(para: str) -> bool:
    """Leftovers of the article page ("- Published", "Share", "Advertisement"): short lines with no sentence."""
    words = para.lstrip("-*• ").split()
    return len(words) <= 3 and not para.rstrip().endswith((".", "?", "!", "\"", "”"))


def _site(url: str) -> str:
    host = re.sub(r"^https?://", "", url).split("/")[0]
    return host.removeprefix("www.")


async def _article_text(ctx: GeneratorContext, url: str, max_words: int) -> str:
    try:
        import trafilatura
    except ImportError:
        return ""
    try:
        r = await ctx.http.get(url)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return ""
        text = await asyncio.to_thread(trafilatura.extract, r.text, include_comments=False, include_tables=False,
                                       favor_precision=True)
    except Exception:  # noqa: BLE001
        return ""
    if not text:
        return ""
    words, out = 0, []
    for para in [p.strip() for p in text.split("\n") if p.strip()]:
        if _is_page_chrome(para):
            continue
        out.append(para)
        words += len(para.split())
        if words >= max_words:
            out.append(f"[Continue reading at {_site(url)}]({url})")
            break
    return "\n\n".join(out)


async def _desk(ctx: GeneratorContext, feed: dict[str, Any], seen: set[str]) -> list[Card]:
    opts = ctx.options
    r = await ctx.http.get(feed["url"])
    parsed = feedparser.parse(r.text)
    desk = feed.get("desk") or parsed.feed.get("title") or "News"
    cutoff = time.time() - float(opts.get("max_age_hours", 36)) * 3600
    entries = []
    for e in parsed.entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        title = _clean(e.get("title", ""))
        key = title.lower()[:60]
        if (ts and calendar.timegm(ts) < cutoff) or not title or key in seen:
            continue
        seen.add(key)
        entries.append(e)
        if len(entries) >= int(feed.get("count", 3)):
            break

    full_n, photo_n = int(opts.get("full_text", 0) or 0), int(opts.get("photos", 0) or 0)

    async def card(i: int, e: Any) -> Card:
        link = e.get("link", "")
        summary = _clean(e.get("summary", ""))
        if len(summary) > 320:
            summary = summary[:317].rsplit(" ", 1)[0] + "…"
        body = summary
        if i < full_n and link:
            body = await _article_text(ctx, link, int(opts.get("max_words", 700))) or summary
            first, _, rest = body.partition("\n\n")
            if rest and _clean(first).lower() == _clean(e.get("title", "")).lower():
                body = rest  # the article repeated its own headline
        img = ""
        if i < photo_n:
            thumb = _first_image(e)
            img = (await ctx.images.from_url(thumb) or "") if thumb else ""
            if (not img or ctx.images.width(img) < 400) and link:
                img = await ctx.images.og_image(link) or img
        return Card(section=desk, title=_clean(e.get("title", "")), body=body, link=link, image=img,
                    kind="card" if i < max(full_n, 1) else "brief", priority=2 if i == 0 else 3)

    return list(await asyncio.gather(*(card(i, e) for i, e in enumerate(entries))))


async def build(ctx: GeneratorContext) -> list[Card]:
    seen: set[str] = set()
    cards: list[Card] = []
    for feed in ctx.options.get("feeds") or []:  # in order, so de-duplication favours earlier desks
        try:
            cards += await _desk(ctx, feed, seen)
        except Exception as e:  # noqa: BLE001
            ctx.notes.append(f"News: {feed.get('desk') or feed.get('url')}: {type(e).__name__}: {e}")
    return cards
