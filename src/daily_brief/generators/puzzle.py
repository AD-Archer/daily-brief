"""A daily word puzzle made locally from a bundled word list, with the last puzzle's answers. No AI, no network.

The kind rotates by date (`kinds`): a word ladder (change one letter at a time), five anagrams, or a cryptogram of a
short public-domain quotation. Everything is deterministic from the date, so the answers printed in the next edition
are simply the same puzzle made again.

Word list: common English words (generators/words.txt), quotations: generators/quotes.txt.
"""

from __future__ import annotations

import hashlib
import random
import string
from collections import deque
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..models import Card
from . import GeneratorContext

NAME = "puzzle"
DESCRIPTION = "A daily word puzzle (word ladder, anagrams or cryptogram) with yesterday's answers. Made locally, no AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "kinds": ["ladder", "anagrams", "cryptogram"],
    "answers": True,
}
OPTIONS_SCHEMA = [
    {"key": "kinds", "label": "Puzzles to rotate through", "type": "tags",
     "help": "ladder, anagrams, cryptogram"},
    {"key": "answers", "label": "Print the previous puzzle's answers", "type": "bool"},
]
HERE = Path(__file__).parent
KIND_NAMES = {"ladder": "Word ladder", "anagrams": "Anagrams", "cryptogram": "Cryptogram"}


@lru_cache(maxsize=1)
def words() -> tuple[str, ...]:
    """Common words, most common first."""
    return tuple(w.strip() for w in (HERE / "words.txt").read_text().splitlines() if w.strip().isalpha())


@lru_cache(maxsize=1)
def quotes() -> tuple[tuple[str, str], ...]:
    out = []
    for line in (HERE / "quotes.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#") and "|" in line:
            q, a = line.split("|", 1)
            out.append((q.strip(), a.strip()))
    return tuple(out)


def rng_for(d: date, salt: str) -> random.Random:
    """A random generator that gives the same numbers for the same date everywhere (not Python's salted hash)."""
    seed = int.from_bytes(hashlib.sha256(f"{d.isoformat()}:{salt}".encode()).digest()[:8], "big")
    return random.Random(seed)


def kind_for(d: date, kinds: list[str]) -> str:
    kinds = [k for k in kinds if k in KIND_NAMES] or list(KIND_NAMES)
    return kinds[d.toordinal() % len(kinds)]


# --- word ladder -----------------------------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _ladder_graph(n: int, common: int) -> dict[str, list[str]]:
    pool = [w for w in words() if len(w) == n][:common]
    buckets: dict[str, list[str]] = {}
    for w in pool:
        for i in range(n):
            buckets.setdefault(w[:i] + "_" + w[i + 1:], []).append(w)
    return {w: sorted({x for i in range(n) for x in buckets[w[:i] + "_" + w[i + 1:]] if x != w}) for w in pool}


def _bfs(graph: dict[str, list[str]], start: str) -> dict[str, str | None]:
    prev: dict[str, str | None] = {start: None}
    q = deque([start])
    while q:
        w = q.popleft()
        for x in graph[w]:
            if x not in prev:
                prev[x] = w
                q.append(x)
    return prev


def _path(prev: dict[str, str | None], end: str) -> list[str]:
    out = [end]
    while prev[out[-1]] is not None:
        out.append(prev[out[-1]])  # type: ignore[arg-type]
    return out[::-1]


def ladder(d: date, length: int = 4, steps: tuple[int, int] = (4, 5)) -> dict[str, Any]:
    """{start, end, path}: the shortest ladder between two common words, `steps` changes apart."""
    r = rng_for(d, "ladder")
    graph = _ladder_graph(length, 600)
    starts = sorted(w for w, nb in graph.items() if len(nb) >= 2)
    for _ in range(200):
        start = r.choice(starts)
        prev = _bfs(graph, start)
        dist = {w: len(_path(prev, w)) - 1 for w in prev}
        far = sorted(w for w, k in dist.items() if steps[0] <= k <= steps[1])
        if far:
            end = r.choice(far)
            return {"start": start, "end": end, "path": _path(prev, end)}
    raise RuntimeError("no ladder found")


# --- anagrams -------------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _letter_sets() -> dict[str, int]:
    from collections import Counter

    return dict(Counter("".join(sorted(w)) for w in words()))


