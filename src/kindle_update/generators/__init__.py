"""Generators: sections produced by plain Python instead of an LLM (zero tokens).

A generator module defines:

    NAME = "weather"
    DESCRIPTION = "One line shown in the settings UI."
    DEFAULT_OPTIONS = {...}            # becomes the section's `options:` when created from the UI
    async def build(ctx: PageContext) -> list[Card]

Built-in generators live here; drop your own in <project>/generators/<name>.py and use `generator: <name>`
in a section file.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import pkgutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import httpx

from ..images import ImageStore
from ..mcp_hub import MCPHub


class GeneratorState:
    """A small JSON file per section in data/state/, for day-over-day comparisons."""

    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


@dataclass
class GeneratorContext:
    section: str  # section title, put on every card
    options: dict[str, Any]
    now: datetime  # tz-aware, in the paper's timezone
    hub: MCPHub
    http: httpx.AsyncClient
    images: ImageStore
    state: GeneratorState
    cache_dir: Path
    project_root: Path | None = None
    log: Callable[[str], None] = print
    notes: list[str] = field(default_factory=list)

    async def tool(self, tool: str, args: dict[str, Any] | None = None, server: str | None = None) -> Any:
        """Call an MCP tool directly and get parsed JSON back."""
        return await self.hub.call_json(server or self.options.get("server", "homeserver"), tool, args)


def _builtin_modules() -> dict[str, ModuleType]:
    mods = {}
    for info in pkgutil.iter_modules(__path__):  # type: ignore[name-defined]
        if not info.name.startswith("_"):
            mods[info.name] = importlib.import_module(f"{__name__}.{info.name}")
    return mods


def available_generators(project_root: Path | None = None) -> dict[str, ModuleType]:
    pages = _builtin_modules()
    user_dir = (project_root / "generators") if project_root else None
    if user_dir and user_dir.is_dir():
        for path in sorted(user_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            spec = importlib.util.spec_from_file_location(f"kindle_update_user_generators.{path.stem}", path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                pages[getattr(mod, "NAME", path.stem)] = mod
    return {getattr(m, "NAME", k): m for k, m in pages.items() if hasattr(m, "build")}
