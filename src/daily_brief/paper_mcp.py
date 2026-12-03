"""An MCP server for reading and editing the newspaper.

Served at /mcp/ by `daily-brief serve` (guarded by ADMIN_TOKEN when set) and over stdio by `daily-brief mcp`.
The in-app "Ask" agent uses these same tools in-process.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import itinerary
from .config import load_config
from .editor import load_pages
from .generators import available_generators
from .history import ContentHistory
from .models import Edition
from .settings import SettingsStore

INSTRUCTIONS = """Tools for a personal daily e-ink newspaper ("the paper").
The paper has pages (e.g. My Day, Work, The News, Sports); each page holds sections. A section is either a
GENERATOR (plain Python, zero AI tokens, configured by `options`) or an AI AGENT (a brief in `prompt`, optional
`instructions`, and the MCP `tools` it may use as "server.tool" names). Prefer generators when one fits.
Ready-made sections (list_recipes / add_recipe) are the quickest way to add common ones.
Every change is saved immediately and versioned; list_history / restore_version can undo anything.
After editing a section, run_sections([slug]) rebuilds just that part of today's paper."""


@dataclass
class PaperHooks:
    """What the hosting process provides (the web app or the stdio runner)."""

    config_path: Path
    on_change: Callable[[], None]
    start_build: Callable[[list[str] | None], Awaitable[str]]
    build_status: Callable[[], dict[str, Any]]
    tool_catalog: Callable[[], Awaitable[dict[str, Any]]]
    scan_travel: Callable[[], Awaitable[dict[str, Any]]]
    # Start a job in the host's job system (recorded, one at a time per lane); None runs it inline (stdio).
    start_job: Callable[[str, dict[str, Any]], Awaitable[str]] | None = None


def _edition_markdown(ed: Edition, max_body: int = 600) -> str:
    out = [f"# {ed.title}: {ed.date}" + (f", Edition {ed.version}" if ed.version > 1 else ""), f"## {ed.headline}", ed.dek or ""]
    if ed.lead:
        out += ["", "### " + ed.lead.title] + [f"- {i}" for i in ed.lead.items]
    for page, secs in ed.pages():
        out.append(f"\n## Page: {page or 'The Paper'}")
        for name, cards in secs:
            out.append(f"\n### {name}")
            for c in cards:
                body = c.body if len(c.body) <= max_body else c.body[:max_body] + "…"
                out.append(f"- **{c.title}** (priority {c.priority}){': ' + body if body else ''}")
                out += [f"  - {i}" for i in c.items]
    if ed.notes:
        out += ["\n## Press notes"] + [f"- {n}" for n in ed.notes]
    return "\n".join(out)


