import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import APITimeoutError, AuthenticationError, BadRequestError, InternalServerError, NotFoundError, RateLimitError

from kindle_update import agent, fallback


def _err(cls, status, message):
    req = httpx.Request("POST", "http://llm/v1/chat/completions")
    return cls(message, response=httpx.Response(status, request=req), body=None)


class FakeLLM:
    """Answers per model: an exception to raise, or reply text. Records every call."""

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls.append(dict(kw))
        b = self.behaviour[kw["model"]]
        if callable(b):
            b = b(kw)
        if isinstance(b, BaseException):
            raise b
        msg = SimpleNamespace(content=b, tool_calls=None)
        return SimpleNamespace(model=kw["model"], choices=[SimpleNamespace(message=msg)])


@pytest.fixture(autouse=True)
def clean(tmp_path):
    fallback.reset()
    agent._NO_TEMPERATURE.clear()
    fallback.configure({"_root": str(tmp_path), "llm": {}})
    yield
    fallback.reset()


def cfg(tmp_path, **fb):
    return {"_root": str(tmp_path), "llm": {"model": "main", "fallbacks": fb}}


def test_role_list_then_default(tmp_path):
    c = cfg(tmp_path, reporter=["b", "c"], default=["d", "b"])
    assert fallback.fallback_models(c, "reporter", "main") == ["b", "c", "d"]
    assert fallback.fallback_models(c, "editor", "main") == ["d", "b"]
    assert fallback.fallback_models(c, "reporter", "b") == ["c", "d"]  # never the primary itself
    assert fallback.fallback_models(cfg(tmp_path, default="x, y"), "utility", "main") == ["x", "y"]
    assert fallback.fallback_models({"_root": str(tmp_path), "llm": {"fallbacks": ["z"]}}, "designer", "m") == ["z"]


def test_auto_fallback_from_tested_models(tmp_path):
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / "data" / "cache" / "model_tests.json").write_text(json.dumps({
        "slow": {"ok": True, "tool_calling": True, "latency_ms": 9000},
        "fast": {"ok": True, "tool_calling": True, "latency_ms": 800},
        "notools": {"ok": True, "tool_calling": False, "latency_ms": 100},
        "broken": {"ok": False},
        "main": {"ok": True, "tool_calling": True, "latency_ms": 10},
    }))
    c = cfg(tmp_path)
    assert fallback.fallback_models(c, "reporter", "main") == ["fast", "slow"]
    assert fallback.fallback_models(c, "designer", "main", needs_tools=False) == ["notools", "fast", "slow"]
    assert fallback.fallback_models(c, "utility", "main") == []  # only reporter/designer get automatic backups
    assert fallback.fallback_models(cfg(tmp_path, reporter=["x"]), "reporter", "main") == ["x"]  # configured wins


@pytest.mark.parametrize("exc,reason", [
    (_err(RateLimitError, 429, "slow down"), "HTTP 429 rate limited"),
    (_err(InternalServerError, 503, "upstream"), "HTTP 503 server error"),
    (_err(NotFoundError, 404, "model foo not found"), "model not found"),
    (_err(BadRequestError, 400, "The model `x` does not exist"), "model not found"),
    (_err(NotFoundError, 404, "No endpoints found that support tool use"), "no tool calling"),
    (_err(BadRequestError, 400, "this model does not support tools"), "no tool calling"),
    (APITimeoutError(httpx.Request("POST", "http://llm")), "timed out"),
])
def test_failover_reasons(exc, reason):
    assert fallback.failover_reason(exc) == reason


@pytest.mark.parametrize("exc", [
    _err(AuthenticationError, 401, "bad key"),
    _err(BadRequestError, 400, "messages: field required"),
    ValueError("not an API error"),
])
def test_no_failover_for_errors_another_model_cannot_fix(exc):
    assert fallback.failover_reason(exc) is None


