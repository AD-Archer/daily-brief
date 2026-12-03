"""HTTP server: the paper (static output/) at /, the settings UI at /settings/, JSON API at /api.

/api and /mcp need `Authorization: Bearer <ADMIN_TOKEN>` (created in .env on first start; `ADMIN_TOKEN=off` turns
the check off). Job tokens may only start jobs: `POST /api/jobs/<name>/run` and `GET /run/<name>?token=…`
(plus the read-only `GET /api/jobs/status` the phone control page polls, and the clipping/highlight intake).
The paper itself (HTML/EPUB/RSS/OPDS) and /api/health stay public so e-readers and health checks work.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import mimetypes
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Any

from openai import AsyncOpenAI
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .config import load_config
import yaml

from .agent import chat
from .config import ROLES, role_model
from .history import AutoCommitter, ContentHistory
from .paper_mcp import PaperHooks, build_paper_mcp, http_security, result_text
from . import travel as travel_mod
from .designer import Designer
from .editor import load_pages, load_sections
from .generators import available_generators
from .mcp_hub import MCPHub
from .models import edition_id
from .render import paths
from .settings import SettingsStore
from .store import StaleWrite
from .backup import export_zip
from . import alerts, auth, db_backups
from .jobs import JobBusy, JobManager
from .schedule import ScheduleError

DIST = Path(__file__).parent / "webui" / "dist"
mimetypes.add_type("application/epub+zip", ".epub")


def create_app(config_path: str | Path = "config.yaml", host: str | None = None) -> Starlette:
    """The app. `host` is the address the server listens on (for the security warning), if known."""
    config_path = Path(config_path).resolve()
    root = config_path.parent
    store = SettingsStore(root, config_path)
    db = store.db
    cfg0 = load_config(config_path)
    auth.ensure_admin_token(root / ".env")
    security = auth.security_status(host)
    if security["warning"]:
        print(f"WARNING: {security['warning']}", flush=True)
    _, out_dir = paths(cfg0)
    out_dir.mkdir(parents=True, exist_ok=True)

    def cfg() -> dict[str, Any]:
        return load_config(config_path)

    # --- version history: every content change is committed (batched), messages by the utility model ---------
    history = ContentHistory(db)

    async def write_commit_message(prompt: str) -> str:
        c = cfg()
        model = role_model(c, "utility")
        if not model:
            raise RuntimeError("no model")
        llm = c.get("llm") or {}
        client = AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none",
                             timeout=30, max_retries=0)
        resp = await chat(client, role="utility", model=model, messages=[{"role": "user", "content": prompt}])
        return resp.choices[0].message.content or ""

    committer = AutoCommitter(history, write_commit_message)
    jobs = JobManager(config_path, db, on_change=lambda: committer.touch(), flush=lambda: committer.flush())

    # --- the newspaper's own MCP server (also used in-process by the Ask agent) ----------------------
    async def hook_build(only: list[str] | None) -> str:
        try:
            jobs.start("sections" if only else "build", "mcp", {"only": only} if only else {})
        except JobBusy:
            return "A build is already running; check build_status."
        except ValueError as e:
            return str(e)
        return f"Started rebuilding {', '.join(only) if only else 'the whole paper'}. Check build_status."

    async def hook_scan(trigger: str = "mcp") -> dict[str, Any]:
        """A travel scan through the job system (recorded), waiting for the result."""
        try:
            run = jobs.start("travel_scan", trigger)
        except JobBusy as e:
            run = e.run
        await jobs.wait(run, 600)
        if run.status != "ok":
            raise RuntimeError(run.error or "The travel scan is still running.")
        return travel_mod.load_itinerary(cfg()) | {"events": run.result.get("events"),
                                                   "detected": run.result.get("detected")}

    async def hook_job(name: str, params: dict[str, Any]) -> str:
        try:
            run = jobs.start(name, "mcp", params)
        except JobBusy as e:
            return f"{name} is already running (run {e.run.id})."
        except ValueError as e:
            return str(e)
        return f"Started {name} (run {run.id}). It runs in the background; check back in a few minutes."

    main_loop: dict[str, asyncio.AbstractEventLoop] = {}

    def on_change() -> None:
        """Thread-safe: MCP runs sync tools in worker threads, but the committer lives on the event loop."""
        try:
            asyncio.get_running_loop()
            committer.touch()
        except RuntimeError:
            if "loop" in main_loop:
                main_loop["loop"].call_soon_threadsafe(committer.touch)

    paper = build_paper_mcp(PaperHooks(
        config_path=config_path, on_change=on_change, start_build=hook_build,
        build_status=lambda: jobs.build_state(), tool_catalog=lambda: load_catalog(), scan_travel=hook_scan,
        start_job=hook_job,
    ))
    paper_http = paper.streamable_http_app(streamable_http_path="/", transport_security=http_security())

    # --- scheduler: every job's plain-English schedule (jobs.py), checked each minute -----------------

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        main_loop["loop"] = asyncio.get_running_loop()
        await asyncio.to_thread(history.ensure)
        await committer.flush()  # anything edited outside the app since last time
        await asyncio.to_thread(db.interrupt_job_runs)  # runs cut off by the last shutdown
        tick = asyncio.create_task(jobs.scheduler())
        async with paper.session_manager.run():
            yield
        tick.cancel()
        await committer.flush()  # don't lose a pending batch on shutdown

    async def body(request: Request) -> dict[str, Any]:
        try:
            return await request.json()
        except Exception:
            return {}

    # --- settings ---------------------------------------------------------------------

    async def get_settings(_: Request) -> JSONResponse:
        data = store.read()
        data["admin_token_set"] = auth.admin_token() is not None
        data["security"] = auth.security_status(host)
        data["roles"] = ROLES
        return JSONResponse(data)

    async def put_settings(request: Request) -> JSONResponse:
        b = await body(request)
        try:
            store.write(b.get("config"), b.get("env"), str(b["version"]) if b.get("version") else None)
        except StaleWrite:
            return JSONResponse({"error": "The settings were changed elsewhere after this page loaded. "
                                          "Reload to get the latest, then redo your change."}, status_code=409)
        committer.touch()
        data = store.read()
        data["roles"] = ROLES
        return JSONResponse(data)

    # --- LLM --------------------------------------------------------------------------

    def llm_client() -> tuple[AsyncOpenAI, dict[str, Any]]:
        llm = cfg().get("llm") or {}
        return AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none",
                           timeout=30, max_retries=0), llm

    model_tests_path = root / "data" / "cache" / "model_tests.json"
    try:
        model_tests: dict[str, Any] = json.loads(model_tests_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        model_tests = {}

    async def llm_models(_: Request) -> JSONResponse:
        client, _llm = llm_client()
        try:
            ids = sorted([m.id async for m in client.models.list()])
            return JSONResponse({"ok": True, "models": ids, "tests": model_tests})
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}", "models": [], "tests": model_tests})

    async def llm_test(request: Request) -> JSONResponse:
        """Test any model (default: the configured one) for a reply + tool calling, and remember the result."""
        client, llm = llm_client()
        model = (await body(request)).get("model") or llm.get("model")
        if not model:
            return JSONResponse({"ok": False, "error": "No model set."})
        t0 = time.perf_counter()
        try:
            resp = await chat(
                client, model=model, fallbacks=False,
                messages=[{"role": "user", "content": "What's the weather in Paris right now? Use the tool."}],
                tools=[{"type": "function", "function": {
                    "name": "get_weather", "description": "Current weather for a city.",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
                }}],
            )
            msg = resp.choices[0].message
            calls = [f"{c.function.name}({c.function.arguments})" for c in (msg.tool_calls or [])]
            result = {"ok": True, "model": model, "latency_ms": round((time.perf_counter() - t0) * 1000),
                      "tool_calling": bool(calls), "reply": "; ".join(calls) or (msg.content or "")[:300]}
        except Exception as e:  # noqa: BLE001
            result = {"ok": False, "model": model, "error": f"{type(e).__name__}: {str(e)[:300]}"}
        result["tested_at"] = time.time()
        model_tests[model] = result
        model_tests_path.parent.mkdir(parents=True, exist_ok=True)
        model_tests_path.write_text(json.dumps(model_tests, indent=1))
        return JSONResponse(result)

    # --- MCP tool catalog (every tool, ignoring allowlists, cached) ---------------------------

    catalog: dict[str, Any] = {"at": 0.0, "servers": {}}

    async def load_catalog(server: str | None = None, refresh: bool = False) -> dict[str, Any]:
        stale = time.time() - catalog["at"] > 600
        if not (refresh or stale or (server and server not in catalog["servers"])):
            return catalog["servers"]
        servers = cfg().get("mcp_servers") or {}
        if server:
            servers = {server: {**servers.get(server, {}), "enabled": True}}
        unfiltered = {n: {k: v for k, v in s.items() if k not in ("tools", "exclude")} for n, s in servers.items() if s}
        async with MCPHub(unfiltered, verbose=False) as hub:
            result = {"builtin": {"ok": True, "tools": [{"name": t.tool, "description": t.description}
                                                         for t in hub.tools["builtin"]]}}
            for name in unfiltered:
                if name in hub.tools:
                    result[name] = {"ok": True, "tools": [{"name": t.tool, "description": t.description}
                                                          for t in hub.tools[name]]}
                elif name in hub.errors:
                    result[name] = {"ok": False, "error": hub.errors[name], "tools": []}
        if server:
            catalog["servers"].update(result)
        else:
            catalog["servers"] = result
            catalog["at"] = time.time()
        return catalog["servers"]

    async def get_tools(request: Request) -> JSONResponse:
        q = request.query_params
        return JSONResponse({"servers": await load_catalog(q.get("server"), bool(q.get("refresh")))})

    async def mcp_test(request: Request) -> JSONResponse:  # kept for older UIs
        b = await body(request)
        return JSONResponse({"servers": await load_catalog(b.get("server"), refresh=True)})

    # --- sections, pages, generators -----------------------------------------------------------

    async def get_sections(_: Request) -> JSONResponse:
        return JSONResponse({"sections": store.list_sections()})

    async def put_section(request: Request) -> JSONResponse:
        b = await body(request)
        try:
            store.save_section(request.path_params["slug"], b.get("meta") or {}, b.get("prompt") or "",
                               b.get("rename_from"), b.get("options_yaml"), b.get("options"))
            load_sections(db)  # validate it parses
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=400)
        committer.touch()
        return JSONResponse({"sections": store.list_sections()})

    async def arrange_sections(request: Request) -> JSONResponse:
        """Drag and drop in the folio: {"pages": {page_id: [slug, ...]}} puts those sections on that page in that
        order (order 10, 20, 30…). Pages left out keep theirs. One change set in History."""
        b = await body(request)
        arrangement = b.get("pages") or {}
        page_ids = {p["id"] for p in load_pages(db)}
        by_slug = {s["slug"]: s for s in store.list_sections()}
        if not isinstance(arrangement, dict) or not arrangement:
            return JSONResponse({"error": "Send {\"pages\": {page_id: [slugs]}}."}, status_code=400)
        for page, slugs in arrangement.items():
            if page not in page_ids:
                return JSONResponse({"error": f"No page '{page}'."}, status_code=400)
            if not isinstance(slugs, list) or any(s not in by_slug for s in slugs):
                return JSONResponse({"error": f"Unknown section in '{page}'."}, status_code=400)
        for page, slugs in arrangement.items():
            for i, slug in enumerate(slugs):
                s = by_slug[slug]
                order = 10 * (i + 1)
                if s["meta"].get("page") != page or s["meta"].get("order") != order:
                    store.save_section(slug, {**s["meta"], "page": page, "order": order}, s["prompt"], None, None,
                                       s["options"])
        committer.touch()
        return JSONResponse({"sections": store.list_sections()})

    async def delete_section(request: Request) -> JSONResponse:
        store.delete_section(request.path_params["slug"])
        committer.touch()
        return JSONResponse({"sections": store.list_sections()})

    async def get_generators(_: Request) -> JSONResponse:
        return JSONResponse({"generators": [
            {"name": n, "description": getattr(m, "DESCRIPTION", ""), "schema": getattr(m, "OPTIONS_SCHEMA", []),
             "default_options_yaml": yaml.safe_dump(getattr(m, "DEFAULT_OPTIONS", {}), sort_keys=False, allow_unicode=True)}
            for n, m in sorted(available_generators(root).items())
        ]})

    async def get_paper_pages(_: Request) -> JSONResponse:
        return JSONResponse({"pages": load_pages(db)})

    async def put_paper_pages(request: Request) -> JSONResponse:
        try:
            pages = store.save_pages((await body(request)).get("pages") or [])
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        committer.touch()
        return JSONResponse({"pages": pages, "sections": store.list_sections()})

    # --- history -------------------------------------------------------------------------------

    async def get_history(request: Request) -> JSONResponse:
        await committer.flush()  # include anything still waiting in the batch
        path = request.query_params.get("path")
        return JSONResponse({"commits": await asyncio.to_thread(history.log, path)})

    async def get_history_diff(request: Request) -> JSONResponse:
        commit = request.path_params["commit"]
        if not all(c in "0123456789abcdef" for c in commit):
            return JSONResponse({"error": "bad commit"}, status_code=400)
        return JSONResponse({"diff": await asyncio.to_thread(history.show, commit, request.query_params.get("path"))})

    async def post_history_restore(request: Request) -> JSONResponse:
        b = await body(request)
        commit, path = str(b.get("commit", "")), str(b.get("path", ""))
        try:
            await asyncio.to_thread(history.restore, commit, path)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=400)
        label = path.removeprefix("sections/").removesuffix(".md")
        found = await asyncio.to_thread(db.find_changeset, commit)
        subject = found["subject"] if found else ""
        await committer.flush(f"Restore {label} to “{subject[:40]}” ({commit[:7]})" if subject else f"Restore {label}")
        entry = next(iter(await asyncio.to_thread(history.log, None, 1)), None)
        return JSONResponse({"ok": True, "head": entry})

    # --- sports helpers (favorite teams picker) ---------------------------------------------------

    async def get_sports_leagues(_: Request) -> JSONResponse:
        from .generators.sports import LEAGUE_NAMES

        return JSONResponse({"leagues": [{"id": k, "name": v} for k, v in LEAGUE_NAMES.items()]})

    async def get_sports_teams(request: Request) -> JSONResponse:
        from .generators.sports import LEAGUES, list_teams
        from .images import new_http

        league = request.query_params.get("league", "")
        if league not in LEAGUES:
            return JSONResponse({"error": "unknown league"}, status_code=400)
        async with new_http() as http:
            teams = await list_teams(http, root / "data" / "cache", league)
        return JSONResponse({"teams": [{"name": t["displayName"], "abbreviation": t.get("abbreviation"),
                                        "logo": t.get("logo")} for t in teams]})

    # --- travel -----------------------------------------------------------------------------------

    # --- research bot --------------------------------------------------------------------------

    def _task_fields(b: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in ("title", "program", "goal", "location"):
            if k in b:
                out[k] = str(b[k] or "").strip()
        for k, lo, hi in (("leads_per_run", 1, 25), ("max_steps", 5, 120)):
            if b.get(k) not in (None, ""):
                out[k] = max(lo, min(hi, int(b[k])))
        if "servers" in b:
            out["servers"] = [str(s) for s in b["servers"] or []]
        if "enabled" in b:
            out["enabled"] = bool(b["enabled"])
        return out

    async def research_state(_: Request | None = None) -> JSONResponse:
        from .research import STATUSES

        sched = (cfg().get("schedule") or {}).get("research")
        return JSONResponse({"tasks": db.list_research_tasks(), "leads": db.list_research_leads(limit=1000),
                             "statuses": STATUSES, "schedule": sched if sched is not None else "every day at 1:00"})

    async def post_research_task(request: Request) -> JSONResponse:
        b = await body(request)
        fields = _task_fields(b)
        if not fields.get("title"):
            return JSONResponse({"error": "Give the task a title."}, status_code=400)
        db.save_research_task(fields)
        return await research_state()

    async def put_research_task(request: Request) -> JSONResponse:
        tid = int(request.path_params["task_id"])
        if not db.get_research_task(tid):
            return JSONResponse({"error": "No such task."}, status_code=404)
        db.save_research_task(_task_fields(await body(request)), tid)
        return await research_state()

    async def delete_research_task(request: Request) -> JSONResponse:
        db.delete_research_task(int(request.path_params["task_id"]))
        return await research_state()

    async def put_research_lead(request: Request) -> JSONResponse:
        from .research import STATUSES

        b = await body(request)
        if "status" in b and b["status"] not in STATUSES:
            return JSONResponse({"error": f"Status must be one of {', '.join(STATUSES)}."}, status_code=400)
        fields = {k: str(b[k]) for k in ("status", "notes", "next_step", "contact_name", "email", "phone") if k in b}
        if not db.update_research_lead(int(request.path_params["lead_id"]), **fields):
            return JSONResponse({"error": "No such lead."}, status_code=404)
        return JSONResponse({"lead": db.get_research_lead(int(request.path_params["lead_id"]))})

    async def get_research_csv(request: Request) -> Response:
        from .research import leads_csv

        task = request.query_params.get("task")
        tasks = {t["id"]: t["title"] for t in db.list_research_tasks()}
        leads = db.list_research_leads(int(task) if task and task.isdigit() else None, limit=10000)
        return Response(leads_csv(leads, tasks), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="leads-{datetime.now():%Y-%m-%d}.csv"'})

    async def get_travel(_: Request) -> JSONResponse:
        data = travel_mod.load_itinerary(cfg())
        sch = (cfg().get("schedule") or {}).get("travel_scan", "")
        return JSONResponse({**data, "schedule": sch})

    async def post_travel_scan(_: Request) -> JSONResponse:
        try:
            r = await hook_scan("ui")
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"{e}"}, status_code=400)
        return JSONResponse(r)

    async def put_travel_stay(request: Request) -> JSONResponse:
        b = await body(request)
        try:
            r = travel_mod.set_stay(cfg(), b.pop("id", None), b)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        committer.touch()
        return JSONResponse({"stay": r, **travel_mod.load_itinerary(cfg())})

    # --- Ask: chat with an agent that edits the paper through the paper MCP tools ------------------------

    CHAT_SYSTEM = """You are the editing assistant for "{title}", {owner}'s personal daily e-ink newspaper. Today is {today}.
