"""Things sent to the paper from elsewhere: read-later clippings and e-reader highlights.

Clippings: POST /api/clippings {url, note?} (or GET /api/clippings/add?url=…&token=… from an iOS Shortcut). The
article (title, readable text, lead image) is fetched once, at intake, and kept pending until the `clippings`
generator prints it.

Highlights: KOReader's Exporter plugin speaks the Readwise API. It POSTs to /api/v2/highlights with
`Authorization: Token <token>`; we store each highlight once (book + text + location).

Token aliases: e-readers and Shortcuts can't send `Authorization: Bearer`. `TokenAliases` turns
`Authorization: Token <t>` (Readwise style) and, for the clipping link only, `?token=<t>` into a Bearer header, so
the normal API auth checks them exactly like any other bearer token.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .builtin_tools import extract_article
from .images import ImageStore, new_http
from .store import Store

QUERY_TOKEN_PATHS = ("/api/clippings/add",)
TOKEN_HEADER_PATHS = ("/api/v2/",)


def _site(url: str) -> str:
    return re.sub(r"^www\.", "", urlparse(url).netloc)


async def fetch_clipping(url: str, project_root: Path) -> dict[str, str]:
    """{url, title, site, text, image, error} for an article URL. Never raises: failures land in `error`."""
    out = {"url": url, "title": "", "site": _site(url), "text": "", "image": "", "error": ""}
    root = Path(project_root)
    async with new_http() as http:
        try:
            r = await http.get(url)
            if r.status_code != 200:
                out["error"] = f"HTTP {r.status_code}"
                return out
            out["url"] = str(r.url)
            out["site"] = _site(out["url"])
            if "html" in r.headers.get("content-type", "html"):
                out["title"], out["text"] = await asyncio.to_thread(extract_article, r.text, out["url"])
            if not out["text"]:
                out["error"] = "no readable text found"
        except Exception as e:  # noqa: BLE001
            out["error"] = f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"[:200]
            return out
        images = ImageStore(root / "data" / "cache" / "img", root / "output" / "editions" / "img", http)
        out["image"] = await images.og_image(out["url"]) or ""
    return out


async def add_clipping(store: Store, project_root: Path, url: str, note: str = "") -> dict[str, Any]:
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("url must start with http:// or https://")
    art = await fetch_clipping(url, project_root)
    cid = store.add_clipping(art["url"], note=(note or "").strip(), title=art["title"], site=art["site"],
                             text=art["text"], image=art["image"], error=art["error"])
    return {"id": cid, "url": art["url"], "title": art["title"], "site": art["site"], "image": art["image"],
            "words": len(art["text"].split()), "error": art["error"], "status": "pending"}


def clipping_summary(c: dict[str, Any]) -> dict[str, Any]:
    return {k: c[k] for k in ("id", "url", "title", "site", "note", "image", "error", "status", "added_at",
                              "delivered_on")} | {"words": len((c.get("text") or "").split())}


# --- Readwise-compatible highlights ------------------------------------------------------------------------


def readwise_highlights(payload: Any) -> list[dict[str, str]]:
    """Map a Readwise `POST /api/v2/highlights` body to our highlight rows."""
    items = payload.get("highlights") if isinstance(payload, dict) else payload
    out = []
    for h in items or []:
        if not isinstance(h, dict) or not str(h.get("text") or "").strip():
            continue
        out.append({
            "book_title": str(h.get("title") or "").strip(),
            "author": str(h.get("author") or "").strip(),
            "text": str(h["text"]).strip(),
            "note": str(h.get("note") or "").strip(),
            "location": str(h.get("location") if h.get("location") is not None else "").strip(),
            "highlighted_at": str(h.get("highlighted_at") or "").strip(),
            "source": str(h.get("source_type") or "readwise-api").strip(),
        })
    return out


def save_highlights(store: Store, payload: Any) -> list[dict[str, Any]]:
    """Store highlights; returns Readwise's response shape: one entry per book with its highlight ids."""
    books: dict[tuple[str, str], list[int]] = {}
    for h in readwise_highlights(payload):
        hid, _ = store.add_highlight(h)
        books.setdefault((h["book_title"], h["author"]), []).append(hid)
    return [{"id": i + 1, "title": t, "author": a, "category": "books", "modified_highlights": ids}
            for i, ((t, a), ids) in enumerate(books.items())]


# --- auth aliases --------------------------------------------------------------------------------------------


class TokenAliases:
    """ASGI middleware, placed before the API auth: rewrites `Authorization: Token <t>` (under /api/v2/) and a
    `token` query parameter (on the clipping link) into `Authorization: Bearer <t>`."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            headers = list(scope.get("headers") or [])
            auth = next((v.decode("latin-1") for k, v in headers if k == b"authorization"), "")
            token = ""
            if path.startswith(TOKEN_HEADER_PATHS) and auth.lower().startswith("token "):
                token = auth[6:].strip()
            elif path.startswith(QUERY_TOKEN_PATHS) and not auth:
                token = (parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token") or [""])[0]
            if token:
                headers = [(k, v) for k, v in headers if k != b"authorization"]
                headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))
                scope = {**scope, "headers": headers}
        await self.app(scope, receive, send)
