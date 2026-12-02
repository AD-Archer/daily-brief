"""The EPUB cover: the day's front page in greyscale, as the e-reader library shows it.

Set in the bundled Literata (SIL OFL, src/kindle_update/fonts/), so it looks the same on a Mac, in a container
and anywhere else. Laid out to survive a thumbnail: the nameplate reads at 120px wide, the photo carries the
day, and the date, headline and the edition's pages read at full size.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 1200, 1600  # 3:4, the shape of a Kindle Paperwhite / Kobo Clara screen
M = 76  # outer margin
INK, GREY = 0, 70
FONTS = Path(__file__).parent / "fonts"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"{name}.ttf"), size)


def _width(d: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont) -> float:
    return d.textlength(text, font=f)


def _fit(d: ImageDraw.ImageDraw, text: str, name: str, size: int, max_w: float, min_size: int = 20):
    """The largest font (≤ size) at which one line of `text` fits in max_w."""
    while size > min_size and _width(d, text, font(name, size)) > max_w:
        size -= 2
    return font(name, size)


def _wrap(d: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and _width(d, f"{lines[-1]} {word}", f) <= max_w:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def _block(d: ImageDraw.ImageDraw, text: str, name: str, size: int, max_w: float, max_lines: int, min_size: int):
    """Wrap text at the largest size (≤ size) that fits in max_lines; the last resort is an ellipsis."""
    while True:
        f = font(name, size)
        lines = _wrap(d, text, f, max_w)
        if len(lines) <= max_lines or size <= min_size:
            break
        size -= 4
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and _width(d, lines[-1] + "…", f) > max_w:
            lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
        lines[-1] += "…"
    return f, lines


def _centered(d: ImageDraw.ImageDraw, y: float, text: str, f: ImageFont.FreeTypeFont, fill: int = INK) -> None:
    d.text((W / 2, y), text, font=f, fill=fill, anchor="mt")


def make_cover(title: str, date_long: str, headline: str, photo: Path | None,
               pages: list[str] | None = None, dek: str = "") -> bytes:
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    inner = W - 2 * M

    # Nameplate between a heavy rule and the dateline rules, the way a paper's front page opens.
    d.rectangle([M, M, W - M, M + 10], fill=INK)
    # The nameplate is what reads in a thumbnail: a long name takes two lines rather than shrinking away.
    name_f = _fit(d, title, "LiterataDisplay-Bold", 168, inner * 0.95)
    name_lines = [title]
    if name_f.size < 120 and " " in title:
        name_f, name_lines = _block(d, title, "LiterataDisplay-Bold", 132, inner * 0.95, 2, 72)
    asc, desc = name_f.getmetrics()
    y = M + 10 + 34
    for i, ln in enumerate(name_lines):
        _centered(d, y, ln, name_f)
        y += round(name_f.size * 1.05) if i < len(name_lines) - 1 else asc + desc * 0.35 + 18
    d.rectangle([M, y, W - M, y + 2], fill=INK)
    date_f = _fit(d, date_long, "LiterataDisplay-Italic", 50, inner)
    _centered(d, y + 18, date_long, date_f)
    y += 18 + sum(date_f.getmetrics()) + 16
    d.rectangle([M, y, W - M, y + 2], fill=INK)
    d.rectangle([M, y + 8, W - M, y + 10], fill=INK)
    y += 10 + 44

    # The pages of this edition sit at the foot, above a closing heavy rule.
    foot_y = H - M - 10
    if pages:
        # Page names separated by thin vertical rules (drawn, not a glyph), shrunk to fit one line.
        size = 42
        while True:
            pf = font("Literata-Regular", size)
            gap = size * 1.3
            total = sum(_width(d, p, pf) for p in pages) + gap * (len(pages) - 1)
            if total <= inner or size <= 24:
                break
            size -= 2
        ph = sum(pf.getmetrics())
        top = foot_y - 32 - ph
        d.rectangle([M, top - 28, W - M, top - 26], fill=INK)
        x = (W - total) / 2
        for i, p in enumerate(pages):
            d.text((x, top), p, font=pf, fill=INK)
            x += _width(d, p, pf)
            if i < len(pages) - 1:
                d.rectangle([x + gap / 2 - 1, top + ph * 0.2, x + gap / 2 + 1, top + ph * 0.8], fill=GREY)
                x += gap
        foot_top = top - 26
    else:
        foot_top = foot_y
    d.rectangle([M, foot_y, W - M, foot_y + 10], fill=INK)

    has_photo = bool(photo and photo.exists())
    hf, lines = _block(d, headline, "LiterataDisplay-Bold", 92 if has_photo else 104, inner,
                       4 if has_photo else 6, 64)
    lh = round(hf.size * 1.12)
    for ln in lines:
        d.text((M, y), ln, font=hf, fill=INK)
        y += lh
    y += 44

    if has_photo:
        box_h = int(foot_top - 40 - y)
        if box_h >= 220:
            with Image.open(photo) as src:
                ph_im = ImageOps.fit(ImageOps.exif_transpose(src).convert("L"), (inner, box_h),
                                     Image.LANCZOS, centering=(0.5, 0.4))
            im.paste(ImageOps.autocontrast(ph_im, cutoff=1), (M, int(y)))
    elif dek:
        df, dlines = _block(d, dek, "LiterataDisplay-Italic", 52, inner, 6, 36)
        for ln in dlines:
            d.text((M, y), ln, font=df, fill=GREY)
            y += round(df.size * 1.3)

    out = BytesIO()
    im.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue()