You read and change the paper with your tools: pages, sections, generator options, the travel itinerary, builds and
version history.
- When asked for a change, make it with the tools, then say in one or two plain sentences what changed. Don't ask
  for confirmation for edits: everything is versioned and can be undone from History.
- Look before you edit (get_section) and keep what you weren't asked to change.
- Prefer zero-token generators when one fits; give AI sections only the few tools they need (list_data_tools).
- Only rebuild (run_sections) when asked, or offer it after a change.
- Plain text. No emojis, no headings, no filler."""

    async def post_chat(request: Request) -> JSONResponse:
        b = await body(request)
        c = cfg()
        model = role_model(c, "designer")
        if not model:
            return JSONResponse({"error": "Choose a model first (Models)."}, status_code=400)
        llm = c.get("llm") or {}
        client = AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none",
                             timeout=120, max_retries=1)
        paper_cfg = c.get("paper") or {}
        tools = [{"type": "function", "function": {"name": t.name, "description": (t.description or "")[:1000],
                                                   "parameters": t.input_schema or {"type": "object", "properties": {}}}}
                 for t in await paper.list_tools()]
        messages: list[dict[str, Any]] = [{"role": "system", "content": CHAT_SYSTEM.format(
            title=paper_cfg.get("title", "The Daily Brief"), owner=paper_cfg.get("owner", "the reader"),
            today=datetime.now().strftime("%A %d %B %Y"))}]
        messages += [{"role": m["role"], "content": str(m.get("content", ""))} for m in (b.get("messages") or [])
                     if m.get("role") in ("user", "assistant") and m.get("content")]
        steps, writes = [], False
        answered = {"model": model}  # a backup model may answer instead (fallback.py)

        def failover(ev: dict[str, Any]) -> None:
            answered["model"] = ev["answered"]
            print(f"[ask] model {ev['requested']} failed; {ev['answered']} answered", flush=True)

        try:
            for _ in range(12):
                msg = (await chat(client, role="designer", on_failover=failover, model=model, messages=messages,
                                  tools=tools)).choices[0].message
                if not msg.tool_calls:
                    return JSONResponse({"reply": msg.content or "", "steps": steps, "changed": writes,
                                         "model": answered["model"]})
                messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls]})
                for tc in msg.tool_calls:
                    try:
                        args = json.loads(tc.function.arguments or "{}") or {}
                        out = result_text(await paper.call_tool(tc.function.name, args))
                    except Exception as e:  # noqa: BLE001
                        out = f"ERROR: {e}"
                    writes |= tc.function.name.startswith(("update_", "create_", "delete_", "set_", "restore_", "scan_"))
                    steps.append({"tool": tc.function.name, "args": args if isinstance(args, dict) else {},
                                  "ok": not out.startswith("ERROR"), "result": out[:400]})
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": out[:12000]})
            return JSONResponse({"reply": "I stopped after 12 steps. Tell me how to continue.", "steps": steps,
                                 "changed": writes, "model": answered["model"]})
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"{type(e).__name__}: {e}", "steps": steps, "changed": writes}, status_code=400)

    # --- section designer ------------------------------------------------------------------------

    async def designer(kind: str, request: Request) -> JSONResponse:
        b = await body(request)
        try:
            d = Designer(cfg(), await load_catalog(), available_generators(root), load_pages(db),
                         store.list_sections())
            if kind == "suggest":
                return JSONResponse({"ideas": await d.suggest()})
            if kind == "many":
                if b.get("requests"):
                    return JSONResponse({"drafts": await d.draft_each([str(r) for r in b["requests"]])})
                if not (b.get("request") or "").strip():
                    return JSONResponse({"error": "Describe the sections you want."}, status_code=400)
                return JSONResponse({"drafts": await d.draft_many(b["request"], b.get("count", 4))})
            if not (b.get("request") or "").strip():
                return JSONResponse({"error": "Describe the section you want."}, status_code=400)
            return JSONResponse(await d.draft(b["request"], b.get("current")))
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)

    async def designer_draft(request: Request) -> JSONResponse:
        return await designer("draft", request)

    async def designer_suggest(request: Request) -> JSONResponse:
        return await designer("suggest", request)

    async def designer_many(request: Request) -> JSONResponse:
        return await designer("many", request)

    # --- editions / builds --------------------------------------------------------------

    async def get_editions(_: Request) -> JSONResponse:
        eds = []
        for d in await asyncio.to_thread(db.list_editions):
            v = int(d.get("version") or 1)
            eds.append({"id": edition_id(d["date"], v), "date": d["date"], "version": v,
                        "headline": d.get("headline"), "dek": d.get("dek"),
                        "generated_at": d.get("generated_at"), "cards": len(d.get("cards", [])),
                        "notes": d.get("notes", [])})
        return JSONResponse({"editions": eds})

    async def get_build(_: Request) -> JSONResponse:
        return JSONResponse(jobs.build_state())

    async def post_build(request: Request) -> JSONResponse:
        """Kept for the editor; runs the build / sections job (trigger "ui")."""
        b = await body(request)
        only = b.get("only") or None
        try:
            jobs.start("sections" if only else "build", "ui",
                       {"only": only, "fresh": bool(b.get("fresh"))} if only
                       else {"send": bool(b.get("send")), "fresh": bool(b.get("fresh"))})
        except JobBusy:
            return JSONResponse({"error": "A build is already running."}, status_code=409)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse(jobs.build_state())

    async def post_send(request: Request) -> JSONResponse:
        b = await body(request)
        try:
            run = jobs.start("send", "ui", {"date": b.get("date")} if b.get("date") else {})
        except JobBusy as e:
            run = e.run
        await jobs.wait(run, 300)
        if run.status == "ok":
            return JSONResponse({"ok": True, "date": run.result["date"]})
        return JSONResponse({"ok": False, "error": run.error or "Still sending."})

    # --- backup ----------------------------------------------------------------------

    async def get_export(_: Request) -> Response:
        """Everything as plain files in a zip (same layout `daily-brief import-files` reads)."""
        name = f"paper-export-{datetime.now():%Y-%m-%d-%H%M%S}"
        with tempfile.TemporaryDirectory() as tmp:
            await committer.flush()
            path = await asyncio.to_thread(export_zip, db, Path(tmp) / name)
            data = path.read_bytes()
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})

    # === operations: health, jobs, trigger tokens, schedules, backups, alerts ======================
    # (kept together so other API work merges cleanly around it)

    try:
        from importlib.metadata import version as _pkg_version

        app_version = _pkg_version("daily-brief")
    except Exception:  # noqa: BLE001
        app_version = "dev"

    async def get_health(_: Request) -> JSONResponse:
        """Public and cheap: for Docker/uptime checks."""
        try:
            schema = await asyncio.to_thread(db.schema_version)
            db_status: dict[str, Any] = {"ok": True, "schema_version": schema}
        except Exception as e:  # noqa: BLE001
            db_status = {"ok": False, "error": type(e).__name__}
        return JSONResponse({"ok": db_status["ok"], "version": app_version, "db": db_status},
                            status_code=200 if db_status["ok"] else 503)

    async def get_jobs(_: Request) -> JSONResponse:
        data = await jobs.overview()
        data["security"] = auth.security_status(host)
        data["tokens"] = await asyncio.to_thread(db.job_tokens)
        return JSONResponse(data)

    async def get_job_runs(request: Request) -> JSONResponse:
        q = request.query_params
        limit = min(int(q.get("limit") or 50), 500) if (q.get("limit") or "50").isdigit() else 50
        runs = await asyncio.to_thread(db.job_runs, q.get("job") or None, limit)
        for r in runs:
            if r["id"] in jobs.runs and jobs.runs[r["id"]].status == "running":
                r["log_tail"] = jobs.runs[r["id"]].tail()
        return JSONResponse({"runs": runs})

    async def get_job_status(request: Request) -> JSONResponse:
        """A small read-only status for the phone control page. Any active job token may read it: the jobs it may
        start (running / last run, no logs) and the latest edition's links."""
        given = auth.bearer(request.headers)
        admin = auth.check_admin(given)
        rec = None if admin else await asyncio.to_thread(auth.job_token_allows, db, given, auth.ANY_JOB)
        last = await asyncio.to_thread(db.last_job_runs)
        out = []
        for name, spec in jobs.specs.items():
            if spec.hidden or (rec and rec.get("jobs") and name not in rec["jobs"]):
                continue
            run, prev = jobs.running(name), last.get(name)
            res = (prev or {}).get("result") if isinstance((prev or {}).get("result"), dict) else {}
            out.append({
                "name": name, "title": spec.title,
                "running": {"id": run.id, "job": run.job, "started": run.started,
                            **({"line": run.lines[-1][:160]} if admin and run.lines else {})} if run else None,
                "last": {"id": prev["id"], "status": prev["status"], "trigger": prev["trigger"],
                         "started_at": prev["started_at"], "finished_at": prev["finished_at"],
                         "error": (prev.get("error") or "")[:300] or None,
                         "summary": res.get("headline") or res.get("file") or res.get("date") or None} if prev else None,
            })
        ed = await asyncio.to_thread(db.get_edition)
        edition = None
        if ed:
            eid = edition_id(ed["date"], int(ed.get("version") or 1))
            files = {ext: f"/editions/{eid}.{ext}" for ext in ("html", "epub", "pdf")
                     if (out_dir / "editions" / f"{eid}.{ext}").exists()}
            edition = {"date": eid, "headline": ed.get("headline"), "files": files}
        return JSONResponse({"title": (cfg().get("paper") or {}).get("title") or "The Daily Brief",
                             "access": "admin" if admin else "token", "jobs": out, "edition": edition},
                            headers={"Cache-Control": "no-store"})

    async def get_job_run(request: Request) -> JSONResponse:
        rid = request.path_params["run_id"]
        r = jobs.run_state(int(rid)) if rid.isdigit() else None
        return JSONResponse(r) if r else JSONResponse({"error": "no such run"}, status_code=404)

    def _run_params(source: dict[str, Any]) -> dict[str, Any]:
        params = {k: source[k] for k in ("only", "send", "fresh", "date", "name", "task") if source.get(k) not in (None, "")}
        return params

    async def _trigger(name: str, trigger: str, params: dict[str, Any], wait: float) -> tuple[dict[str, Any], int]:
        spec = jobs.specs.get(name)
        if not spec or spec.hidden:
            return {"ok": False, "error": f"No job called {name}.",
                    "jobs": [n for n, s in jobs.specs.items() if not s.hidden]}, 404
        try:
            run = jobs.start(name, trigger, params)
        except JobBusy as e:
            return {"ok": False, "error": f"{spec.title} is already running.", "run": e.run.to_dict()}, 409
        except ValueError as e:
            return {"ok": False, "error": str(e)}, 400
        if wait > 0:
            await jobs.wait(run, min(wait, 600))
        d = run.to_dict()
        return {"ok": run.status != "error", "job": name, "title": spec.title, "run": d,
                "message": _run_message(spec.title, d)}, (202 if run.status == "running" else 200)

    def _run_message(title: str, d: dict[str, Any]) -> str:
        if d["status"] == "running":
            return f"{title}: started (run {d['id']})."
        if d["status"] == "ok":
            res = d.get("result") or {}
            extra = res.get("headline") or res.get("file") or res.get("date") or ""
            return f"{title}: done" + (f". {extra}" if extra else ".")
        return f"{title}: failed. {d.get('error') or ''}".strip()

    def _wait_param(v: Any) -> float:
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    async def post_job_run(request: Request) -> JSONResponse:
        """POST /api/jobs/<name>/run {only, send, date, wait, trigger}: admin token or a job token."""
        b = await body(request)
        trigger = b.get("trigger") if b.get("trigger") in ("ui", "api") else "api"
        data, status = await _trigger(request.path_params["name"], trigger,
                                      _run_params(b) | _run_params(dict(request.query_params)),
                                      _wait_param(b.get("wait") or request.query_params.get("wait")))
        return JSONResponse(data, status_code=status)

    async def get_run_link(request: Request) -> Response:
        """GET /run/<name>?token=…: a one-tap trigger for bookmarks and iOS Shortcuts. Always needs a token."""
        name = request.path_params["name"]
        q = request.query_params
        token = q.get("token") or auth.bearer(request.headers)
        if not await asyncio.to_thread(auth.can_trigger, db, token, name):
            data, status = {"ok": False, "error": "A valid job token is needed (?token=…)."}, 401
        else:
            data, status = await _trigger(name, "api", _run_params(dict(q)), _wait_param(q.get("wait")))
        headers = {"Cache-Control": "no-store"}
        accept = request.headers.get("accept", "")
        if q.get("format") == "json" or ("json" in accept and "html" not in accept):
            return JSONResponse(data, status_code=status, headers=headers)
        msg = data.get("message") or data.get("error") or ""
        page = ("<!doctype html><meta name=viewport content='width=device-width'><title>Paper</title>"
                "<body style='font:18px/1.4 Georgia,serif;margin:2em;max-width:30em'>"
                f"<p>{html.escape(msg)}</p></body>")
        return HTMLResponse(page, status_code=status, headers=headers)

    async def get_job_tokens(_: Request) -> JSONResponse:
        return JSONResponse({"tokens": await asyncio.to_thread(db.job_tokens)})

    async def post_job_token(request: Request) -> JSONResponse:
        """Create a job token. The token is in this response only; afterwards it is shown masked."""
        b = await body(request)
        name = str(b.get("name") or "").strip()[:60] or "token"
        allowed = b.get("jobs") or None
        if isinstance(allowed, str):
            allowed = [j.strip() for j in allowed.split(",") if j.strip()]
        bad = [j for j in allowed or [] if j not in ("clippings", "highlights")
               and (j not in jobs.specs or jobs.specs[j].hidden)]
        if bad:
            return JSONResponse({"error": f"Unknown job: {', '.join(bad)}"}, status_code=400)
        token, digest, hint = auth.new_job_token()
        tid = await asyncio.to_thread(db.add_job_token, name, digest, hint, allowed)
        base = str((cfg().get("paper") or {}).get("base_url") or "").rstrip("/") or str(request.base_url).rstrip("/")
        return JSONResponse({"id": tid, "name": name, "jobs": allowed, "token": token, "hint": hint,
                             "example": f"{base}/run/build?token={token}"}, status_code=201)

    async def delete_job_token(request: Request) -> JSONResponse:
        tid = request.path_params["token_id"]
        if not tid.isdigit() or not await asyncio.to_thread(db.revoke_job_token, int(tid)):
            return JSONResponse({"error": "no such token"}, status_code=404)
        return JSONResponse({"ok": True, "tokens": await asyncio.to_thread(db.job_tokens)})

    async def post_schedule_preview(request: Request) -> JSONResponse:
        b = await body(request)
        name = str(b.get("job") or "build")
        if name not in jobs.specs:
            return JSONResponse({"error": f"No job called {name}."}, status_code=404)
        try:
            count = max(1, min(int(b["count"]), 60)) if str(b.get("count", "")).isdigit() else 5
            return JSONResponse({"ok": True, **await jobs.preview(name, str(b.get("schedule") or ""), count)})
        except ScheduleError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def put_job_schedule(request: Request) -> JSONResponse:
        """Save `schedule.<job>` (plain English; "off" turns it off). Validated first."""
        name = request.path_params["name"]
        spec = jobs.specs.get(name)
        if not spec or not spec.schedulable:
            return JSONResponse({"error": f"{name} can't be scheduled."}, status_code=404)
        text = str((await body(request)).get("schedule") or "").strip() or "off"
        try:
            preview = await jobs.preview(name, text)
        except ScheduleError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        await asyncio.to_thread(store.set_value, ["schedule", name], text)
        committer.touch()
        return JSONResponse({"ok": True, **preview})

    async def get_backups(_: Request) -> JSONResponse:
        folder = db_backups.backup_dir(root)
        return JSONResponse({"folder": str(folder), "backups": await asyncio.to_thread(db_backups.list_backups, folder),
                             "keep": {"daily": db_backups.KEEP_DAILY, "weekly": db_backups.KEEP_WEEKLY}})

    async def post_backup(request: Request) -> JSONResponse:
        data, status = await _trigger("backup", "ui" if (await body(request)).get("trigger") == "ui" else "api", {}, 120)
        return JSONResponse(data, status_code=status)

    async def post_backup_restore(request: Request) -> JSONResponse:
        """Restore a snapshot by name (the current database is snapshotted first)."""
        b = await body(request)
        try:
            db_backups.resolve(db_backups.backup_dir(root), str(b.get("name") or ""))
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        await committer.flush()
        try:
            run = jobs.start("restore", "ui" if b.get("trigger") == "ui" else "api", {"name": b["name"]})
        except JobBusy:
            return JSONResponse({"ok": False, "error": "A backup job is running; try again in a moment."},
                                status_code=409)
        await jobs.wait(run, 300)
        if run.status != "ok":
            return JSONResponse({"ok": False, "error": run.error}, status_code=400)
        await asyncio.to_thread(history.ensure)
        return JSONResponse({"ok": True, **run.result})

    async def post_alert_test(_: Request) -> JSONResponse:
        c = cfg()
        title = (c.get("paper") or {}).get("title", "The Daily Brief")
        r = await alerts.send(c, f"{title}: test alert", "Alerts from your paper reach this device.", kind="test",
                              tags=["white_check_mark"])
        return JSONResponse(r, status_code=200 if r["sent"] else 400)

    ops_api = [
        Route("/health", get_health, methods=["GET"]),
        Route("/jobs", get_jobs, methods=["GET"]),
        Route("/jobs/status", get_job_status, methods=["GET"]),
        Route("/jobs/runs", get_job_runs, methods=["GET"]),
        Route("/jobs/runs/{run_id}", get_job_run, methods=["GET"]),
        Route("/jobs/tokens", get_job_tokens, methods=["GET"]),
        Route("/jobs/tokens", post_job_token, methods=["POST"]),
        Route("/jobs/tokens/{token_id}", delete_job_token, methods=["DELETE"]),
        Route("/jobs/schedule/preview", post_schedule_preview, methods=["POST"]),
        Route("/jobs/{name}/run", post_job_run, methods=["POST"]),
        Route("/jobs/{name}/schedule", put_job_schedule, methods=["PUT"]),
        Route("/backups", get_backups, methods=["GET"]),
        Route("/backups", post_backup, methods=["POST"]),
        Route("/backups/restore", post_backup_restore, methods=["POST"]),
        Route("/alerts/test", post_alert_test, methods=["POST"]),
    ]
    # === end of operations ===========================================================================

    # --- app --------------------------------------------------------------------------

    async def settings_redirect(_: Request) -> RedirectResponse:
        return RedirectResponse("/settings/")

    async def control_redirect(request: Request) -> RedirectResponse:
        """/control?token=kut_… → the phone control page (the token moves into the URL fragment)."""
        token = request.query_params.get("token", "")
        return RedirectResponse("/settings/#control" + (f"?token={token}" if re.fullmatch(r"[\w-]+", token) else ""))

    async def no_ui(_: Request) -> HTMLResponse:
        return HTMLResponse("<p>Settings UI not built. Run <code>npm install && npm run build</code> in <code>web/</code>.</p>")

    api = [
        Route("/settings", get_settings, methods=["GET"]),
        Route("/settings", put_settings, methods=["PUT"]),
        Route("/llm/models", llm_models, methods=["GET"]),
        Route("/llm/test", llm_test, methods=["POST"]),
        Route("/mcp/test", mcp_test, methods=["POST"]),
        Route("/tools", get_tools, methods=["GET"]),
        Route("/generators", get_generators, methods=["GET"]),
        Route("/paper-pages", get_paper_pages, methods=["GET"]),
        Route("/paper-pages", put_paper_pages, methods=["PUT"]),
        Route("/designer/draft", designer_draft, methods=["POST"]),
        Route("/designer/many", designer_many, methods=["POST"]),
        Route("/history", get_history, methods=["GET"]),
        Route("/history/restore", post_history_restore, methods=["POST"]),
        Route("/history/{commit}", get_history_diff, methods=["GET"]),
        Route("/sports/leagues", get_sports_leagues, methods=["GET"]),
        Route("/sports/teams", get_sports_teams, methods=["GET"]),
        Route("/research", research_state, methods=["GET"]),
        Route("/research/tasks", post_research_task, methods=["POST"]),
        Route("/research/tasks/{task_id:int}", put_research_task, methods=["PUT"]),
        Route("/research/tasks/{task_id:int}", delete_research_task, methods=["DELETE"]),
        Route("/research/leads/{lead_id:int}", put_research_lead, methods=["PUT"]),
        Route("/research/leads.csv", get_research_csv, methods=["GET"]),
        Route("/travel", get_travel, methods=["GET"]),
        Route("/travel/scan", post_travel_scan, methods=["POST"]),
        Route("/travel/stay", put_travel_stay, methods=["PUT"]),
        Route("/chat", post_chat, methods=["POST"]),
        Route("/designer/suggest", designer_suggest, methods=["POST"]),
        Route("/sections", get_sections, methods=["GET"]),
        Route("/sections/arrange", arrange_sections, methods=["POST"]),
        Route("/sections/{slug}", put_section, methods=["PUT"]),
        Route("/sections/{slug}", delete_section, methods=["DELETE"]),
        Route("/editions", get_editions, methods=["GET"]),
        Route("/build", get_build, methods=["GET"]),
        Route("/build", post_build, methods=["POST"]),
        Route("/send", post_send, methods=["POST"]),
        Route("/export", get_export, methods=["GET"]),
    ] + ops_api

    # --- paper engine: section health, read-later clippings, e-reader highlights (Readwise-compatible) ----------
    from . import intake
    from .health import section_health

    def paper_today() -> datetime:
        return datetime.now(ZoneInfo((cfg().get("paper") or {}).get("timezone", "UTC")))

    async def get_section_health(request: Request) -> JSONResponse:
        try:
            days = max(1, min(int(request.query_params.get("days", 7)), 365))
        except ValueError:
            return JSONResponse({"error": "days must be a number"}, status_code=400)
        return JSONResponse(await asyncio.to_thread(section_health, db, days, paper_today().date()))

    async def save_clipping(url: str, note: str) -> JSONResponse:
        try:
            clip = await intake.add_clipping(db, root, url, note)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        msg = f"Saved for the next paper: {clip['title'] or clip['url']}"
        return JSONResponse({**clip, "message": msg + (f" (couldn't read the article: {clip['error']})" if clip["error"] else "")})

    async def post_clipping(request: Request) -> JSONResponse:
        b = await body(request)
        return await save_clipping(str(b.get("url") or ""), str(b.get("note") or ""))

    async def get_clipping_add(request: Request) -> JSONResponse:  # for share-sheet Shortcuts: ?url=&note=&token=
        q = request.query_params
        return await save_clipping(q.get("url", ""), q.get("note", ""))

    async def get_clippings(request: Request) -> JSONResponse:
        rows = await asyncio.to_thread(db.list_clippings, request.query_params.get("status") or None)
        return JSONResponse({"clippings": [intake.clipping_summary(c) for c in rows]})

    async def delete_clipping(request: Request) -> JSONResponse:
        cid = request.path_params["clip_id"]
        if not cid.isdigit() or not await asyncio.to_thread(db.delete_clipping, int(cid)):
            return JSONResponse({"error": "no such clipping"}, status_code=404)
        return JSONResponse({"ok": True})

    async def readwise_auth(_: Request) -> Response:
        return Response(status_code=204)  # reached only with a valid token (or no ADMIN_TOKEN set)

    async def readwise_highlights(request: Request) -> JSONResponse:
        b = await body(request)
        return JSONResponse(await asyncio.to_thread(intake.save_highlights, db, b))

    async def get_highlights(request: Request) -> JSONResponse:
        q = request.query_params
        limit = int(q["limit"]) if q.get("limit", "").isdigit() else 200
        rows = await asyncio.to_thread(db.list_highlights, q.get("book") or None, limit)
        return JSONResponse({"highlights": rows})

    api += [
        Route("/health/sections", get_section_health, methods=["GET"]),
        Route("/clippings", get_clippings, methods=["GET"]),
        Route("/clippings", post_clipping, methods=["POST"]),
        Route("/clippings/add", get_clipping_add, methods=["GET"]),
        Route("/clippings/{clip_id}", delete_clipping, methods=["DELETE"]),
        Route("/highlights", get_highlights, methods=["GET"]),
        Route("/v2/auth", readwise_auth, methods=["GET"]),
        Route("/v2/auth/", readwise_auth, methods=["GET"]),
        Route("/v2/highlights", readwise_highlights, methods=["POST"]),
        Route("/v2/highlights/", readwise_highlights, methods=["POST"]),
    ]
    # --- end paper engine ------------------------------------------------------------------------------------

    ui = Mount("/settings", StaticFiles(directory=DIST, html=True)) if DIST.exists() else Route("/settings/{p:path}", no_ui)
    routes = [
        Mount("/api", routes=api),
        Mount("/mcp", app=paper_http),
        Route("/run/{name}", get_run_link, methods=["GET", "POST"]),
        Route("/settings", settings_redirect),
        Route("/control", control_redirect, methods=["GET"]),
        ui,
        Mount("/", StaticFiles(directory=out_dir, html=True)),
    ]
    return Starlette(routes=routes, middleware=[Middleware(intake.TokenAliases), Middleware(AdminAuth, store=db)],
                     lifespan=lifespan)


