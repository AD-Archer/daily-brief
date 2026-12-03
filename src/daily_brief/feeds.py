"""The built-in feed reader: your RSS/Atom subscriptions, every item seen, and which edition printed it.

Subscriptions are the `feeds` list of the section that uses the `feeds` generator (so they're edited in the
Sections tab like any option); `subscribe`/`unsubscribe`/`import_opml` change that list. Items live in the store's
`feed_items` table. An item is unread until an edition prints it (or the Ask chat marks it read), so nothing is
printed twice; rebuilding the same edition can print its own items again.

`pick` asks the utility model which unread items deserve the whole article and which a short summary, against the
reader's stated interests; `summarize` writes those summaries from the article text. Neither may add facts.
"""

from __future__ import annotations

import asyncio
import calendar
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser
import httpx

from .store import Store

GENERATOR = "feeds"


# --- subscriptions --------------------------------------------------------------------------------------------


def feeds_section(store: Store) -> dict[str, Any] | None:
    """The section that prints the feed reader (the first one using the `feeds` generator):
    {"slug", "meta", "options"}, or None."""
    for slug, meta, _ in sorted(store.list_sections(), key=lambda r: (int(r[1].get("order", 50)), r[0])):
        if meta.get("generator") == GENERATOR:
            return {"slug": slug, "meta": meta, "options": meta.get("options") or {}}
    return None


def subscriptions(store: Store) -> list[dict[str, str]]:
    """[{"name", "url"}] from the feeds section's options ([] if there's no such section)."""
    s = feeds_section(store)
    feeds = ((s or {}).get("options") or {}).get("feeds") or []
    return [{"name": str(f.get("name") or ""), "url": str(f["url"]).strip()}
            for f in feeds if isinstance(f, dict) and str(f.get("url") or "").strip()]


def parse_opml(text: str) -> list[dict[str, str]]:
    """Feeds in an OPML export (any reader): [{"name", "url"}], in order, without duplicates."""
    try:
        root = ET.fromstring(text.strip().encode())
    except ET.ParseError as e:
        raise ValueError(f"Not an OPML file: {e}") from e
    out, seen = [], set()
    for o in root.iter("outline"):
        url = (o.get("xmlUrl") or o.get("xmlurl") or "").strip()
        if url and url not in seen:
            seen.add(url)
            out.append({"name": (o.get("title") or o.get("text") or "").strip(), "url": url})
    return out


def merge_subscriptions(current: list[dict[str, Any]], new: list[dict[str, str]]) -> tuple[list[dict[str, Any]], int]:
    """`current` plus the feeds in `new` it doesn't have yet (by URL). Returns (list, how many were added)."""
    have = {str(f.get("url", "")).strip() for f in current}
    added = [f for f in new if f["url"] not in have]
    return [*current, *added], len(added)


# --- polling --------------------------------------------------------------------------------------------------


