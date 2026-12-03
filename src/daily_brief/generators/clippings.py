"""Read-later: articles you sent from your phone (POST /api/clippings), printed in full. No LLM.

Each clipping was fetched when you sent it (title, readable text, photo). An edition prints the oldest pending ones
and marks them delivered; rebuilding that edition prints the same ones again, a later version takes the next ones.
"""

from __future__ import annotations

import re
from typing import Any

from ..models import Card
from . import GeneratorContext

NAME = "clippings"
DESCRIPTION = "Articles you saved to read later (share sheet or API), printed in full. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "max_per_edition": 3,
    "max_words": 2500,
    "photos": True,
}

OPTIONS_SCHEMA = [
    {"key": "max_per_edition", "label": "Articles per edition (max)", "type": "number", "min": 1, "max": 20,
     "help": "The oldest saved articles come first; the rest wait for the next edition."},
    {"key": "max_words", "label": "Words per article (max)", "type": "number", "min": 100, "max": 20000},
    {"key": "photos", "label": "Photos", "type": "bool"},
]


def cap_words(text: str, max_words: int) -> tuple[str, bool]:
    """The text cut at a paragraph (or word) boundary within max_words. Returns (text, was_cut)."""
    words = text.split()
    if len(words) <= max_words:
        return text, False
    out, count = [], 0
    for para in text.split("\n\n"):
        n = len(para.split())
        if count + n > max_words:
            if not out:
                out.append(" ".join(para.split()[:max_words]))
            break
        out.append(para)
        count += n
    return "\n\n".join(out), True


def to_markdown(text: str) -> str:
    """trafilatura text has one paragraph per line; Markdown wants blank lines between them."""
    paras = [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]
    return "\n\n".join(p.replace("*", "\\*") for p in paras)


def clipping_card(c: dict[str, Any], section: str, max_words: int, photos: bool) -> Card:
    body, cut = cap_words(to_markdown(c.get("text") or ""), max_words)
    parts = []
    if c.get("note"):
        parts.append(f"*{c['note'].strip()}*")
    if body:
        parts.append(body)
    else:
        parts.append(f"The article couldn't be fetched ({c.get('error') or 'no readable text'}); open it from the link.")
    if cut:
        parts.append("*(Continued online.)*")
    return Card(
        section=section,
        title=c.get("title") or c.get("site") or c["url"],
        body="\n\n".join(parts),
        items=[c["site"]] if c.get("site") else [],
        kind="card",
        priority=3,
        image=(c.get("image") or "") if photos else "",
        link=c["url"],
    )


async def build(ctx: GeneratorContext) -> list[Card]:
    store = ctx.state.store
    date = getattr(ctx, "edition", "") or ctx.now.strftime("%Y-%m-%d")  # delivered_on holds the edition id
    clips = store.clippings_for_edition(date, int(ctx.options.get("max_per_edition", 3)))
    for c in clips:  # couldn't be read when it was sent (site down, timeout): try once more
        if not c.get("text") and getattr(ctx, "project_root", None):
            from ..intake import fetch_clipping

            art = await fetch_clipping(c["url"], ctx.project_root)
            if art["text"]:
                fields = {k: art[k] for k in ("title", "site", "text", "error")} | {"image": art["image"] or c["image"]}
                store.update_clipping(c["id"], **fields)
                c.update(fields)
    cards = [clipping_card(c, ctx.section, int(ctx.options.get("max_words", 2500)), bool(ctx.options.get("photos", True)))
             for c in clips]
    store.mark_clippings_delivered([c["id"] for c in clips if c["status"] == "pending"], date)
    return cards