def build_paper_mcp(h: PaperHooks) -> MCPServer:
    root = h.config_path.parent
    store = SettingsStore(root, h.config_path)
    db = store.db
    history = ContentHistory(db)
    mcp = MCPServer("daily-brief", instructions=INSTRUCTIONS)

    def section(slug: str) -> dict[str, Any]:
        """Find a section by slug, title or the part after the number ("sports" → "45-sports")."""
        all_ = store.list_sections()
        key = slug.strip().lower()
        s = (next((x for x in all_ if x["slug"] == slug), None)
             or next((x for x in all_ if str(x["meta"].get("title", "")).lower() == key), None)
             or next((x for x in all_ if x["slug"].split("-", 1)[-1] == key), None))
        if not s:
            raise ToolError(f"No section '{slug}'. Sections: " + ", ".join(f"{x['slug']} ({x['meta'].get('title')})" for x in all_))
        return s

    # --- reading ----------------------------------------------------------------------------------

    @mcp.tool()
    def read_paper(date: str | None = None) -> str:
        """Read an edition of the paper as Markdown (latest if no date; YYYY-MM-DD is that day's latest version, YYYY-MM-DD-v2 a specific one)."""
        dates = db.edition_dates()
        if not dates:
            return "No edition has been built yet. Use run_sections()."
        data = db.get_edition(date)
        if data is None:
            return f"No edition for {date}. Available: {', '.join(dates[-10:])}"
        return _edition_markdown(Edition.from_dict(data))

    @mcp.tool()
    def list_sections() -> list[dict[str, Any]]:
        """Every section: slug, title, page, how it is written (generator name or 'agent'), enabled, the days it runs
        and its `when` condition (if any)."""
        return [{"slug": s["slug"], "title": s["meta"].get("title"), "page": s["meta"].get("page"),
                 "written_by": s["meta"].get("generator") or "agent", "enabled": s["meta"].get("enabled", True),
                 "days": s["meta"].get("days") or s["meta"].get("weekdays"), "when": s["meta"].get("when")}
                for s in store.list_sections()]

    @mcp.tool()
    def get_section(slug: str) -> dict[str, Any]:
        """Everything about one section: settings (meta), the brief (prompt) and generator options."""
        s = section(slug)
        return {"slug": s["slug"], "meta": s["meta"], "prompt": s["prompt"], "options": s["options"]}

    @mcp.tool()
    def list_pages() -> list[dict[str, Any]]:
        """The paper's pages in reading order (id, title, optional model)."""
        return load_pages(db)

    @mcp.tool()
    def list_generators() -> list[dict[str, Any]]:
        """Zero-token generators a section can use, with what they do and their options (defaults)."""
        return [{"name": n, "description": getattr(m, "DESCRIPTION", ""),
                 "options": getattr(m, "DEFAULT_OPTIONS", {}),
                 "fields": [{"key": f["key"], "label": f["label"], "type": f["type"]}
                            for f in getattr(m, "OPTIONS_SCHEMA", [])]}
                for n, m in sorted(available_generators(root).items())]

    @mcp.tool()
    async def list_data_tools(server: str | None = None) -> dict[str, list[str]]:
        """MCP tools that AI sections can be given, per server ("server.tool: description")."""
        cat = await h.tool_catalog()
        return {name: [f"{name}.{t['name']}: {(t.get('description') or '').splitlines()[0][:120] if t.get('description') else ''}"
                       for t in info.get("tools", [])]
                for name, info in cat.items() if info.get("ok") and (not server or name == server)}

    # --- editing ----------------------------------------------------------------------------------

    @mcp.tool()
    def update_section(
        slug: str,
        title: str | None = None,
        page: str | None = None,
        prompt: str | None = None,
        instructions: str | None = None,
        options: dict[str, Any] | None = None,
        tools: list[str] | None = None,
        model: str | None = None,
        enabled: bool | None = None,
        weekdays: list[str] | None = None,
        max_cards: int | None = None,
        order: int | None = None,
        days: str | list[str] | None = None,
        when: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Change a section. Only the arguments you pass change. `options` REPLACES the generator options (send the
        full object, e.g. from get_section). `tools` are "server.tool" names (agent sections). Use "" to clear
        instructions or model; weekdays [] means every day. `days`: "weekdays", "weekends", ["mon", …] or "" for
        every day. `when`: run only if a condition holds, e.g. {"trip_within_days": 7},
        {"meeting_today": {"exclude": ["office hours"]}}, {"weekday": ["sat"]}, {"day_of_month": [1]},
        {"any": [...]}, {"all": [...]}; {} removes it."""
        s = section(slug)
        slug = s["slug"]
        meta = dict(s["meta"])
        for k, v in {"title": title, "page": page, "instructions": instructions, "model": model,
                     "enabled": enabled, "max_cards": max_cards, "order": order}.items():
            if v is not None:
                meta[k] = v
        if weekdays is not None:
            meta["weekdays"] = [w.lower()[:3] for w in weekdays] or None
        if days is not None:
            from .conditions import parse_days

            try:
                parse_days(days)
            except ValueError as e:
                raise ToolError(str(e)) from e
            meta["days"] = days or None
            meta.pop("weekdays", None)
        if when is not None:
            from .conditions import validate

            try:
                validate(when)
            except (TypeError, ValueError) as e:
                raise ToolError(str(e)) from e
            meta["when"] = when or None
        if tools is not None:
            meta["tools"] = tools or None
            meta["servers"] = sorted({t.split(".", 1)[0] for t in tools if "." in t}) or meta.get("servers")
        if page is not None and page not in {p["id"] for p in load_pages(db)}:
            raise ToolError(f"No page '{page}'. Pages: " + ", ".join(p["id"] for p in load_pages(db)))
        store.save_section(slug, {k: v for k, v in meta.items() if v not in (None, "")},
                           s["prompt"] if prompt is None else prompt, None, None,
                           s["options"] if options is None else options)
        h.on_change()
        return get_section(slug)

    @mcp.tool()
    def create_section(
        title: str,
        page: str,
        generator: str | None = None,
        options: dict[str, Any] | None = None,
        prompt: str = "",
        instructions: str | None = None,
        tools: list[str] | None = None,
        max_cards: int = 4,
    ) -> dict[str, Any]:
        """Add a section to a page. Either pass `generator` (+ options) or write an agent brief in `prompt` and give
        it `tools` ("server.tool" names from list_data_tools)."""
        import re

        existing = store.list_sections()
        order = max([int(s["meta"].get("order", 50)) for s in existing] + [0]) + 10
        slug = f"{order}-" + (re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "section")
        meta: dict[str, Any] = {"title": title, "page": page, "order": order}
        if generator:
            if generator not in available_generators(root):
                raise ToolError(f"No generator '{generator}'. Available: {', '.join(available_generators(root))}")
            meta["generator"] = generator
        else:
            meta["max_cards"] = max_cards
            if tools:
                meta["tools"] = tools
                meta["servers"] = sorted({t.split(".", 1)[0] for t in tools if "." in t})
            if instructions:
                meta["instructions"] = instructions
        store.save_section(slug, meta, prompt, None, None, options or {})
        h.on_change()
        return get_section(slug)

    @mcp.tool()
    def list_recipes() -> list[dict[str, Any]]:
        """Ready-made sections that can be added in one step (trip briefing, meeting prep, week in numbers, monthly
        money check, tonight's watch, local events, Sunday week in review, puzzle, comics, your feeds): name, slug, page, whether
        it is a generator or an AI agent, when it runs, and whether the paper already has it."""
        from .recipes import list_recipes as _list

        return _list(store.list_sections())

    @mcp.tool()
    def add_recipe(names: list[str]) -> dict[str, Any]:
        """Add ready-made sections by recipe name (see list_recipes), creating their pages if missing. Existing
        sections are never overwritten: a recipe whose slug is taken, or that was added before, is skipped."""
        from .recipes import add_recipes

        if not names:
            raise ToolError("Name at least one recipe (see list_recipes).")
        try:
            result = add_recipes(store, names)
        except ValueError as e:
            raise ToolError(str(e)) from e
        if result["added"]:
            h.on_change()
        return result

    # --- the feed reader ------------------------------------------------------------------------------

    def _feeds_section(create: bool) -> dict[str, Any]:
        from . import feeds
        from .recipes import add_recipes

        s = feeds.feeds_section(db)
        if s is None and create:
            add_recipes(store, ["your-feeds"])
            s = feeds.feeds_section(db)
        if s is None:
            raise ToolError("There's no feed reader section yet. Subscribe to a feed to add one.")
        return section(s["slug"])

    def _save_feeds(s: dict[str, Any], subs: list[dict[str, Any]]) -> None:
        store.save_section(s["slug"], s["meta"], s["prompt"], None, None, {**s["options"], "feeds": subs})
        h.on_change()

    @mcp.tool()
    def list_feeds() -> dict[str, Any]:
        """The reader's RSS subscriptions (the 'Your feeds' section) and that section's slug."""
        from . import feeds

        s = feeds.feeds_section(db)
        return {"section": s["slug"] if s else None, "feeds": feeds.subscriptions(db)}

    @mcp.tool()
    def subscribe_feed(url: str, name: str = "") -> dict[str, Any]:
        """Subscribe to an RSS/Atom feed (adds the 'Your feeds' section on the 'Your Reading' page if missing).
        `url` must be the feed itself, not the website; find it with fetch_page/web_search if needed."""
        from . import feeds

        if not url.startswith(("http://", "https://")):
            raise ToolError("The feed URL must start with http:// or https://")
        s = _feeds_section(create=True)
        subs, added = feeds.merge_subscriptions(list(s["options"].get("feeds") or []),
                                                [{"name": name.strip(), "url": url.strip()}])
        if added:
            _save_feeds(s, subs)
        return {"added": bool(added), "section": s["slug"], "feeds": len(subs)}

    @mcp.tool()
    def unsubscribe_feed(url_or_name: str) -> dict[str, Any]:
        """Stop following a feed, by its URL or name."""
        s = _feeds_section(create=False)
        key = url_or_name.strip().lower()
        subs = list(s["options"].get("feeds") or [])
        keep = [f for f in subs if key not in (str(f.get("url", "")).lower(), str(f.get("name", "")).lower())]
        if len(keep) == len(subs):
            raise ToolError(f"No subscription matches '{url_or_name}'. See list_feeds.")
        _save_feeds(s, keep)
        return {"removed": len(subs) - len(keep), "feeds": len(keep)}

    @mcp.tool()
    async def import_opml(opml: str) -> dict[str, Any]:
        """Subscribe to every feed in an OPML export from any RSS reader. `opml` is the file's text or a URL to it.
        Feeds already followed are skipped."""
        from . import feeds

        text = opml.strip()
        if text.startswith(("http://", "https://")):
            import httpx

            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
                r = await http.get(text)
                r.raise_for_status()
                text = r.text
        try:
            new = feeds.parse_opml(text)
        except ValueError as e:
            raise ToolError(str(e)) from e
        if not new:
            raise ToolError("No feeds found in that OPML.")
        s = _feeds_section(create=True)
        subs, added = feeds.merge_subscriptions(list(s["options"].get("feeds") or []), new)
        if added:
            _save_feeds(s, subs)
        return {"added": added, "already_followed": len(new) - added, "feeds": len(subs), "section": s["slug"]}

    # --- the research bot -----------------------------------------------------------------------------

    @mcp.tool()
    def list_research_tasks() -> list[dict[str, Any]]:
        """The research bot's standing tasks: id, title, program, goal, location, leads per run, enabled, how many
        leads each has found (and how many are still new), and its last run."""
        return db.list_research_tasks()

    @mcp.tool()
    def create_research_task(title: str, goal: str, program: str = "", location: str = "", leads_per_run: int = 5,
                             servers: list[str] | None = None) -> dict[str, Any]:
        """Give the research bot a standing task it works on every night, e.g. title "Cheap catering for Phantom",
        goal "Caterers or restaurants in Burlington VT that donate or discount food for a 40-person teen hackathon",
        program "Phantom", location "Burlington, Vermont". `servers`: extra MCP servers it may use (web search and
        page reading are always on)."""
        if not title.strip() or not goal.strip():
            raise ToolError("A research task needs a title and a goal.")
        tid = db.save_research_task({"title": title.strip(), "goal": goal.strip(), "program": program.strip(),
                                     "location": location.strip(), "leads_per_run": max(1, min(25, leads_per_run)),
                                     "servers": servers or []})
        return db.get_research_task(tid) or {}

    @mcp.tool()
    def update_research_task(task_id: int, title: str | None = None, goal: str | None = None,
                             program: str | None = None, location: str | None = None,
                             leads_per_run: int | None = None, enabled: bool | None = None) -> dict[str, Any]:
        """Change a research task; only the arguments you pass change. enabled=false pauses it."""
        if not db.get_research_task(task_id):
            raise ToolError(f"No research task {task_id}. See list_research_tasks.")
        fields = {k: v for k, v in {"title": title, "goal": goal, "program": program, "location": location,
                                    "leads_per_run": leads_per_run, "enabled": enabled}.items() if v is not None}
        db.save_research_task(fields, task_id)
        return db.get_research_task(task_id) or {}

    @mcp.tool()
    async def run_research(task_ids: list[int] | None = None) -> str:
        """Start the research bot now on these task ids (or every enabled task). It runs in the background and
        takes a few minutes per task; check list_leads afterwards."""
        params = {"task": ",".join(map(str, task_ids))} if task_ids else {}
        if h.start_job:
            return await h.start_job("research", params)
        from .config import load_config
        from .research import run_research as run

        results = await run(load_config(str(h.config_path)), db, log=lambda _m: None, task_ids=task_ids or None)
        return "; ".join(f"{r['title']}: " + (r.get("error") or f"{r['saved']} new leads") for r in results) \
            or "No research tasks to run."

    @mcp.tool()
    def delete_research_task(task_id: int) -> str:
        """Delete a research task and its leads."""
        if not db.delete_research_task(task_id):
            raise ToolError(f"No research task {task_id}.")
        return f"Deleted research task {task_id}."

    @mcp.tool()
    def list_leads(task_id: int | None = None, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Leads the research bot found, newest first, optionally for one task and/or one status (new, saved,
        contacted, replied, won, declined, dismissed)."""
        return db.list_research_leads(task_id, status or None, max(1, min(limit, 500)))

    @mcp.tool()
    def update_lead(lead_id: int, status: str | None = None, notes: str | None = None) -> dict[str, Any]:
        """Track a lead: status new | saved (worth a try) | contacted | replied | won | declined | dismissed, and
        notes (e.g. what they said)."""
        from .research import STATUSES

        if status and status not in STATUSES:
            raise ToolError(f"Status must be one of {', '.join(STATUSES)}.")
        fields = {k: v for k, v in {"status": status, "notes": notes}.items() if v is not None}
        if not fields or not db.update_research_lead(lead_id, **fields):
            raise ToolError(f"No lead {lead_id}, or nothing to change.")
        return db.get_research_lead(lead_id) or {}

    @mcp.tool()
    def delete_section(slug: str) -> str:
        """Delete a section (it stays recoverable with restore_version)."""
        slug = section(slug)["slug"]
        store.delete_section(slug)
        h.on_change()
        return f"Deleted {slug}."

    @mcp.tool()
    def set_pages(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace the list of pages: [{id, title, model?, days?, lead_on?}] in reading order. `days` ("weekdays",
        "weekends" or ["mon", …]) limits when a page is printed; `lead_on` moves it to the front on those days.
        Sections on removed pages move to the first page."""
        out = store.save_pages(pages)
        h.on_change()
        return out

    # --- building -----------------------------------------------------------------------------------

    @mcp.tool()
    async def run_sections(slugs: list[str] | None = None) -> str:
        """Rebuild today's paper: only these section slugs (merged into today's edition), or everything."""
        return await h.start_build(slugs or None)

    @mcp.tool()
    def build_status() -> dict[str, Any]:
        """Whether a build is running, its recent log lines and any error."""
        st = h.build_status()
        return {**st, "log": (st.get("log") or [])[-15:]}

    # --- travel -------------------------------------------------------------------------------------

    @mcp.tool()
    def get_itinerary() -> dict[str, Any]:
        """Where the reader will be: stays (place, from, to, status, source) from the calendar scan + their edits."""
        return itinerary.load(root)

    @mcp.tool()
    def update_stay(stay_id: str | None = None, place: str | None = None, start: str | None = None,
                    end: str | None = None, status: str | None = None, delete: bool = False) -> dict[str, Any]:
        """Add a stay (no stay_id) or change one. Dates YYYY-MM-DD. status: confirmed | dismissed | detected."""
        from .travel import set_stay

        r = set_stay(load_config(h.config_path), stay_id,
                     {"place": place, "from": start, "to": end, "status": status, "delete": delete})
        h.on_change()
        return r

    @mcp.tool()
    async def scan_travel() -> dict[str, Any]:
        """Re-read the calendar for trips now (normally weekly). Keeps stays the reader confirmed, edited or dismissed."""
        r = await h.scan_travel()
        h.on_change()
        return {"detected": r["detected"], "stays": r["stays"]}

    # --- history ------------------------------------------------------------------------------------

    @mcp.tool()
    async def list_history(path: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """Recent versions of the paper's content (optionally one item, e.g. "sections/45-sports.md")."""
        return [{k: c[k] for k in ("commit", "date", "subject", "files")}
                for c in (await asyncio.to_thread(history.log, path, limit))]

    @mcp.tool()
    async def restore_version(commit: str, path: str) -> str:
        """Put one item (e.g. "sections/45-sports.md" or "config.yaml") back as it was at a commit."""
        await asyncio.to_thread(history.restore, commit, path)
        h.on_change()
        return f"Restored {path} to {commit[:7]}."

    return mcp


def http_security() -> TransportSecuritySettings:
    # Served on a homelab/Tailscale address; the host header varies. Auth is ADMIN_TOKEN at the app level.
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def result_text(result: Any) -> str:
    parts = []
    for block in getattr(result, "content", []) or []:
        parts.append(getattr(block, "text", "") or "")
    if not any(parts) and getattr(result, "structured_content", None) is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False, default=str))
    text = "\n".join(parts) or "(done)"
    return ("ERROR: " + text) if getattr(result, "is_error", False) else text


def options_yaml(options: dict[str, Any]) -> str:
    return yaml.safe_dump(options, sort_keys=False, allow_unicode=True)
