"""Your feeds: the built-in RSS reader (feeds.py), printed without repeats.

Each build polls your subscriptions and looks at what no edition has printed yet. The utility model picks, against
your interests, a few items to print as the whole article and a few more to summarise; the rest of the newest
items are listed as headlines. Everything printed is remembered, so tomorrow's paper (or a second edition today)
only has new items. Without a model the newest items print in full and the feed's own blurb stands in for summaries.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .. import feeds as reader
from ..models import Card
from . import GeneratorContext
from .clippings import cap_words, to_markdown

NAME = "feeds"
DESCRIPTION = ("Your own RSS reader: whole articles and AI summaries of what you subscribe to, never the same item "
               "twice.")
DEFAULT_OPTIONS: dict[str, Any] = {
    "feeds": [],
    "interests": "",
    "full_articles": 2,
    "summaries": 4,
    "headlines": 8,
    "max_age_hours": 72,
    "max_words": 2500,
    "photos": True,
    "ai_pick": True,
}

OPTIONS_SCHEMA = [
    {"key": "feeds", "label": "Subscriptions", "type": "list", "add_label": "Add feed",
     "help": "Any RSS or Atom feed: blogs, newsletters, YouTube channels, subreddits. Import a whole OPML file "
             "from the Ask chat (\"import my OPML\").",
     "fields": [{"key": "name", "label": "Name", "type": "text"},
                {"key": "url", "label": "Feed URL", "type": "text", "wide": True},
                {"key": "mode", "label": "Print", "type": "select", "line": 2,
                 "choices": [[k, v] for k, v in reader.MODES.items()]},
                {"key": "about", "label": "What you care about from this feed", "type": "text", "wide": True,
                 "line": 2}]},
    {"key": "interests", "label": "What you care about (all feeds)", "type": "text",
     "help": "Plain words for the AI picking what to print in full, e.g. \"self-hosting, e-ink, policy deep dives; "
             "skip product launches\". Each feed can add its own."},
    {"key": "full_articles", "label": "Whole articles", "type": "number", "min": 0, "max": 10},
    {"key": "summaries", "label": "Summaries", "type": "number", "min": 0, "max": 20},
    {"key": "headlines", "label": "More headlines", "type": "number", "min": 0, "max": 40},
    {"key": "max_age_hours", "label": "Skip items older than (hours)", "type": "number", "min": 6},
    {"key": "max_words", "label": "Words per article (max)", "type": "number", "min": 200, "max": 20000},
    {"key": "photos", "label": "Photos", "type": "bool"},
    {"key": "ai_pick", "label": "Let AI pick and summarise", "type": "bool",
     "help": "Off: the newest items print in full, no model calls."},
]


async def build(ctx: GeneratorContext) -> list[Card]:
    o = ctx.options
    store = ctx.state.store
    subs = [{"name": str(f.get("name") or ""), "url": str(f.get("url") or "").strip(),
             "mode": str(f.get("mode") or "auto") if f.get("mode") in reader.MODES else "auto",
             "about": str(f.get("about") or "")}
            for f in o.get("feeds") or [] if isinstance(f, dict) and str(f.get("url") or "").strip()]
    if not subs:
        ctx.notes.append(f"{ctx.section}: no feeds yet. Add some in the Sections tab or ask \"subscribe to …\".")
        return []
    _, errors = await reader.poll(store, ctx.http, subs, log=ctx.log)
    ctx.notes += errors
    n_full, n_sum, n_head = (max(0, int(o.get(k) or 0)) for k in ("full_articles", "summaries", "headlines"))
    edition = ctx.edition or ctx.now.strftime("%Y-%m-%d")
    items = store.unread_feed_items([s["url"] for s in subs], reader.since(float(o.get("max_age_hours") or 72)),
                                    limit=150, edition=edition)
    if not items:
        store.mark_feed_items_printed([], edition)
        return []
    by_id = {i["id"]: i for i in items}

    modes = {s["url"]: s["mode"] for s in subs}
    # Only the feeds the AI decides for go to it; the others' items are placed by their mode.
    for_ai = [i for i in items if modes.get(i["feed_url"]) == "auto"][:80]
    chosen = None
    if o.get("ai_pick", True) and for_ai and (n_full or n_sum):
        notes = {i["feed_title"]: s["about"] for s in subs if s["about"] for i in items if i["feed_url"] == s["url"]}
        try:
            chosen = await reader.pick(ctx.cfg, for_ai, n_full, n_sum, str(o.get("interests") or ""), notes)
        except Exception as e:  # noqa: BLE001 - fall back to newest-first
            ctx.notes.append(f"{ctx.section}: AI pick failed ({type(e).__name__}); printed the newest instead.")
    ai_full, ai_sum = chosen or ([], [])
    full_ids, sum_ids, head_ids = reader.allocate(items, modes, ai_full, ai_sum, n_full, n_sum, n_head)

    texts = dict(zip(full_ids + sum_ids, await asyncio.gather(
        *(reader.article(ctx.http, by_id[i]["url"]) for i in full_ids + sum_ids))))
    summaries: dict[int, str] = {}
    if o.get("ai_pick", True) and sum_ids:
        try:
            summaries = await reader.summarize(ctx.cfg, {i: texts[i] or by_id[i]["summary"] for i in sum_ids
                                                         if texts[i] or by_id[i]["summary"]})
        except Exception as e:  # noqa: BLE001
            ctx.notes.append(f"{ctx.section}: summaries failed ({type(e).__name__}); used the feeds' own blurbs.")

    cards: list[Card] = []
    max_words = int(o.get("max_words") or 2500)
    for i in full_ids:
        it = by_id[i]
        text = texts[i] or it["summary"]
        body, cut = cap_words(to_markdown(text), max_words)
        if cut or not texts[i]:
            body += "\n\n*(Continued online.)*"
        img = ""
        if o.get("photos", True):
            img = (await ctx.images.from_url(it["image"]) or "") if it["image"] else ""
            if not img and it["url"]:
                img = await ctx.images.og_image(it["url"]) or ""
        cards.append(Card(section=ctx.section, title=it["title"], body=body, items=[it["feed_title"]],
                          kind="card", priority=2, image=img, link=it["url"]))
    for i in sum_ids:
        it = by_id[i]
        blurb = summaries.get(i) or " ".join(it["summary"].split()[:60])
        cards.append(Card(section=ctx.section, title=it["title"], body=blurb, items=[it["feed_title"]],
                          kind="brief", priority=3, link=it["url"]))
    taken = set(full_ids) | set(sum_ids)
    rest = [by_id[i] for i in head_ids]
    if rest:
        cards.append(Card(section=ctx.section, kind="brief", priority=3, title="Also in your feeds",
                          items=[f"[{it['title']}]({it['url']}) ({it['feed_title']})" if it["url"]
                                 else f"{it['title']} ({it['feed_title']})" for it in rest]))
    store.mark_feed_items_printed([*taken, *(it["id"] for it in rest)], edition)
    return cards