def _clean(s: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return " ".join(re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", text).split())  # zero-width characters


def _image(e: Any) -> str:
    for m in (e.get("media_thumbnail") or []) + (e.get("media_content") or []):
        if m.get("url") and not str(m.get("medium", "image")).startswith(("video", "audio")):
            return m["url"]
    return next((l.get("href") for l in e.get("links", []) if str(l.get("type", "")).startswith("image/")), "") or ""


def parse_feed(text: str, feed_url: str, name: str = "") -> list[dict[str, Any]]:
    """Items of one feed, ready for Store.add_feed_items."""
    parsed = feedparser.parse(text)
    title = name or _clean(parsed.feed.get("title", "")) or re.sub(r"^https?://(www\.)?", "", feed_url).split("/")[0]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    items = []
    for e in parsed.entries:
        link = e.get("link") or ""
        guid = e.get("id") or link or e.get("title") or ""
        if not guid:
            continue
        ts = e.get("published_parsed") or e.get("updated_parsed")
        published = (datetime.fromtimestamp(calendar.timegm(ts), timezone.utc).isoformat(timespec="seconds")
                     if ts else now)
        content = (e.get("content") or [{}])[0].get("value", "") if e.get("content") else ""
        items.append({"feed_url": feed_url, "feed_title": title, "guid": guid, "url": link,
                      "title": _clean(e.get("title", "")) or "(untitled)",
                      "summary": _clean(e.get("summary", "") or content)[:2000],
                      "image": _image(e), "published": published})
    return items


async def poll(store: Store, http: httpx.AsyncClient, feeds: list[dict[str, str]],
               log=print) -> tuple[int, list[str]]:
    """Fetch every subscription and remember new items. Returns (new items, errors)."""
    errors: list[str] = []
    gate = asyncio.Semaphore(6)

    async def one(f: dict[str, str]) -> list[dict[str, Any]]:
        async with gate:
            try:
                r = await http.get(f["url"], timeout=20)
                r.raise_for_status()
                return parse_feed(r.text, f["url"], f.get("name", ""))
            except Exception as e:  # noqa: BLE001 - one bad feed never stops the others
                errors.append(f"feed {f.get('name') or f['url']}: {type(e).__name__}: {str(e)[:120]}")
                return []

    results = await asyncio.gather(*(one(f) for f in feeds))
    new = store.add_feed_items([i for r in results for i in r])
    store.prune_feed_items()
    log(f"feeds: {len(feeds)} polled, {new} new items" + (f", {len(errors)} failed" if errors else ""))
    return new, errors


def since(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


# --- articles -------------------------------------------------------------------------------------------------


async def article(http: httpx.AsyncClient, url: str) -> str:
    """The readable text of an item's page ("" if it can't be read)."""
    from .builtin_tools import extract_article

    if not url.startswith(("http://", "https://")):
        return ""
    try:
        r = await http.get(url, timeout=25)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return ""
        return (await asyncio.to_thread(extract_article, r.text, str(r.url)))[1]
    except Exception:  # noqa: BLE001
        return ""


# --- the utility model: choosing and summarising ----------------------------------------------------------------

PICK = """You choose what {owner} reads today from their own RSS subscriptions.
Their interests overall: {interests}
{feed_notes}
Pick the {full} items most worth reading as the whole article, best first, then the {summaries} next best for a
short summary. Follow what they said they care about, overall and for each feed: favour those topics and leave out
what they said to skip. Never pick two items about the same story (several feeds often cover one event): take the
better one. Use only ids from the list.
Reply with ONLY JSON: {{"full": [ids], "summarize": [ids]}}

Items (id | feed | title | opening):
{items}"""

SUMMARIZE = """Summarise each article for a morning newspaper in two or three plain sentences: what it says and why
it matters. Use only what the text says; never add facts, names or numbers that are not in it.
Reply with ONLY JSON: {{"summaries": {{"<id>": "summary", ...}}}}

{articles}"""

NO_INTERESTS = "not stated; prefer the most substantial, informative items"

# Per-feed modes (the subscription's `mode`): who decides how its items print.
MODES = {"auto": "AI decides", "full": "Always whole articles", "summary": "Summaries", "headlines": "Headlines only"}


def _client(cfg: dict[str, Any]):
    from openai import AsyncOpenAI

    from .config import role_model

    model = role_model(cfg, "utility")
    if not model:
        return None, None
    llm = cfg.get("llm") or {}
    return AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none", timeout=90), model


async def _ask(cfg: dict[str, Any], prompt: str) -> dict[str, Any]:
    from .agent import chat, parse_json

    client, model = _client(cfg)
    if not client:
        return {}
    resp = await chat(client, role="utility", model=model, messages=[{"role": "user", "content": prompt}])
    return parse_json(resp.choices[0].message.content or "{}")


async def pick(cfg: dict[str, Any], items: list[dict[str, Any]], full: int, summaries: int,
               interests: str = "", feed_notes: dict[str, str] | None = None) -> tuple[list[int], list[int]] | None:
    """(ids to print in full, ids to summarise), chosen by the utility model; None when there's no model.
    `feed_notes` maps a feed's title to what the reader cares about from it."""
    if not _client(cfg)[0]:
        return None
    notes = "".join(f"From {name}: {note.strip()}\n" for name, note in (feed_notes or {}).items() if note.strip())
    rows = "\n".join(f"{i['id']} | {i['feed_title'][:40]} | {i['title'][:120]} | {i['summary'][:200]}"
                     for i in items)
    owner = (cfg.get("paper") or {}).get("owner") or "the reader"
    data = await _ask(cfg, PICK.format(owner=owner, interests=interests.strip() or NO_INTERESTS,
                                       feed_notes=notes, full=full, summaries=summaries, items=rows))
    valid = {i["id"] for i in items}

    def ids(key: str, n: int, taken: set[int]) -> list[int]:
        out = []
        for x in data.get(key) or []:
            try:
                x = int(x)
            except (TypeError, ValueError):
                continue
            if x in valid and x not in taken and x not in out:
                out.append(x)
        return out[:n]

    f = ids("full", full, set())
    return f, ids("summarize", summaries, set(f))


def allocate(items: list[dict[str, Any]], modes: dict[str, str], ai_full: list[int], ai_sum: list[int],
             n_full: int, n_sum: int, n_head: int) -> tuple[list[int], list[int], list[int]]:
    """Fill the reader's slots: (whole articles, summaries, headlines) as item ids.

    Each feed's mode is respected (`headlines` never print in full or summarised, `summary` never in full); feeds set
    to `full` take the whole-article slots first. The model's picks come next, then the newest items fill whatever
    is left, so asking for two articles gives two whenever there are enough items."""
    mode = {i["id"]: modes.get(i["feed_url"], "auto") for i in items}
    newest = [i["id"] for i in items]  # items arrive newest first
    taken: set[int] = set()

    def fill(order: list[int], ok: set[str], n: int) -> list[int]:
        out: list[int] = []
        for x in order:
            if len(out) >= n:
                break
            if x in mode and x not in taken and mode[x] in ok:
                out.append(x)
                taken.add(x)
        return out

    full = fill([x for x in newest if mode[x] == "full"] + ai_full + newest, {"auto", "full"}, n_full)
    summ = fill(ai_sum + [x for x in newest if mode[x] == "summary"] + newest, {"auto", "summary", "full"}, n_sum)
    head = fill(newest, set(MODES), n_head)
    return full, summ, head


async def summarize(cfg: dict[str, Any], texts: dict[int, str], max_words: int = 900) -> dict[int, str]:
    """{id: two-or-three-sentence summary} of each text (cut to max_words first). {} without a model."""
    if not texts or not _client(cfg)[0]:
        return {}
    blocks = "\n\n".join(f"[{i}]\n" + " ".join(t.split()[:max_words]) for i, t in texts.items())
    data = await _ask(cfg, SUMMARIZE.format(articles=blocks))
    out = {}
    for k, v in (data.get("summaries") or {}).items():
        try:
            k = int(k)
        except (TypeError, ValueError):
            continue
        if k in texts and isinstance(v, str) and v.strip():
            out[k] = v.strip()
    return out
