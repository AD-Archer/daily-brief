"""HTTP server: the paper (static output/) at /, the settings UI at /settings/, JSON API at /api.

If ADMIN_TOKEN is set, every /api request needs `Authorization: Bearer <token>`.
The paper itself (HTML/EPUB/RSS/OPDS) stays public so e-readers can fetch it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
import os
import secrets
import tempfile
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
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
from .pipeline import build_edition, send_latest
from .render import paths
from .settings import SettingsStore
from .store import StaleWrite
from .backup import export_zip

DIST = Path(__file__).parent / "webui" / "dist"
mimetypes.add_type("application/epub+zip", ".epub")


class BuildJob:
    def __init__(self) -> None:
        self.running = False
        self.log: list[str] = []
        self.error: str | None = None
        self.started: float | None = None
        self.finished: float | None = None
        self.only: list[str] | None = None
        self.date: str | None = None
        self._task: asyncio.Task[None] | None = None

    def state(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("running", "log", "error", "started", "finished", "only", "date")}

    def start(self, config_path: Path, only: list[str] | None, send: bool) -> None:
        self.running, self.log, self.error, self.only, self.date = True, [], None, only, None
        self.started, self.finished = time.time(), None
        self._task = asyncio.create_task(self._run(config_path, only, send))

    def _log(self, msg: str) -> None:
        self.log.append(f"{datetime.now():%H:%M:%S}  {msg}")

    async def _run(self, config_path: Path, only: list[str] | None, send: bool) -> None:
        try:
            ed = await build_edition(load_config(config_path), only, send, log=self._log)
            self.date = ed.date
        except BaseException as e:  # noqa: BLE001 - surface everything (incl. SystemExit) to the UI
            self.error = str(e) or type(e).__name__
            self._log(f"ERROR: {self.error}")
        finally:
            self.running, self.finished = False, time.time()


def create_app(config_path: str | Path = "config.yaml") -> Starlette:
    config_path = Path(config_path).resolve()
    root = config_path.parent
    store = SettingsStore(root, config_path)
    db = store.db
    job = BuildJob()
    cfg0 = load_config(config_path)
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
        resp = await chat(client, model=model, messages=[{"role": "user", "content": prompt}])
        return resp.choices[0].message.content or ""

    committer = AutoCommitter(history, write_commit_message)

    # --- the newspaper's own MCP server (also used in-process by the Ask agent) ----------------------
    async def hook_build(only: list[str] | None) -> str:
        if job.running:
            return "A build is already running; check build_status."
        job.start(config_path, only, False)
        return f"Started rebuilding {', '.join(only) if only else 'the whole paper'}. Check build_status."

    async def hook_scan() -> dict[str, Any]:
        r = await travel_mod.scan(cfg())
        committer.touch()
        return r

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
        build_status=lambda: job.state(), tool_catalog=lambda: load_catalog(), scan_travel=hook_scan,
    ))
    paper_http = paper.streamable_http_app(streamable_http_path="/", transport_security=http_security())

    # --- scheduler: daily build, weekly travel scan (times in the paper's timezone) --------------------
    def last_due(spec: str, now: datetime) -> datetime | None:
        """Most recent time `spec` ("06:30" daily, or "sun 18:00" weekly) was due, at or before now."""
        parts = (spec or "").lower().split()
        if not parts:
            return None
        try:
            hh, mm = (int(x) for x in parts[-1].split(":"))
        except ValueError:
            return None
        due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if len(parts) == 2:
            days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            if parts[0][:3] not in days:
                return None
            due -= timedelta(days=(now.weekday() - days.index(parts[0][:3])) % 7)
        if due > now:
            due -= timedelta(days=7 if len(parts) == 2 else 1)
        return due

    async def scheduler() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                c = cfg()
                sch = c.get("schedule") or {}
                now = datetime.now(ZoneInfo((c.get("paper") or {}).get("timezone", "UTC")))
                state = db.get_state("scheduler")
                for name in ("build", "travel_scan"):
                    due = last_due(str(sch.get(name) or ""), now)
                    if not due or state.get(name, "") >= due.isoformat() or now - due > timedelta(hours=3):
                        continue
                    state[name] = due.isoformat()
                    db.set_state("scheduler", state)
                    if name == "build" and not job.running:
                        send = bool(((c.get("delivery") or {}).get("kindle") or {}).get("enabled"))
                        job.start(config_path, None, send)
                    elif name == "travel_scan":
                        await hook_scan()
            except Exception as e:  # noqa: BLE001 - the scheduler must never die
                print(f"[scheduler] {type(e).__name__}: {e}", flush=True)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        main_loop["loop"] = asyncio.get_running_loop()
        await asyncio.to_thread(history.ensure)
        await committer.flush()  # anything edited outside the app since last time
        tick = asyncio.create_task(scheduler())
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
        data["admin_token_set"] = bool(os.environ.get("ADMIN_TOKEN"))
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
                client, model=model,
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

    async def get_travel(_: Request) -> JSONResponse:
        data = travel_mod.load_itinerary(cfg())
        sch = (cfg().get("schedule") or {}).get("travel_scan", "")
        return JSONResponse({**data, "schedule": sch})

    async def post_travel_scan(_: Request) -> JSONResponse:
        try:
            r = await hook_scan()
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
        try:
            for _ in range(12):
                msg = (await chat(client, model=model, messages=messages, tools=tools)).choices[0].message
                if not msg.tool_calls:
                    return JSONResponse({"reply": msg.content or "", "steps": steps, "changed": writes, "model": model})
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
                                 "changed": writes, "model": model})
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
            eds.append({"date": d["date"], "headline": d.get("headline"), "dek": d.get("dek"),
                        "generated_at": d.get("generated_at"), "cards": len(d.get("cards", [])),
                        "notes": d.get("notes", [])})
        return JSONResponse({"editions": eds})

    async def get_build(_: Request) -> JSONResponse:
        return JSONResponse(job.state())

    async def post_build(request: Request) -> JSONResponse:
        if job.running:
            return JSONResponse({"error": "A build is already running."}, status_code=409)
        b = await body(request)
        job.start(config_path, b.get("only") or None, bool(b.get("send")))
        return JSONResponse(job.state())

    async def post_send(request: Request) -> JSONResponse:
        b = await body(request)
        try:
            date = await asyncio.to_thread(send_latest, cfg(), b.get("date"))
            return JSONResponse({"ok": True, "date": date})
        except BaseException as e:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": str(e)})

    # --- backup ----------------------------------------------------------------------

    async def get_export(_: Request) -> Response:
        """Everything as plain files in a zip (same layout `kindle-update import-files` reads)."""
        name = f"paper-export-{datetime.now():%Y-%m-%d-%H%M%S}"
        with tempfile.TemporaryDirectory() as tmp:
            await committer.flush()
            path = await asyncio.to_thread(export_zip, db, Path(tmp) / name)
            data = path.read_bytes()
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})

    # --- app --------------------------------------------------------------------------

    async def settings_redirect(_: Request) -> RedirectResponse:
        return RedirectResponse("/settings/")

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
        Route("/travel", get_travel, methods=["GET"]),
        Route("/travel/scan", post_travel_scan, methods=["POST"]),
        Route("/travel/stay", put_travel_stay, methods=["PUT"]),
        Route("/chat", post_chat, methods=["POST"]),
        Route("/designer/suggest", designer_suggest, methods=["POST"]),
        Route("/sections", get_sections, methods=["GET"]),
        Route("/sections/{slug}", put_section, methods=["PUT"]),
        Route("/sections/{slug}", delete_section, methods=["DELETE"]),
        Route("/editions", get_editions, methods=["GET"]),
        Route("/build", get_build, methods=["GET"]),
        Route("/build", post_build, methods=["POST"]),
        Route("/send", post_send, methods=["POST"]),
        Route("/export", get_export, methods=["GET"]),
    ]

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
        Route("/settings", settings_redirect),
        ui,
        Mount("/", StaticFiles(directory=out_dir, html=True)),
    ]
    return Starlette(routes=routes, middleware=[Middleware(intake.TokenAliases), Middleware(AdminAuth)], lifespan=lifespan)


class AdminAuth(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        token = os.environ.get("ADMIN_TOKEN")
        if token and request.url.path.startswith(("/api", "/mcp")):
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not secrets.compare_digest(given, token):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)
