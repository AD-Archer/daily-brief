"""Version history for the paper's content (sections, pages, itinerary, settings), stored in data/paper.db.

Never includes .env. Saves are batched: the UI autosaves on every change, and after a quiet period everything that
changed since the last change set becomes one new change set, whose message a small model writes from the diff.
Items are addressed by virtual paths that mirror the old files ("sections/45-sports.md", "config.yaml"), and each
change set keeps the before/after text of every item it touched.
"""

from __future__ import annotations

import asyncio
import difflib
import secrets
from pathlib import Path
from typing import Any, Awaitable, Callable

from .store import Store, open_store


def new_id() -> str:
    return secrets.token_hex(6)


def unified_diff(path: str, before: str | None, after: str | None, context: int = 3) -> str:
    """A git-style diff of one item."""
    head = [f"diff --git a/{path} b/{path}"]
    if before is None:
        head.append("new file")
    elif after is None:
        head.append("deleted file")
    lines = difflib.unified_diff(
        (before or "").splitlines(), (after or "").splitlines(),
        fromfile="/dev/null" if before is None else f"a/{path}",
        tofile="/dev/null" if after is None else f"b/{path}", n=context, lineterm="")
    return "\n".join(head + list(lines)) + "\n"


def status(before: str | None, after: str | None) -> str:
    return "A" if before is None else "D" if after is None else "M"


class ContentHistory:
    def __init__(self, root: Path | Store):
        self.store = root if isinstance(root, Store) else open_store(root)

    def pending(self) -> list[tuple[str, str | None, str | None]]:
        """(path, before, after) for everything that changed since the last change set."""
        head, now = self.store.head(), self.store.snapshot()
        return [(p, head.get(p), now.get(p)) for p in sorted(set(head) | set(now)) if head.get(p) != now.get(p)]

    def ensure(self) -> None:
        """Start the history if there is none yet."""
        if not self.store.changesets(limit=1):
            self.commit("Start history")

    def stage(self) -> str:
        """A short summary of what changed ('' if nothing did)."""
        return "\n".join(f"{status(b, a)} {p}" for p, b, a in self.pending())

    def staged_diff(self, limit: int = 6000) -> str:
        d = "".join(unified_diff(p, b, a, context=2) for p, b, a in self.pending())
        return d if len(d) <= limit else d[:limit] + "\n…(diff truncated)"

    def staged_files(self) -> list[str]:
        return [p for p, _, _ in self.pending()]

    def commit(self, message: str) -> str | None:
        """Record everything pending as one change set; returns its short id (None if nothing changed)."""
        changes = self.pending()
        if not changes:
            return None
        subject, _, body = message.strip().partition("\n")
        cid = self.store.add_changeset(new_id(), subject.strip() or "Update content", changes, body.strip())
        return cid[:7]

    def log(self, path: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return [{"commit": c["id"], "short": c["id"][:7], "date": c["created_at"], "subject": c["subject"],
                 "body": c["body"], "files": [{"status": status(f["before"], f["after"]), "path": f["path"]}
                                              for f in c["changes"]]}
                for c in self.store.changesets(path, limit)]

    def show(self, commit: str, path: str | None = None) -> str:
        c = self.store.find_changeset(commit)
        if not c:
            return ""
        return "".join(unified_diff(f["path"], f["before"], f["after"])
                       for f in c["changes"] if not path or f["path"] == path)

    def file_at(self, commit: str, path: str) -> str | None:
        c = self.store.find_changeset(commit)
        return self.store.text_at(c["seq"], path) if c else None

    def restore(self, commit: str, path: str) -> None:
        """Put `path` back the way it was at `commit` (deleting it if it didn't exist then)."""
        c = self.store.find_changeset(commit)
        if not c:
            raise ValueError(f"No version {commit[:12]} in the history.")
        self.store.apply(path, self.store.text_at(c["seq"], path))


def fallback_message(files: list[str]) -> str:
    names = [f.removeprefix("sections/").removesuffix(".md") for f in files]
    if not names:
        return "Update content"
    return ("Update " + ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else ""))[:72]


COMMIT_PROMPT = """Write a git commit message for these changes to a personal e-ink newspaper's content
(sections/*.md are newspaper sections, sections/pages.yaml the pages, config.yaml the settings).
Subject line: imperative, specific, max 65 characters (e.g. "Add Eagles and Arsenal to Sports"). If useful, a blank
line and up to 3 short "- " bullets. Reply with only the message.

{diff}"""


class AutoCommitter:
    """Debounced change sets: call touch() after each save; records one once things are quiet for `delay` seconds."""

    def __init__(self, history: ContentHistory, write_message: Callable[[str], Awaitable[str]] | None,
                 delay: float = 20.0):
        self.history = history
        self.write_message = write_message
        self.delay = delay
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def touch(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self._later())

    async def _later(self) -> None:
        try:
            await asyncio.sleep(self.delay)
            await self.flush()
        except asyncio.CancelledError:
            pass

    async def flush(self, message: str | None = None) -> str | None:
        async with self._lock:
            stat = await asyncio.to_thread(self.history.stage)
            if not stat:
                return None
            files = await asyncio.to_thread(self.history.staged_files)
            msg = message
            if not msg and self.write_message:
                try:
                    diff = await asyncio.to_thread(self.history.staged_diff)
                    msg = (await asyncio.wait_for(self.write_message(COMMIT_PROMPT.format(diff=diff)), 30)).strip()
                    msg = msg.strip("`\"' \n").removeprefix("git commit -m").strip("`\"' \n")
                except Exception:  # noqa: BLE001 - a message is never worth losing a change set
                    msg = None
            return await asyncio.to_thread(self.history.commit, msg or fallback_message(files))
