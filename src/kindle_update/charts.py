"""Small trend charts for e-ink: greyscale, 600px wide, big labels, no meaning carried by colour alone.

Each function returns JPEG bytes (greyscale, high quality so lines stay crisp); store them with
`ImageStore.save(data)` and put the path on a card's `image`:

    card.image = ctx.images.save(charts.line_chart([...], [...]))

- line_chart: one series over time (a queue size, a team's games over .500); the last point is labelled.
- bar_chart: one bar per period (reviews per day); `highlight` bars are solid black, the rest grey.
- hbar_chart: labelled horizontal bars with an optional target tick each (spend vs budget); bars over their
  target are solid black with the overage drawn hatched, so it reads without colour.
"""

from __future__ import annotations

import math
from io import BytesIO
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

WIDTH = 600
INK = 0
DARK = 70
MID = 150
LIGHT = 205
PAPER = 255
_fonts: dict[int, ImageFont.ImageFont] = {}


def font(size: int) -> ImageFont.ImageFont:
    if size not in _fonts:
        try:
            _fonts[size] = ImageFont.load_default(size=size)
        except TypeError:  # Pillow without FreeType: fixed-size bitmap font
            _fonts[size] = ImageFont.load_default()
    return _fonts[size]


def _text_w(d: ImageDraw.ImageDraw, text: str, f: ImageFont.ImageFont) -> int:
    l, _, r, _ = d.textbbox((0, 0), text, font=f)
    return r - l


def nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    """Round axis values covering lo..hi (about `count` of them), e.g. 0, 200, 400, 600."""
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / max(1, count - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v < hi + step * 0.999:
        ticks.append(round(v, 10))
        v += step
    return ticks


def fmt_num(v: float, unit: str = "") -> str:
    """1200 -> 1.2k, 35 -> 35, 2.5 -> 2.5; `unit` "$" is put in front, anything else after."""
    a = abs(v)
    if a >= 10_000:
        s = f"{v / 1000:.0f}k"
    elif a >= 1000:
        s = f"{v / 1000:.1f}k".replace(".0k", "k")
    elif a == int(a):
        s = f"{int(v)}"
    else:
        s = f"{v:.1f}"
    if unit == "$":
        return ("-$" + s[1:]) if s.startswith("-") else "$" + s
    return s + unit


def _jpeg(im: Image.Image) -> bytes:
    out = BytesIO()
    im.save(out, "JPEG", quality=95, optimize=True)
    return out.getvalue()


def _frame(height: int, title: str) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    im = Image.new("L", (WIDTH, height), PAPER)
    d = ImageDraw.Draw(im)
    top = 8
    if title:
        d.text((10, top), title, fill=INK, font=font(21))
        top += 32
    return im, d, top


def line_chart(values: Sequence[float | None], labels: Sequence[str], *, title: str = "", unit: str = "",
               height: int = 260, zero_line: bool = False, note: str = "") -> bytes:
    """One series; `labels` are x labels (same length; "" = no label). None values are gaps."""
    im, d, top = _frame(height, title)
    pts = [(i, float(v)) for i, v in enumerate(values) if v is not None]
    if not pts:
        d.text((10, top + 20), "No data yet", fill=DARK, font=font(18))
        return _jpeg(im)
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    if zero_line:
        lo, hi = min(lo, 0), max(hi, 0)
    pad = (hi - lo) * 0.08 or 1
    ticks = nice_ticks(lo - pad if lo != 0 else 0, hi + pad)
    ymin, ymax = ticks[0], ticks[-1]
    f_axis = font(17)
    left = 14 + max(_text_w(d, fmt_num(t, unit), f_axis) for t in ticks)
    right, bottom = WIDTH - 60, height - 34 - (22 if note else 0)
    n = max(1, len(values) - 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return left + (right - left) * i / n, bottom - (bottom - top - 8) * (v - ymin) / (ymax - ymin)

    for t in ticks:
        _, y = xy(0, t)
        d.line([(left, y), (right, y)], fill=INK if (zero_line and t == 0) else LIGHT, width=2 if t == 0 and zero_line else 1)
        s = fmt_num(t, unit)
        d.text((left - 6 - _text_w(d, s, f_axis), y - 10), s, fill=DARK, font=f_axis)
    for i, lab in enumerate(labels):
        if lab:
            x, _ = xy(i, ymin)
            w = _text_w(d, lab, f_axis)
            d.line([(x, bottom), (x, bottom + 5)], fill=DARK)
            d.text((min(max(x - w / 2, left - 10), WIDTH - w - 4), bottom + 8), lab, fill=DARK, font=f_axis)
    # Line segments, broken at gaps.
    run: list[tuple[float, float]] = []
    for i, v in enumerate(values):
        if v is None:
            if len(run) > 1:
                d.line(run, fill=INK, width=4, joint="curve")
            run = []
            continue
        run.append(xy(i, float(v)))
    if len(run) > 1:
        d.line(run, fill=INK, width=4, joint="curve")
    for i, v in pts if len(pts) <= 20 else []:
        x, y = xy(i, v)
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=INK)
    i, v = pts[-1]
    x, y = xy(i, v)
    d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=PAPER, outline=INK, width=3)
    d.text((x + 10, y - 12), fmt_num(v, unit), fill=INK, font=font(20))
    if note:
        d.text((10, height - 24), note, fill=DARK, font=font(16))
    return _jpeg(im)


