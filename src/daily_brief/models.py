"""Data types shared by the editor and the renderers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Card:
    """One block on the page. Renderers only ever see Cards."""

    section: str
    title: str
    body: str = ""  # Markdown
    items: list[str] = field(default_factory=list)  # Markdown bullets
    kind: str = "card"  # "lead" | "card" | "brief" | "stat"
    priority: int = 2  # 1 = must see, 3 = filler
    image: str = ""  # path relative to output/editions/, e.g. "img/ab12.jpg"
    image_caption: str = ""
    link: str = ""
    origin: str = ""  # slug of the section file that produced it
    # Compared with the previous edition's cards from the same section (see markers.py):
    # "new" | "updated" | "same", or "" when not compared (first edition, the front-page lead, older editions).
    status: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any], section: str | None = None) -> "Card":
        items = d.get("items") or []
        if not isinstance(items, list):
            items = [str(items)]
        try:
            priority = int(d.get("priority", 2))
        except (TypeError, ValueError):
            priority = 2
        return cls(
            section=section or str(d.get("section", "Misc")),
            title=str(d.get("title", "")).strip(),
            body=str(d.get("body", "") or "").strip(),
            items=[str(i) for i in items],
            kind=str(d.get("kind", "card")),
            priority=max(1, min(3, priority)),
            image=str(d.get("image") or ""),
            image_caption=str(d.get("image_caption") or ""),
            link=str(d.get("link") or ""),
            origin=str(d.get("origin") or ""),
            status=str(d.get("status") or ""),
        )


@dataclass
class Edition:
    date: str  # YYYY-MM-DD
    title: str
    headline: str
    dek: str = ""
    cards: list[Card] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # connection errors etc.
    generated_at: str = ""
    # Newspaper pages, in order: [{"id": "news", "title": "The News", "sections": ["World", "Tech"]}]
    layout: list[dict[str, Any]] = field(default_factory=list)
    # A second full build on the same day is version 2, and so on. Version 1 keeps the plain date as its id.
    version: int = 1

    @property
    def id(self) -> str:
        """The edition's key and file stem: "2026-12-02" for the first build of a day, "2026-12-02-v2" after."""
        return edition_id(self.date, self.version)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Edition":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        fields = Card.__dataclass_fields__
        d["cards"] = [Card(**{k: v for k, v in c.items() if k in fields}) for c in d.get("cards", [])]
        return cls(**d)

    @property
    def hero(self) -> Card | None:
        """The photo for the front page: the most important card that has one. Charts ("img/chart-…") and
        uncropped images such as comic strips ("img/full-…") are never used as the photo."""
        with_img = [c for c in self.cards if c.image and c.kind != "lead"
                    and not c.image.startswith(("img/chart-", "img/full-"))]
        return min(with_img, key=lambda c: c.priority) if with_img else None

    @property
    def lead(self) -> Card | None:
        return next((c for c in self.cards if c.kind == "lead"), None)

    def sections(self) -> list[tuple[str, list[Card]]]:
        """Non-lead cards grouped by section in first-seen order, sorted by priority."""
        out: dict[str, list[Card]] = {}
        for c in self.cards:
            if c.kind != "lead":
                out.setdefault(c.section, []).append(c)
        for cards in out.values():
            cards.sort(key=lambda c: c.priority)
        return list(out.items())

    def pages(self) -> list[tuple[str, list[tuple[str, list[Card]]]]]:
        """[(page title, [(section title, cards)])] following the layout; older editions get one page."""
        by_section = dict(self.sections())
        if not self.layout:
            return [("", list(by_section.items()))] if by_section else []
        out, placed = [], set()
        for pg in self.layout:
            secs = [(t, by_section[t]) for t in pg.get("sections", []) if t in by_section and t not in placed]
            placed.update(t for t, _ in secs)
            if secs:
                out.append((pg.get("title", ""), secs))
        rest = [(t, c) for t, c in by_section.items() if t not in placed]
        if rest:
            out.append(("More", rest))
        return out


def edition_id(date: str, version: int = 1) -> str:
    return date if int(version or 1) <= 1 else f"{date}-v{int(version)}"
