"""A newspaper-style cover image for the EPUB (shown in the Kindle library)."""

from __future__ import annotations

import textwrap
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 1200, 1600
SERIF = [
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSerif-Bold.ttf",
]
SERIF_REG = [
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/dejavu/DejaVuSerif.ttf",
]


def _font(paths: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in paths:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def _center(draw: ImageDraw.ImageDraw, y: int, text: str, font) -> int:
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((W - (box[2] - box[0])) / 2, y), text, font=font, fill=0)
    return y + (box[3] - box[1])


def make_cover(title: str, date_long: str, headline: str, photo: Path | None) -> bytes:
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    m = 70
    d.rectangle([m, m, W - m, m + 8], fill=0)
    y = _center(d, m + 50, title, _font(SERIF, 104)) + 50
    d.line([m, y, W - m, y], fill=0, width=3)
    y = _center(d, y + 18, date_long.upper(), _font(SERIF_REG, 34)) + 26
    d.line([m, y, W - m, y], fill=0, width=3)
    d.line([m, y + 8, W - m, y + 8], fill=0, width=3)
    y += 60
    hfont = _font(SERIF, 66)
    for line in textwrap.wrap(headline, 28)[:4]:
        y = _center(d, y, line, hfont) + 18
    y += 30
    if photo and photo.exists():
        ph = ImageOps.fit(Image.open(photo).convert("L"), (W - 2 * m, max(200, H - m - y)))
        im.paste(ph, (m, y))
    else:
        d.rectangle([m, H - m - 8, W - m, H - m], fill=0)
    out = BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()
