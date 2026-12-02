"""Version history for the paper's content (sections/, pages, config.yaml), in data/history.git.

Separate from the code repo, never includes .env. Saves are batched: the UI autosaves on every change, and after a
quiet period the batch becomes one commit whose message a small model writes from the diff.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable

TRACKED = ["sections", "config.yaml"]
AUTHOR = ["-c", "user.name=Daily Brief", "-c", "user.email=history@kindle-update.local"]


class ContentHistory:
    def __init__(self, root: Path):
        self.root = root
        self.git_dir = root / "data" / "history.git"

    def _git(self, *args: str, check: bool = True) -> str:
        r = subprocess.run(
            ["git", *AUTHOR, f"--git-dir={self.git_dir}", f"--work-tree={self.root}", *args],
            capture_output=True, text=True, cwd=self.root,
        )
        if check and r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or f"git {args[0]} failed")
        return r.stdout

    def ensure(self) -> None:
        if (self.git_dir / "HEAD").exists():
            return
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        self._git("init", "-q")
        self.stage()
        self._git("commit", "-q", "--allow-empty", "-m", "Start history")

    def stage(self) -> str:
        """Stage every tracked change; returns a short stat ('' if nothing changed)."""
        paths = [p for p in TRACKED if (self.root / p).exists()]
        self._git("add", "-A", "-f", "--", *paths)  # -f: the code repo .gitignore excludes config.yaml
        return self._git("diff", "--cached", "--stat").strip()

    def staged_diff(self, limit: int = 6000) -> str:
        d = self._git("diff", "--cached", "--no-color", "-U2")
        return d if len(d) <= limit else d[:limit] + "\n…(diff truncated)"

    def staged_files(self) -> list[str]:
        return [f for f in self._git("diff", "--cached", "--name-only").splitlines() if f]

    def commit(self, message: str) -> str:
        self._git("commit", "-q", "-m", message)
        return self._git("rev-parse", "--short", "HEAD").strip()

    def log(self, path: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        args = ["log", f"-{limit}", "--format=%x1e%H%x1f%aI%x1f%s%x1f%b", "--name-status"]
        if path:
            args += ["--follow", "--", path]
        out = self._git(*args, check=False)
        entries = []
        for chunk in out.split("\x1e")[1:]:
            head, _, files = chunk.partition("\n")
            sha, date, subject, body = (head.split("\x1f") + ["", "", "", ""])[:4]
            changed = []
            for line in files.strip().splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    changed.append({"status": parts[0][0], "path": parts[-1]})
            entries.append({"commit": sha, "short": sha[:7], "date": date, "subject": subject,
                            "body": body.strip(), "files": changed})
        return entries

    def show(self, commit: str, path: str | None = None) -> str:
        args = ["show", "--no-color", "--format=", commit]
        if path:
            args += ["--", path]
        return self._git(*args, check=False)

    def file_at(self, commit: str, path: str) -> str | None:
        r = subprocess.run(["git", f"--git-dir={self.git_dir}", "show", f"{commit}:{path}"],
                           capture_output=True, text=True, cwd=self.root)
        return r.stdout if r.returncode == 0 else None

    def restore(self, commit: str, path: str) -> None:
        """Put `path` back the way it was at `commit` (deleting it if it didn't exist then)."""
        if not any(path == t or path.startswith(t + "/") for t in TRACKED) or ".." in path:
            raise ValueError("That file isn't part of the paper's history.")
        content = self.file_at(commit, path)
        target = self.root / path
        if content is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)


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
    """Debounced commits: call touch() after each save; commits once things are quiet for `delay` seconds."""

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
                except Exception:  # noqa: BLE001 - a commit message is never worth losing a commit
                    msg = None
            return await asyncio.to_thread(self.history.commit, msg or fallback_message(files))