def test_chat_fails_over_and_reports(tmp_path):
    fallback.configure(cfg(tmp_path, reporter=["b", "c"]))
    llm = FakeLLM({"main": _err(RateLimitError, 429, "busy"), "b": _err(InternalServerError, 502, "bad gw"), "c": "hi"})
    events = []
    resp = asyncio.run(agent.chat(llm, role="reporter", on_failover=events.append, model="main", messages=[]))
    assert resp.choices[0].message.content == "hi"
    assert [c["model"] for c in llm.calls] == ["main", "b", "c"]
    assert events == [{"requested": "main", "answered": "c", "role": "reporter",
                       "failed": [("main", "HTTP 429 rate limited"), ("b", "HTTP 502 server error")]}]
    assert fallback.describe(events[0]) == "main failed (HTTP 429 rate limited); answered by c (after b also failed)"

    # The failed models are skipped for a while: the next call goes straight to c, and still says so.
    llm.calls.clear()
    events.clear()
    asyncio.run(agent.chat(llm, role="reporter", on_failover=events.append, model="main", messages=[]))
    assert [c["model"] for c in llm.calls] == ["c"]
    assert events[0]["answered"] == "c"


def test_chat_raises_when_error_is_not_recoverable(tmp_path):
    fallback.configure(cfg(tmp_path, default=["b"]))
    llm = FakeLLM({"main": _err(AuthenticationError, 401, "bad key"), "b": "hi"})
    with pytest.raises(AuthenticationError):
        asyncio.run(agent.chat(llm, model="main", messages=[]))
    assert [c["model"] for c in llm.calls] == ["main"]


def test_chat_raises_last_error_when_all_fail(tmp_path):
    fallback.configure(cfg(tmp_path, default=["b"]))
    llm = FakeLLM({"main": _err(RateLimitError, 429, "busy"), "b": _err(InternalServerError, 500, "down")})
    with pytest.raises(InternalServerError):
        asyncio.run(agent.chat(llm, model="main", messages=[]))


def test_no_fallbacks_without_configuration(tmp_path):
    fallback.configure(cfg(tmp_path))
    llm = FakeLLM({"main": _err(RateLimitError, 429, "busy")})
    with pytest.raises(RateLimitError):
        asyncio.run(agent.chat(llm, role="utility", model="main", messages=[]))


def test_temperature_retry_still_works_per_model(tmp_path):
    fallback.configure(cfg(tmp_path, default=["b"]))

    def picky(kw):
        if "temperature" in kw:
            return _err(BadRequestError, 400, "Unsupported value: 'temperature' does not support 0.3")
        return "ok without temperature"

    llm = FakeLLM({"main": picky, "b": "should not be used"})
    resp = asyncio.run(agent.chat(llm, model="main", temperature=0.3, messages=[]))
    assert resp.choices[0].message.content == "ok without temperature"
    assert [("temperature" in c, c["model"]) for c in llm.calls] == [(True, "main"), (False, "main")]
    # remembered: the next call skips temperature straight away
    llm.calls.clear()
    asyncio.run(agent.chat(llm, model="main", temperature=0.3, messages=[]))
    assert ["temperature" in c for c in llm.calls] == [False]


def test_run_agent_puts_failover_in_log_and_section_notes(tmp_path):
    fallback.configure(cfg(tmp_path, reporter=["b"]))
    llm = FakeLLM({"main": _err(NotFoundError, 404, "model main not found"), "b": '{"cards": []}'})
    logs, notes = [], []
    out = asyncio.run(agent.run_agent(llm, "main", [{"role": "user", "content": "go"}], [], log=logs.append,
                                      on_tool_error=lambda tool, err: notes.append(f"Sports: {tool} failed: {err}")))
    assert out == '{"cards": []}'
    assert any("answered by b" in line for line in logs)
    assert notes == ["Sports: model main failed: model not found; answered by b"]


def test_fallbacks_off_for_model_tests(tmp_path):
    fallback.configure(cfg(tmp_path, default=["b"]))
    llm = FakeLLM({"main": _err(RateLimitError, 429, "busy"), "b": "hi"})
    with pytest.raises(RateLimitError):
        asyncio.run(agent.chat(llm, fallbacks=False, model="main", messages=[]))
