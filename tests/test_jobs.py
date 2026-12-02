import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from kindle_update.jobs import JobBusy, JobManager, JobSpec
from kindle_update.settings import SettingsStore

NY = ZoneInfo("America/New_York")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "off")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("paper:\n  timezone: America/New_York\nschedule:\n  build: '06:30'\n  travel_scan: sun 18:00\n")
    return cfg


def manager(project, calls):
    st = SettingsStore(project.parent, project)
    m = JobManager(project, st.db)

    async def ping(run):
        calls.append((run.trigger, dict(run.params)))
        run.log("pong")
        await asyncio.sleep(0.01)
        return {"pong": True}

    async def fail(run):
        raise RuntimeError("nope")

    m.register(JobSpec("build", "Ping build", "", ping, lane="build"))  # replaces the real build job
    m.register(JobSpec("travel_scan", "Ping scan", "", ping, lane="travel"))
    m.register(JobSpec("backup", "Fail", "", fail, lane="backup", default_schedule="every day at 3:00"))
    return m, st


def test_scheduler_runs_each_due_time_once(project):
    calls = []

    async def go():
        m, st = manager(project, calls)
        started = await m.tick(datetime(2026, 12, 2, 6, 31, tzinfo=NY))
        assert "build" in started
        await asyncio.sleep(0.05)
        assert await m.tick(datetime(2026, 12, 2, 6, 40, tzinfo=NY)) == []  # already ran for 6:30
        assert calls == [("schedule", {"send": False})]
        # the legacy state key is the job name; state survives across managers
        m2, _ = manager(project, calls)
        assert await m2.tick(datetime(2026, 12, 2, 7, 0, tzinfo=NY)) == []
        # too late (server was off more than 3 hours): skipped, then picks up the next day
        assert await m2.tick(datetime(2026, 12, 3, 10, 0, tzinfo=NY)) == []
        assert "build" in await m2.tick(datetime(2026, 12, 4, 6, 30, tzinfo=NY))
        await asyncio.sleep(0.05)
        runs = st.db.job_runs()
        assert [(r["job"], r["trigger"], r["status"]) for r in runs if r["job"] == "build"] == \
            [("build", "schedule", "ok"), ("build", "schedule", "ok")]
        assert runs[0]["log_tail"].endswith("pong")

    asyncio.run(go())


def test_busy_lane_and_failed_runs_are_recorded(project):
    calls = []

    async def go():
        m, st = manager(project, calls)
        run = m.start("build", "api")
        with pytest.raises(JobBusy):
            m.start("build", "ui")
        await m.wait(run, 2)
        assert run.status == "ok" and run.result == {"pong": True}
        bad = m.start("backup", "api")
        await m.wait(bad, 2)
        r = st.db.job_run(bad.id)
        assert r["status"] == "error" and r["error"] == "nope" and "ERROR: nope" in r["log_tail"]
        with pytest.raises(ValueError):
            m.start("sections", "api", {})  # needs `only`
        with pytest.raises(ValueError):
            m.start("sections", "api", {"only": "no-such-section"})
        with pytest.raises(KeyError):
            m.start("nope", "api")

    asyncio.run(go())


def test_overview_and_saved_schedules(project):
    async def go():
        m, st = manager(project, [])
        st.set_value(["schedule", "build"], "weekdays 6:30")
        st.set_value(["schedule", "export"], "sometimes")
        data = await m.overview()
        jobs = {j["name"]: j for j in data["jobs"]}
        assert jobs["build"]["schedule_description"] == "Weekdays at 6:30" and jobs["build"]["next_run"]
        assert jobs["travel_scan"]["schedule"] == "sun 18:00"  # legacy key, same name
        assert jobs["backup"]["schedule"] == "every day at 3:00"  # default
        assert jobs["export"]["schedule_error"] and jobs["export"]["next_run"] is None
        assert "restore" not in jobs  # hidden
        assert data["travel"]["effective_timezone"] == "America/New_York"

    asyncio.run(go())


def test_preview_lists_where_each_run_applies(project):
    async def go():
        m, _ = manager(project, [])
        p = await m.preview("build", "weekdays 6:30", 3)
        assert p["description"] == "Weekdays at 6:30" and len(p["runs"]) == 3
        assert [r["at"] for r in p["runs"]] == p["next_runs"]
        assert all(r["timezone"] == "America/New_York" and r["place"] is None for r in p["runs"])
        assert p["home_timezone"] == "America/New_York" and p["follows_itinerary"]
        assert not (await m.preview("backup", "every day at 3:00", 1))["follows_itinerary"]

    asyncio.run(go())
