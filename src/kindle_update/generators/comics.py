"""Comic strips from their RSS feeds, greyscaled for e-ink and never cropped. No AI.

Each feed's newest strip is printed once (state remembers what ran), at most `max_comics` an edition and only
strips from the last `max_age_days`. The image's title text (xkcd's alt text, Dinosaur Comics' hidden line) becomes
the caption. Feeds checked for e-ink legibility: xkcd, Poorly Drawn Lines and Dinosaur Comics (simple line art,
large lettering); Saturday Morning Breakfast Cereal works too but its strips are very tall.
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

NAME = "comics"
DESCRIPTION = "The newest strip from each of your comics' feeds (xkcd with its alt text and others), once each. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "feeds": [
        {"name": "xkcd", "url": "https://xkcd.com/rss.xml"},
        {"name": "Poorly Drawn Lines", "url": "https://poorlydrawnlines.com/feed/"},
        {"name": "Dinosaur Comics", "url": "https://www.qwantz.com/rssfeed.php"},
    ],
    "max_comics": 2,
    "max_age_days": 10,
}
OPTIONS_SCHEMA = [
    {"key": "feeds", "label": "Comics", "type": "list", "add_label": "Add a comic",
     "help": "Any RSS feed whose entries contain the strip as an image (e.g. https://www.smbc-comics.com/comic/rss).",
     "fields": [{"key": "name", "label": "Name", "type": "text"},
                {"key": "url", "label": "Feed URL", "type": "text", "wide": True}]},
    {"key": "max_comics", "label": "Strips per edition", "type": "number", "min": 1, "max": 6},
    {"key": "max_age_days", "label": "Only strips from the last (days)", "type": "number", "min": 1, "max": 60},
]
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_ATTR = re.compile(r'(\w+)\s*=\s*"([^"]*)"|(\w+)\s*=\s*\'([^\']*)\'')
SKIP_IMAGES = ("emoji", "feedburner", "gravatar", "/ads/", "pixel", "share")


def strip_from_entry(e: dict[str, Any]) -> dict[str, str] | None:
    """{image, alt} of the strip in a feed entry: the first real <img> in its content or summary."""
    content = " ".join([*(c.get("value", "") for c in e.get("content") or []), e.get("summary") or ""])
    for tag in _IMG.findall(content):
        attrs = {(m.group(1) or m.group(3)).lower(): html.unescape(m.group(2) if m.group(1) else m.group(4))
                 for m in _ATTR.finditer(tag)}
        src = attrs.get("src", "")
        if not src.startswith(("http://", "https://")) or any(s in src for s in SKIP_IMAGES):
            continue
        alt = attrs.get("title") or ""
        if not alt and attrs.get("alt") and not re.search(r"[-_]|\.(png|jpe?g|gif|webp)$", attrs["alt"], re.I):
            alt = attrs["alt"]
        return {"image": src, "alt": " ".join(alt.split())}
    return None


async def latest(ctx: GeneratorContext, feed: dict[str, str], max_age_days: int) -> dict[str, Any] | None:
    r = await ctx.http.get(feed["url"])
    r.raise_for_status()
    parsed = feedparser.parse(r.text)
    cutoff = time.time() - max_age_days * 86400
    for e in parsed.entries[:5]:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        if ts and calendar.timegm(ts) < cutoff:
            continue
        strip = strip_from_entry(e)
        if strip:
            title = html.unescape(e.get("title") or "").strip()
            name = feed.get("name") or parsed.feed.get("title", "")
            if title.lower().startswith(name.lower()):  # "Saturday Morning Breakfast Cereal - Kill"
                title = title[len(name):].lstrip(" -:").strip()
            return {**strip, "id": e.get("id") or e.get("link") or strip["image"], "title": title,
                    "link": e.get("link", ""), "name": name}
    return None


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    feeds = [f for f in opts.get("feeds") or [] if f.get("url")]
    results = await asyncio.gather(*(latest(ctx, f, int(opts["max_age_days"])) for f in feeds), return_exceptions=True)
    st = ctx.state.load()
    shown: dict[str, str] = st.get("shown", {})
    today = ctx.now.date().isoformat()
    cards: list[Card] = []
    for f, r in zip(feeds, results):
        if isinstance(r, BaseException):
            ctx.log(f"    comics: {f.get('name')}: {r}")
            continue
        if not r or len(cards) >= int(opts["max_comics"]):
            continue
        key = f.get("name") or f["url"]
        if shown.get(key, "").split("|", 1)[-1] == r["id"] and not shown[key].startswith(today):
            continue  # ran in an earlier edition
        img = await ctx.images.from_url(r["image"], crop=False)
        if not img:
            continue
        shown[key] = f"{today}|{r['id']}"
        cards.append(Card(section=ctx.section, priority=3, title=f"{r['name']}: {r['title']}" if r["title"] else r["name"],
                          image=img, image_caption=r["alt"], link=r["link"]))
    ctx.state.save({"shown": shown})
    return cards