JOB_RUN_PATH = re.compile(r"^/api/jobs/([a-z_]+)/run/?$")
PUBLIC_API = ("/api/health",)
# Besides starting jobs, job tokens may feed the intake endpoints; a token limited to some jobs needs the scope
# named here in its list ("clippings" / "highlights") to use them.
INTAKE_SCOPES = (("/api/clippings", "clippings"), ("/api/v2/", "highlights"))


def token_scope(path: str, method: str) -> str | None:
    """What a job token would need to be allowed to reach this path (None: job tokens can't)."""
    if (m := JOB_RUN_PATH.match(path)) and method == "POST":
        return m.group(1)
    if path.rstrip("/") == "/api/jobs/status" and method == "GET":
        return auth.ANY_JOB
    if method in ("GET", "POST"):
        for prefix, scope in INTAKE_SCOPES:
            if path.startswith(prefix) and not (path == "/api/clippings" and method == "GET"):
                return scope
    return None


class AdminAuth(BaseHTTPMiddleware):
    """/api and /mcp need the admin token (unless ADMIN_TOKEN=off). A job token may only start its jobs and add
    clippings/highlights."""

    def __init__(self, app, store=None):
        super().__init__(app)
        self.store = store

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(("/api", "/mcp")) and path not in PUBLIC_API and auth.admin_token():
            given = auth.bearer(request.headers)
            if not auth.check_admin(given):
                scope = token_scope(path, request.method)
                allowed = bool(scope and self.store is not None
                               and await asyncio.to_thread(auth.job_token_allows, self.store, given, scope))
                if not allowed:
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)
