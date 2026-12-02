import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from kindle_update import auth
from kindle_update.store import Store
from kindle_update.web import AdminAuth


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "paper.db")


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")
    return "admin-secret"


def test_admin_token_is_created_once(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    env = tmp_path / ".env"
    said = []
    assert auth.ensure_admin_token(env, log=said.append) == "created"
    tok = auth.admin_token()
    assert tok and len(tok) > 30 and f"ADMIN_TOKEN={tok}" in env.read_text()
    assert tok not in said[0] and tok[-4:] in said[0]  # never printed in full
    assert oct(env.stat().st_mode)[-3:] == "600"
    assert auth.ensure_admin_token(env, log=said.append) == "set" and len(said) == 1


@pytest.mark.parametrize("value", ["off", "OFF", "none", "false"])
def test_admin_token_off(tmp_path, monkeypatch, value):
    monkeypatch.setenv("ADMIN_TOKEN", value)
    assert auth.ensure_admin_token(tmp_path / ".env") == "off"
    assert auth.admin_token() is None and not (tmp_path / ".env").exists()
    assert auth.check_admin(None)


@pytest.mark.parametrize("host,private", [
    ("127.0.0.1", True), ("localhost", True), ("::1", True), ("192.168.1.20", True), ("10.0.0.5", True),
    ("0.0.0.0", False), ("::", False), ("8.8.8.8", False), ("example.com", False),
])
def test_private_hosts(host, private):
    assert auth.is_private_host(host) is private


def test_warning_only_without_token_on_public_address(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "off")
    assert auth.security_status("0.0.0.0")["warning"]
    assert auth.security_status("127.0.0.1")["warning"] is None
    monkeypatch.setenv("ADMIN_TOKEN", "x" * 40)
    assert auth.security_status("0.0.0.0")["warning"] is None


def test_job_tokens_hashed_scoped_and_revocable(store, admin):
    token, digest, hint = auth.new_job_token()
    assert token.startswith("kut_") and digest != token and token not in hint
    tid = store.add_job_token("phone", digest, hint, ["backup"])
    listed = store.job_tokens()
    assert listed[0]["hint"] == hint and "token_hash" not in listed[0]
    assert auth.can_trigger(store, token, "backup")
    assert not auth.can_trigger(store, token, "build")  # scoped
    assert auth.can_trigger(store, admin, "build")  # the admin token can run anything
    assert not auth.can_trigger(store, "kut_wrong", "backup") and not auth.can_trigger(store, None, "backup")
    assert store.job_tokens()[0]["last_used_at"]
    assert store.revoke_job_token(tid) and not store.revoke_job_token(tid)
    assert not auth.can_trigger(store, token, "backup")
    assert store.job_tokens() == [] and len(store.job_tokens(include_revoked=True)) == 1


def test_job_token_needed_for_run_links_even_with_admin_off(store, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "off")
    assert not auth.can_trigger(store, None, "build")
    assert not auth.can_trigger(store, "off", "build")


def _app(store):
    async def ok(_):
        return JSONResponse({"ok": True})

    routes = [Route("/api/health", ok), Route("/api/settings", ok), Route("/api/jobs/{name}/run", ok, methods=["POST"]),
              Route("/mcp/", ok, methods=["POST"]), Route("/", ok)]
    return TestClient(Starlette(routes=routes, middleware=[Middleware(AdminAuth, store=store)]))


def test_middleware(store, admin):
    c = _app(store)
    token, digest, hint = auth.new_job_token()
    store.add_job_token("phone", digest, hint, ["build"])
    bearer = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    assert c.get("/").status_code == 200  # the paper is public
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/settings").status_code == 401
    assert c.get("/api/settings", headers=bearer("nope")).status_code == 401
    assert c.get("/api/settings", headers=bearer(admin)).status_code == 200
    assert c.post("/mcp/").status_code == 401 and c.post("/mcp/", headers=bearer(admin)).status_code == 200
    assert c.post("/api/jobs/build/run", headers=bearer(token)).status_code == 200
    assert c.post("/api/jobs/backup/run", headers=bearer(token)).status_code == 401  # not its job
    assert c.get("/api/settings", headers=bearer(token)).status_code == 401  # job tokens only start jobs


def test_job_tokens_work_for_clipping_links(store, admin):
    from kindle_update.intake import TokenAliases

    async def ok(_):
        return JSONResponse({"ok": True})

    routes = [Route("/api/clippings/add", ok), Route("/api/clippings", ok, methods=["GET", "POST"]),
              Route("/api/v2/highlights", ok, methods=["POST"])]
    c = TestClient(Starlette(routes=routes, middleware=[Middleware(TokenAliases), Middleware(AdminAuth, store=store)]))
    anyjob, d1, h1 = auth.new_job_token()
    store.add_job_token("phone", d1, h1)
    buildonly, d2, h2 = auth.new_job_token()
    store.add_job_token("build", d2, h2, ["build"])
    clip, d3, h3 = auth.new_job_token()
    store.add_job_token("share sheet", d3, h3, ["clippings"])
    assert c.get(f"/api/clippings/add?url=https://x.y&token={anyjob}").status_code == 200
    assert c.get(f"/api/clippings/add?url=https://x.y&token={clip}").status_code == 200
    assert c.get(f"/api/clippings/add?url=https://x.y&token={buildonly}").status_code == 401
    assert c.get("/api/clippings", headers={"Authorization": f"Bearer {anyjob}"}).status_code == 401  # listing
    assert c.post("/api/v2/highlights", headers={"Authorization": f"Token {anyjob}"}).status_code == 200
    assert c.post("/api/v2/highlights", headers={"Authorization": f"Token {clip}"}).status_code == 401


def test_any_job_token_may_read_the_status(store, admin):
    async def ok(_):
        return JSONResponse({"ok": True})

    routes = [Route("/api/jobs/status", ok), Route("/api/jobs/runs", ok),
              Route("/api/clippings/{cid}", ok, methods=["DELETE"])]
    c = TestClient(Starlette(routes=routes, middleware=[Middleware(AdminAuth, store=store)]))
    clip, d1, h1 = auth.new_job_token()
    store.add_job_token("share sheet", d1, h1, ["clippings"])
    bearer = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    assert c.get("/api/jobs/status").status_code == 401
    assert c.get("/api/jobs/status", headers=bearer("kut_wrong")).status_code == 401
    assert c.get("/api/jobs/status", headers=bearer(clip)).status_code == 200  # any active token, read-only
    assert c.get("/api/jobs/status", headers=bearer(admin)).status_code == 200
    assert c.get("/api/jobs/runs", headers=bearer(clip)).status_code == 401  # logs stay admin-only
    assert c.delete("/api/clippings/1", headers=bearer(clip)).status_code == 401
    assert not auth.can_trigger(store, clip, "build")


def test_middleware_off(store, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "off")
    assert _app(store).get("/api/settings").status_code == 200
