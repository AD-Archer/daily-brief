"""Jobs: the things the server does on a schedule or on request (build, send, scan travel, back up…).

Every run is recorded in the store's job_runs table (job, trigger, start/finish, status, log tail, error, result).
Triggers: "schedule", "api" (curl, iOS Shortcuts, /run links), "ui" (the web editor), "mcp" (the paper's MCP
server), "cli". Jobs that share a lane never overlap (a second build while one runs is refused).

Schedules are plain English in the settings, one per job: `schedule.<job>` (see schedule.py). The build schedule
follows the reviewed itinerary (travelplan.py): times are local wherever you are, and on a day you fly the build
runs at least 90 minutes before departure.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from . import alerts, db_backups
from .config import load_config
from .schedule import Schedule, ScheduleError, last_due, next_run, parse
from .store import Store
from .travelplan import TravelPlan, load_plan

TRIGGERS = ("schedule", "api", "ui", "mcp", "cli")
GRACE = timedelta(hours=3)  # a missed run (server was down) still runs if it's at most this late
LOG_TAIL_LINES = 120


class JobBusy(Exception):
    def __init__(self, run: "LiveRun"):
        super().__init__(f"{run.job} is already running (run {run.id})")
        self.run = run


@dataclass
class JobSpec:
    name: str
    title: str
    description: str
    fn: Callable[["LiveRun"], Awaitable[Any]]
    lane: str
    default_schedule: str = "off"
    schedulable: bool = True
    hidden: bool = False  # not listed and not triggerable by job tokens (e.g. restore)
    params: dict[str, str] = field(default_factory=dict)


@dataclass
class LiveRun:
    id: int
    job: str
    trigger: str
    params: dict[str, Any]
    cfg: dict[str, Any]
    started: float = field(default_factory=time.time)
    started_iso: str = ""
    finished: float | None = None
    status: str = "running"
    error: str | None = None
    result: Any = None
    lines: list[str] = field(default_factory=list)
    done: asyncio.Event = field(default_factory=asyncio.Event)

    def log(self, msg: str) -> None:
        self.lines.append(f"{datetime.now():%H:%M:%S}  {msg}")

    def tail(self) -> str:
        return "\n".join(self.lines[-LOG_TAIL_LINES:])[-12000:]

    def to_dict(self, full_log: bool = False) -> dict[str, Any]:
        return {"id": self.id, "job": self.job, "trigger": self.trigger, "params": self.params,
                "started": self.started, "finished": self.finished, "status": self.status, "error": self.error,
                "result": self.result, "log": self.lines if full_log else self.lines[-LOG_TAIL_LINES:]}


class JobManager:
    def __init__(self, config_path: Path, store: Store, on_change: Callable[[], None] | None = None,
                 flush: Callable[[], Awaitable[Any]] | None = None):
        self.config_path = Path(config_path)
        self.root = self.config_path.parent
        self.store = store
        self.on_change = on_change or (lambda: None)
        self.flush = flush
        self.specs: dict[str, JobSpec] = {}
        self.lanes: dict[str, LiveRun] = {}  # latest run per lane (running or finished)
        self.runs: dict[int, LiveRun] = {}  # recent runs in this process, for waiting / live logs
        self._plan: tuple[float, TravelPlan] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        for spec in default_jobs(self):
            self.register(spec)

    def register(self, spec: JobSpec) -> None:
        self.specs[spec.name] = spec

    def cfg(self) -> dict[str, Any]:
        return load_config(self.config_path)

    # --- running ------------------------------------------------------------------------------------------

    def running(self, name: str) -> LiveRun | None:
        lane = self.specs[name].lane
        run = self.lanes.get(lane)
        return run if run and run.status == "running" else None

    def start(self, name: str, trigger: str, params: dict[str, Any] | None = None,
              cfg: dict[str, Any] | None = None) -> LiveRun:
        """Start a job in the background. Raises KeyError (no such job), JobBusy, or ValueError (bad params)."""
        spec = self.specs[name]
        trigger = trigger if trigger in TRIGGERS else "api"
        params = dict(params or {})
        if busy := self.running(name):
            raise JobBusy(busy)
        cfg = cfg or self.cfg()
        _validate(name, params, self.store)
        run_id = self.store.start_job_run(name, trigger, params)
        run = LiveRun(run_id, name, trigger, params, cfg, started_iso=datetime.now().astimezone().isoformat())
        self.lanes[spec.lane] = run
        self.runs[run_id] = run
        for old in sorted(self.runs)[:-30]:
            self.runs.pop(old, None)
        task = asyncio.create_task(self._run(spec, run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def _run(self, spec: JobSpec, run: LiveRun) -> None:
        try:
            run.result = await spec.fn(run)
            run.status = "ok"
        except BaseException as e:  # noqa: BLE001 - surface everything (incl. SystemExit) to the run record
            run.status = "error"
            run.error = str(e) or type(e).__name__
            run.log(f"ERROR: {run.error}")
            if spec.name not in ("build", "sections"):  # builds alert from the pipeline
                await alerts.job_failed(run.cfg, spec.name, run.error)
            if isinstance(e, asyncio.CancelledError):
                raise
        finally:
            run.finished = time.time()
            try:
                self.store.finish_job_run(run.id, run.status, run.tail(), run.error, run.result,
                                          job=run.job, trigger=run.trigger, started_at=run.started_iso)
            finally:
                run.done.set()

    async def wait(self, run: LiveRun, timeout: float) -> bool:
        try:
            await asyncio.wait_for(run.done.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def build_state(self) -> dict[str, Any]:
        """The latest build in the shape /api/build has always returned."""
        run = self.lanes.get("build")
        if not run:
            return {"running": False, "log": [], "error": None, "started": None, "finished": None, "only": None,
                    "date": None}
        return {"running": run.status == "running", "log": run.lines, "error": run.error, "started": run.started,
                "finished": run.finished, "only": run.params.get("only") or None,
                "date": (run.result or {}).get("date") if isinstance(run.result, dict) else None,
                "run_id": run.id, "job": run.job}

    def run_state(self, run_id: int) -> dict[str, Any] | None:
        if run_id in self.runs:
            return self.runs[run_id].to_dict(full_log=True)
        r = self.store.job_run(run_id)
        if r:
            r["log"] = (r.pop("log_tail") or "").splitlines()
        return r

    # --- schedules ----------------------------------------------------------------------------------------

    def schedule_text(self, name: str, cfg: dict[str, Any]) -> str:
        sch = cfg.get("schedule") or {}
        spec = self.specs[name]
        if name in sch:
            v = sch.get(name)
            if v is False:  # an unquoted `off` in YAML reads as a boolean
                return "off"
            return str(v or "")
        return spec.default_schedule

    def schedule_of(self, name: str, cfg: dict[str, Any]) -> tuple[str, Schedule | None, str | None]:
        text = self.schedule_text(name, cfg)
        try:
            return text, parse(text), None
        except ScheduleError as e:
            return text, None, str(e)

    async def plan(self, cfg: dict[str, Any], max_age: float = 300) -> TravelPlan:
        if self._plan and time.time() - self._plan[0] < max_age:
            return self._plan[1]
        plan = await load_plan(cfg)
        self._plan = (time.time(), plan)
        return plan

    def forget_plan(self) -> None:
        self._plan = None

    def _timing(self, name: str, plan: TravelPlan):
        return plan.tz_for, (plan.adjust_build if name == "build" else None)

    async def overview(self) -> dict[str, Any]:
        cfg = self.cfg()
        plan = await self.plan(cfg)
        now = datetime.now(plan.home_tz)
        last = self.store.last_job_runs()
        jobs = []
        for name, spec in self.specs.items():
            if spec.hidden:
                continue
            text, sched, err = self.schedule_of(name, cfg)
            nxt = next_run(sched, now, *self._timing(name, plan)) if sched and spec.schedulable else None
            run = self.running(name)
            jobs.append({
                "name": name, "title": spec.title, "description": spec.description, "params": spec.params,
                "schedulable": spec.schedulable, "lane": spec.lane,
                "schedule": text if spec.schedulable else None,
                "schedule_description": sched.describe() if sched and spec.schedulable else None,
                "schedule_error": err, "next_run": nxt.isoformat() if nxt else None,
                "running": run.to_dict() if run else None, "last_run": last.get(name),
            })
        return {"jobs": jobs, "travel": plan.today(now), "now": now.isoformat(timespec="seconds")}

    async def preview(self, name: str, text: str, count: int = 5) -> dict[str, Any]:
        """Parse a schedule and list its next runs (with travel adjustments) without saving it."""
        sched = parse(text)
        cfg = self.cfg()
        plan = await self.plan(cfg)
        now = datetime.now(plan.home_tz)
        tz_for, adjust = self._timing(name, plan)
        out, t = [], now
        while len(out) < count and (t := next_run(sched, t, tz_for, adjust)):
            out.append(t.isoformat())
        runs = []  # the same times with where they apply, for a readable preview
        for iso in out:
            d = datetime.fromisoformat(iso).date()
            deps = plan.departures_on(d) if name == "build" else []
            runs.append({"at": iso, "timezone": getattr(tz_for(d), "key", str(tz_for(d))), "place": plan.place_on(d),
                         "departure": deps[0].isoformat() if deps else None})
        return {"schedule": text, "description": sched.describe(), "off": sched.off, "next_runs": out, "runs": runs,
                "home_timezone": plan.home_tz.key, "follows_itinerary": name == "build"}

    async def tick(self, now: datetime | None = None) -> list[str]:
        """Start every job whose scheduled time has come. Returns the names started."""
        cfg = self.cfg()
        plan = await self.plan(cfg)
        now = now or datetime.now(plan.home_tz)
        state = self.store.get_state("scheduler")
        started = []
        for name, spec in self.specs.items():
            if not spec.schedulable:
                continue
            _, sched, _err = self.schedule_of(name, cfg)
            if not sched or sched.off:
                continue
            due = last_due(sched, now, *self._timing(name, plan))
            if not due:
                continue
            prev = _parse_iso(state.get(name))
            if prev and prev >= due:
                continue
            state[name] = due.isoformat()
            self.store.set_state("scheduler", state)
            if now - due > GRACE:
                continue  # long missed (server was off): wait for the next one
            params = {}
            if name == "build":
                params["send"] = bool(((cfg.get("delivery") or {}).get("kindle") or {}).get("enabled"))
            try:
                self.start(name, "schedule", params, cfg)
                started.append(name)
            except JobBusy as e:
                rid = self.store.start_job_run(name, "schedule", params, status="skipped")
                self.store.finish_job_run(rid, "skipped", error=str(e))
        return started

    async def scheduler(self, every: float = 60) -> None:
        while True:
            await asyncio.sleep(every)
            try:
                await self.tick()
            except Exception as e:  # noqa: BLE001 - the scheduler must never die
                print(f"[scheduler] {type(e).__name__}: {e}", flush=True)


def _parse_iso(s: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo("UTC"))


def _only(params: dict[str, Any]) -> list[str]:
    only = params.get("only") or []
    if isinstance(only, str):
        only = only.split(",")
    return [str(s).strip() for s in only if str(s).strip()]


def _truthy(v: Any) -> bool:
    return str(v).lower() in ("1", "true", "yes", "on") if not isinstance(v, bool) else v


def _validate(name: str, params: dict[str, Any], store: Store) -> None:
    if name == "sections":
        only = _only(params)
        if not only:
            raise ValueError("Say which sections to build: only=slug1,slug2")
        known = {slug for slug, _, _ in store.list_sections()}
        unknown = [s for s in only if s not in known]
        if unknown:
            raise ValueError(f"No section called {', '.join(unknown)}. Known: {', '.join(sorted(known))}")
        params["only"] = only
    for k in ("send", "fresh"):
        if k in params:
            params[k] = _truthy(params[k])
    if name == "research" and params.get("task") not in (None, ""):
        ids = [int(x) for x in str(params["task"]).replace(" ", "").split(",") if x.isdigit()]
        known = {t["id"] for t in store.list_research_tasks()}
        if not ids or any(i not in known for i in ids):
            raise ValueError(f"No research task {params['task']}. Tasks: {', '.join(map(str, sorted(known))) or 'none'}")
        params["task"] = ids


# --- the jobs ----------------------------------------------------------------------------------------------


def default_jobs(m: JobManager) -> list[JobSpec]:
    from .backup import export_zip
    from .pipeline import build_edition, send_latest
    from . import travel

    async def build(run: LiveRun) -> dict[str, Any]:
        ed = await build_edition(run.cfg, None, bool(run.params.get("send")), log=run.log,
                                 fresh=bool(run.params.get("fresh")))
        return {"date": ed.id, "headline": ed.headline}

    async def sections(run: LiveRun) -> dict[str, Any]:
        ed = await build_edition(run.cfg, run.params["only"], False, log=run.log, fresh=bool(run.params.get("fresh")))
        return {"date": ed.id, "headline": ed.headline, "only": run.params["only"]}

    async def send(run: LiveRun) -> dict[str, Any]:
        date = await asyncio.to_thread(send_latest, run.cfg, run.params.get("date") or None)
        run.log(f"Sent {date} to Kindle.")
        return {"date": date}

    async def travel_scan(run: LiveRun) -> dict[str, Any]:
        r = await travel.scan(run.cfg, log=run.log)
        m.on_change()
        m.forget_plan()
        run.log(f"{r['events']} events, {r['detected']} new stays")
        return {"events": r["events"], "detected": r["detected"], "stays": len(r["stays"])}

    async def backup(run: LiveRun) -> dict[str, Any]:
        folder = db_backups.backup_dir(m.root)
        path = await asyncio.to_thread(db_backups.backup_now, m.store.path, folder)
        deleted = await asyncio.to_thread(db_backups.rotate, folder)
        run.log(f"Wrote {path.name} ({path.stat().st_size // 1024} KB)" + (f"; removed {', '.join(deleted)}" if deleted else ""))
        return {"file": path.name, "size": path.stat().st_size, "deleted": deleted}

    async def export(run: LiveRun) -> dict[str, Any]:
        if m.flush:
            await m.flush()
        folder = db_backups.backup_dir(m.root) / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"paper-export-{datetime.now():%Y-%m-%d-%H%M%S}"
        path = await asyncio.to_thread(export_zip, m.store, folder / name)
        for old in sorted(folder.glob("paper-export-*.zip"))[:-5]:
            old.unlink(missing_ok=True)
        run.log(f"Wrote {path.name}")
        return {"file": f"exports/{path.name}", "size": path.stat().st_size}

    async def research(run: LiveRun) -> dict[str, Any]:
        from .research import run_research

        results = await run_research(run.cfg, m.store, log=run.log, task_ids=run.params.get("task") or None)
        saved = sum(r.get("saved", 0) for r in results)
        failed = [r["title"] for r in results if r.get("error")]
        if failed and len(failed) == len(results):
            raise RuntimeError("Every research task failed: " + "; ".join(r["error"] for r in results))
        return {"tasks": len(results), "saved": saved, "failed": failed,
                "headline": f"{saved} new lead{'s' if saved != 1 else ''} from {len(results)} task"
                            f"{'s' if len(results) != 1 else ''}"}

    async def restore(run: LiveRun) -> dict[str, Any]:
        folder = db_backups.backup_dir(m.root)
        path = db_backups.resolve(folder, str(run.params.get("name", "")))
        if m.flush:
            await m.flush()
        info = await asyncio.to_thread(db_backups.restore, m.store, path)
        m.forget_plan()
        run.log(f"Restored {info['restored']}; the database as it was is in {info['safety_backup']}")
        return info

    return [
        JobSpec("build", "Build the paper", "Research, write and render today's edition (and send it to the Kindle "
                "when delivery is on, for scheduled builds).", build, lane="build", default_schedule="off",
                params={"send": "true to also email it to your Kindle",
                        "fresh": "true to rewrite every AI section (no reuse)"}),
        JobSpec("sections", "Build sections", "Re-run some sections and merge them into today's edition.", sections,
                lane="build", schedulable=False, params={"only": "section slugs, comma-separated"}),
        JobSpec("send", "Send to Kindle", "Email the latest (or a given) edition's EPUB to your Kindle.", send,
                lane="send", params={"date": "YYYY-MM-DD (default: latest)"}),
        JobSpec("travel_scan", "Scan travel", "Read the calendar for trips and update the itinerary for review.",
                travel_scan, lane="travel"),
        JobSpec("research", "Research", "The research bot: work on every enabled research task and save new leads "
                "(sponsors, venues, catering, donors).", research, lane="research",
                default_schedule="every day at 1:00", params={"task": "task ids, comma-separated (default: all enabled)"}),
        JobSpec("backup", "Back up now", "Snapshot the database to data/backups (keeps 14 daily + 8 weekly).",
                backup, lane="backup", default_schedule="every day at 3:00"),
        JobSpec("export", "Export", "Write everything as plain files in a zip under data/backups/exports.", export,
                lane="backup"),
        JobSpec("restore", "Restore a backup", "Replace the database with a snapshot.", restore, lane="backup",
                schedulable=False, hidden=True, params={"name": "backup file name"}),
    ]
