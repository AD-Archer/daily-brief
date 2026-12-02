"""Changed-since-yesterday markers: compare each card with the previous edition's cards from the same section.

Sets Card.status:
    "new"      nothing like it in the previous edition's section
    "updated"  the same story (similar title, or similar text) with different details
    "same"     essentially unchanged
    ""         not compared (no previous edition, or the front-page lead)
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .models import Card

SAME = 0.93  # text similarity at or above which a card counts as unchanged
TITLE_MATCH = 0.75  # title similarity for "the same story"
TEXT_MATCH = 0.6  # or text similarity, for retitled stories


def _norm(s: str) -> str:
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s or "")  # markdown links -> their text
    return " ".join(re.sub(r"[*_`#>]", " ", s).lower().split())


def card_text(c: Card) -> str:
    # Capped: full articles would make the comparison slow, and their start is what tells them apart.
    return _norm(" ".join([c.title, *c.items, c.body]))[:1500]


def similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def compare(card: Card, previous: list[Card]) -> str:
    """The status of `card` given the previous edition's cards from its section."""
    if not previous:
        return "new"
    title, text = _norm(card.title), card_text(card)
    best, best_score, best_text = None, 0.0, 0.0
    for p in previous:
        t_sim = similarity(title, _norm(p.title))
        x_sim = similarity(text, card_text(p))
        score = max(t_sim, x_sim)
        if score > best_score:
            best, best_score, best_text = p, score, x_sim
    if best is None:
        return "new"
    if best_text >= SAME:
        return "same"
    if similarity(title, _norm(best.title)) >= TITLE_MATCH or best_text >= TEXT_MATCH:
        return "updated"
    return "new"


def mark_changes(cards: list[Card], previous: list[Card] | None) -> None:
    """Set .status on each card (in place) against the previous edition's cards. Lead cards are left alone."""
    if previous is None:
        return
    # By section heading (not origin): one generator can fill several headings (news desks).
    by_section: dict[str, list[Card]] = {}
    for p in previous:
        if p.kind != "lead":
            by_section.setdefault(p.section, []).append(p)
    for c in cards:
        if c.kind != "lead":
            c.status = compare(c, by_section.get(c.section, []))
