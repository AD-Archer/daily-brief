"""Find and prepare photos for e-ink: greyscale, ≤600px wide, cached on disk.

Sources (no API keys, no LLM tokens):
- any direct image URL (RSS media:thumbnail, enclosures…)
- Wikipedia's page summary image for a title ("Dublin", "Burlington, Vermont")
- an article page's og:image
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import shutil
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import httpx
from PIL import Image, ImageOps

USER_AGENT = "kindle-update/0.1 (self-hosted e-reader newspaper)"
_IMG_EXT = re.compile(r"\.(png|jpe?g|gif|webp)$", re.I)
_OG_RE = re.compile(
    r"""<meta[^>]+(?:property|name)=["'](?:og:image|twitter:image)["'][^>]*content=["']([^"']+)["']"""
    r"""|<meta[^>]+content=["']([^"']+)["'][^>]*(?:property|name)=["'](?:og:image|twitter:image)["']""",
    re.I,
)


def new_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def _process(data: bytes, max_width: int, crop: bool = True) -> bytes:
    im = Image.open(BytesIO(data))
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
        im = bg
    im = im.convert("L")
    # A tall portrait would fill a whole e-reader screen: keep at most 5:4 (height:width), cropping
    # a little more from the bottom than the top so faces stay in frame. Comics are never cropped.
    tallest = round(im.width * 1.25)
    if crop and im.height > tallest:
        top = round((im.height - tallest) * 0.3)
        im = im.crop((0, top, im.width, top + tallest))
    if im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)), Image.LANCZOS)
    im = ImageOps.autocontrast(im, cutoff=1)
    out = BytesIO()
    im.save(out, "JPEG", quality=72, optimize=True)
    return out.getvalue()


def ereader_jpeg(data: bytes, max_bytes: int = 180_000, max_width: int = 1000) -> bytes:
    """A photo as e-reader-safe JPEG: anything else (PNG, WebP, GIF…) is converted to greyscale JPEG, and an
    oversized file is shrunk. Kobo, Boox and Kindle conversion all handle baseline JPEG best; photos from
    ImageStore already are, and pass through untouched."""
    if data[:3] == b"\xff\xd8\xff" and len(data) <= max_bytes:
        return data
    try:
        with Image.open(BytesIO(data)) as im:
            width = min(im.width, max_width)
    except Exception:  # noqa: BLE001 - not an image: leave it to the caller
        return data
    out = _process(data, width)
    while len(out) > max_bytes and width > 320:
        width = round(width * 0.8)
        out = _process(data, width)
    return out


class ImageStore:
    """Images land in output/editions/img/ and are referenced from cards as "img/<hash>.jpg"."""

    def __init__(self, cache_dir: Path, out_dir: Path, http: httpx.AsyncClient, max_width: int = 600):
        self.cache_dir = cache_dir
        self.out_dir = out_dir
        self.http = http
        self.max_width = max_width
        cache_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

    async def from_url(self, url: str, crop: bool = True) -> str | None:
        """Download, greyscale and resize an image. `crop=False` keeps tall images whole (comic strips)."""
        if not url or not url.startswith(("http://", "https://")):
            return None
        name = ("" if crop else "full-") + hashlib.sha1((url if crop else f"full:{url}").encode()).hexdigest()[:16] + ".jpg"
        cached = self.cache_dir / name
        try:
            if not cached.exists():
                r = await self.http.get(url)
                r.raise_for_status()
                ctype = r.headers.get("content-type", "")
                # Some servers send no type for images (SMBC's .webp): trust the file name then.
                if not ctype.startswith("image/") and (ctype or not _IMG_EXT.search(url.split("?")[0])):
                    return None
                cached.write_bytes(await asyncio.to_thread(_process, r.content, self.max_width, crop))
            shutil.copy(cached, self.out_dir / name)
            return f"img/{name}"
        except Exception:  # noqa: BLE001 - a missing photo never breaks the paper
            return None

    def save(self, data: bytes, prefix: str = "chart", ext: str = "jpg") -> str:
        """Store an image made locally (e.g. a chart) next to the edition; returns "img/<prefix>-<hash>.<ext>".

        Charts are named "chart-…" so renderers can tell them from photos."""
        name = f"{prefix}-{hashlib.sha1(data).hexdigest()[:16]}.{ext}"
        (self.out_dir / name).write_bytes(data)
        return f"img/{name}"

    def width(self, rel: str) -> int:
        try:
            with Image.open(self.out_dir.parent / rel) as im:
                return im.width
        except Exception:  # noqa: BLE001
            return 0

    async def wikipedia(self, title: str) -> tuple[str | None, str]:
        """Lead image of a Wikipedia article. Returns (path, caption)."""
        tried = []
        for t in (title, title.split(",")[0].strip()):
            if not t or t in tried:
                continue
            tried.append(t)
            try:
                r = await self.http.get(
                    f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(t.replace(' ', '_'), safe='')}"
                )
                if r.status_code != 200:
                    continue
                j = r.json()
                if j.get("type") == "disambiguation":
                    continue
                src = (j.get("thumbnail") or {}).get("source") or (j.get("originalimage") or {}).get("source")
                if not src:
                    continue
                # Wikimedia only serves standard thumbnail widths (330, 960, 1280…): ask for 960, else the default.
                path = await self.from_url(re.sub(r"/(\d+)px-", "/960px-", src)) or await self.from_url(src)
                if path:
                    return path, f"{j.get('title', t)}. Photo: Wikipedia"
            except Exception:  # noqa: BLE001
                continue
        return None, ""

    async def og_image(self, page_url: str) -> str | None:
        try:
            async with self.http.stream("GET", page_url) as r:
                if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                    return None
                head = b""
                async for chunk in r.aiter_bytes():
                    head += chunk
                    if len(head) > 300_000 or b"</head>" in head:
                        break
            m = _OG_RE.search(head.decode("utf-8", "ignore"))
            url = (m.group(1) or m.group(2)) if m else None
            if url and url.startswith("//"):
                url = "https:" + url
            return await self.from_url(url) if url else None
        except Exception:  # noqa: BLE001
            return None