def bar_chart(values: Sequence[float], labels: Sequence[str], *, title: str = "", unit: str = "",
              highlight: Sequence[int] = (), height: int = 240, legend: str = "", value_labels: bool = True) -> bytes:
    """Vertical bars. `highlight` indexes are solid black (e.g. this week), the others grey."""
    im, d, top = _frame(height, title)
    f_axis = font(17)
    bottom = height - 32 - (22 if legend else 0)
    hi = max([float(v) for v in values] + [0]) or 1
    left, right = 10, WIDTH - 10
    n = max(1, len(values))
    slot = (right - left) / n
    bw = max(4, slot * 0.7)
    for i, v in enumerate(values):
        x0 = left + i * slot + (slot - bw) / 2
        h = (bottom - top - 24) * float(v) / hi
        fill = INK if i in highlight else MID
        if h > 0:
            d.rectangle([x0, bottom - h, x0 + bw, bottom], fill=fill)
        if value_labels and slot >= 26:
            s = fmt_num(float(v), unit)
            d.text((x0 + bw / 2 - _text_w(d, s, f_axis) / 2, bottom - h - 21), s, fill=INK, font=f_axis)
        lab = labels[i] if i < len(labels) else ""
        if lab:
            d.text((x0 + bw / 2 - _text_w(d, lab, f_axis) / 2, bottom + 6), lab, fill=DARK, font=f_axis)
    d.line([(left, bottom), (right, bottom)], fill=INK, width=2)
    if legend:
        d.text((10, height - 24), legend, fill=DARK, font=font(16))
    return _jpeg(im)


def _hatch(d: ImageDraw.ImageDraw, box: tuple[float, float, float, float]) -> None:
    x0, y0, x1, y1 = box
    d.rectangle(box, fill=PAPER, outline=INK, width=2)
    step = 7
    k = x0 - (y1 - y0)
    while k < x1:
        a = (max(x0, k), y1 - max(0, x0 - k))
        b = (min(x1, k + (y1 - y0)), y1 - min(y1 - y0, x1 - k))
        d.line([a, b], fill=INK, width=2)
        k += step


def hbar_chart(rows: Sequence[tuple[str, float, float | None]], *, title: str = "", unit: str = "$",
               legend: str = "") -> bytes:
    """[(label, value, target or None)]: a bar per row, a tick at its target, overage hatched."""
    f_lab, f_val = font(18), font(17)
    row_h = 34
    height = (40 if title else 8) + row_h * len(rows) + (34 if legend else 12)
    im, d, top = _frame(height, title)
    label_w = min(200, max([_text_w(d, r[0], f_lab) for r in rows] + [40]) + 12)
    left, right = label_w + 10, WIDTH - 150
    hi = max([max(float(v), float(t or 0)) for _, v, t in rows] + [1])

    def x(v: float) -> float:
        return left + (right - left) * v / hi

    for i, (lab, v, t) in enumerate(rows):
        y = top + i * row_h
        d.text((10, y + 6), lab, fill=INK, font=f_lab)
        bar = (left, y + 6, x(float(v)), y + row_h - 6)
        if t is not None and v > t > 0:
            d.rectangle((left, bar[1], x(t), bar[3]), fill=INK)
            _hatch(d, (x(t), bar[1], x(float(v)), bar[3]))
        elif v > 0:
            d.rectangle(bar, fill=DARK if t is None else MID, outline=INK, width=1)
        if t is not None and t > 0:
            tx = x(float(t))
            d.line([(tx, y + 1), (tx, y + row_h - 1)], fill=INK, width=4)
        def full(n: float) -> str:  # exact whole numbers here: "$1,283", not "$1.3k"
            return f"${n:,.0f}" if unit == "$" else f"{n:,.0f}{unit}"

        s = full(float(v)) + (f" of {full(float(t))}" if t else "")
        d.text((x(max(float(v), float(t or 0))) + 8, y + 7), s, fill=INK, font=f_val)
    if legend:
        d.text((10, height - 26), legend, fill=DARK, font=font(16))
    return _jpeg(im)