def anagrams(d: date, count: int = 5) -> list[dict[str, str]]:
    """[{word, scrambled}]: common 6-7 letter words with exactly one arrangement in the list, scrambled."""
    r = rng_for(d, "anagrams")
    sets = _letter_sets()
    pool = sorted(w for w in words()[:3500] if len(w) in (6, 7) and sets["".join(sorted(w))] == 1
                  and not w.endswith(("s", "ed", "ing", "ly")))
    out = []
    for w in r.sample(pool, count):
        letters = list(w)
        for _ in range(20):
            r.shuffle(letters)
            s = "".join(letters)
            if s != w and not any(w[i:i + 3] in s for i in range(len(w) - 2)):  # no giveaway chunks
                break
        out.append({"word": w, "scrambled": s})
    return sorted(out, key=lambda x: len(x["word"]))


# --- cryptogram -----------------------------------------------------------------------------------------------


def cryptogram(d: date) -> dict[str, Any]:
    """{quote, author, cipher, hint}: a letter-substitution cipher where no letter stands for itself."""
    r = rng_for(d, "cryptogram")
    quote, author = r.choice(quotes())
    letters = list(string.ascii_uppercase)
    while True:
        shuffled = letters[:]
        r.shuffle(shuffled)
        if all(a != b for a, b in zip(letters, shuffled)):
            break
    key = dict(zip(letters, shuffled))
    cipher = "".join(key.get(c, c) for c in quote.upper())
    used = sorted({c for c in quote.upper() if c.isalpha()})
    common = max(used, key=lambda c: (quote.upper().count(c), c))
    return {"quote": quote, "author": author, "cipher": cipher,
            "hint": f"{key[common]} = {common}"}


# --- cards -----------------------------------------------------------------------------------------------------


def puzzle_card(section: str, d: date, kind: str) -> Card:
    if kind == "ladder":
        p = ladder(d)
        n = len(p["path"]) - 1
        # Escaped: a line of bare "_ _ _ _" is a Markdown horizontal rule, not blanks to fill in.
        rungs = [p["start"].upper()] + [r"\_ " * len(p["start"])] * (n - 1) + [p["end"].upper()]
        return Card(section=section, kind="puzzle", priority=3, title=f"Word ladder: {p['start'].upper()} to {p['end'].upper()}",
                    body=(f"Change one letter at a time to turn **{p['start'].upper()}** into **{p['end'].upper()}** "
                          f"in {n} steps. Every rung must be an ordinary English word."),
                    items=[r.strip() for r in rungs])
    if kind == "anagrams":
        ps = anagrams(d)
        return Card(section=section, kind="puzzle", priority=3, title="Anagrams: unscramble five words",
                    body="Each line is one everyday word with its letters shuffled.",
                    items=[f"{p['scrambled'].upper()} ({len(p['word'])} letters)" for p in ps])
    p = cryptogram(d)
    # The puzzle itself goes in `items`: printed as a centred block (kind "puzzle"), one line of the cipher each.
    return Card(section=section, kind="puzzle", priority=3, title="Cryptogram",
                body=f"Each letter stands for another. A quotation by {p['author']}. Hint: {p['hint']}.",
                items=[f"**{line}**" for line in _cipher_lines(p["cipher"])])


def _cipher_lines(cipher: str, width: int = 22) -> list[str]:
    """The cipher broken into short lines at word boundaries, so it centres well on a narrow screen."""
    lines: list[str] = []
    for word in cipher.split():
        if lines and len(lines[-1]) + 1 + len(word) <= width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def answer_lines(d: date, kind: str) -> list[str]:
    if kind == "ladder":
        p = ladder(d)
        return [" > ".join(w.upper() for w in p["path"]) + " (other routes may work too)"]
    if kind == "anagrams":
        return [f"{p['scrambled'].upper()}: {p['word'].upper()}" for p in anagrams(d)]
    p = cryptogram(d)
    return [f"\"{p['quote']}\" ({p['author']})"]


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    today = ctx.now.date()
    kinds = list(opts.get("kinds") or KIND_NAMES)
    st = ctx.state.load()
    if st.get("today") != today.isoformat():  # first build today: yesterday's puzzle is the previous one
        st = {"today": today.isoformat(), "previous": st.get("today"), "kinds": kinds,
              "previous_kinds": st.get("kinds") or kinds}
        ctx.state.save(st)
    cards = [puzzle_card(ctx.section, today, kind_for(today, kinds))]
    prev = st.get("previous")
    if opts.get("answers", True) and prev:
        pd = date.fromisoformat(prev)
        pk = kind_for(pd, st.get("previous_kinds") or kinds)
        when = "Yesterday" if (today - pd).days == 1 else f"{pd:%A %b} {pd.day}"
        cards.append(Card(section=ctx.section, kind="brief", priority=3,
                          title=f"{when}'s {KIND_NAMES[pk].lower()}, solved", items=answer_lines(pd, pk)))
    return cards
