"""Connects to the configured MCP servers and exposes their tools as OpenAI function tools."""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from .builtin_tools import BUILTIN_TOOLS

MAX_RESULT_CHARS = 15_000


@dataclass
class Tool:
    name: str  # name exposed to the model: "<server>__<tool>"
    server: str
    tool: str
    description: str
    parameters: dict[str, Any]
    call: Callable[[dict[str, Any]], Awaitable[str]]  # truncated, for LLM context
    call_raw: Callable[[dict[str, Any]], Awaitable[str]] | None = None  # full text, for pages

    def openai_schema(self) -> dict[str, Any]:
        params = self.parameters or {"type": "object", "properties": {}}
        params.setdefault("type", "object")
        params.setdefault("properties", {})
        return {
            "type": "function",
            "function": {"name": self.name, "description": (self.description or "")[:1024], "parameters": params},
        }


def _safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name)[:64]


def _result_text(result: Any, limit: int | None = MAX_RESULT_CHARS) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", []) or []:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
        elif getattr(block, "type", None) == "resource":
            res = block.resource
            parts.append(getattr(res, "text", None) or f"[resource {getattr(res, 'uri', '')}]")
        else:
            parts.append(f"[{getattr(block, 'type', 'content')} omitted]")
    if not parts and getattr(result, "structured_content", None):
        parts.append(str(result.structured_content))
    text = "\n".join(parts) or "(empty result)"
    if getattr(result, "is_error", False):
        text = "TOOL ERROR: " + text
    if limit and len(text) > limit:
        text = text[:limit] + f"\n…[truncated {len(text) - limit} chars]"
    return text


class MCPHub:
    """`async with MCPHub(cfg["mcp_servers"]) as hub:` then `hub.tools_for([...])`."""

    def __init__(self, servers: dict[str, dict[str, Any]] | None, verbose: bool = True,
                 log: Callable[[str], None] = print):
        self.specs = servers or {}
        self.verbose = verbose
        self.log = log
        self.tools: dict[str, list[Tool]] = {}
        self.errors: dict[str, str] = {}
        self._shutdown = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def __aenter__(self) -> "MCPHub":
        self.tools["builtin"] = [self._builtin(t) for t in BUILTIN_TOOLS]
        # One long-lived task per server: MCP transports use anyio cancel scopes that must be
        # exited by the task that entered them, and a broken server must not affect the others.
        loop = asyncio.get_running_loop()
        waits = []
        for name, spec in self.specs.items():
            if not spec or spec.get("enabled", True) is False:
                continue
            ready: asyncio.Future[None] = loop.create_future()
            self._tasks.append(asyncio.create_task(self._serve(name, spec, ready)))
            waits.append(ready)
        if waits:
            await asyncio.wait(waits)
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._shutdown.set()
        if self._tasks:
            _, pending = await asyncio.wait(self._tasks, timeout=10)
            for t in pending:
                t.cancel()

    async def _serve(self, name: str, spec: dict[str, Any], ready: asyncio.Future[None]) -> None:
        try:
            async with AsyncExitStack() as stack:
                async with asyncio.timeout(float(spec.get("connect_timeout", 30))):
                    session = await self._connect(stack, spec)
                    listed = await session.list_tools()
                self.tools[name] = self._wrap(name, spec, session, listed.tools)
                self._log(f"[mcp] {name}: connected, {len(self.tools[name])} tools")
                ready.set_result(None)
                await self._shutdown.wait()
        except BaseException as e:  # noqa: BLE001 - one bad server must not kill the paper
            if not ready.done():
                self.tools.pop(name, None)
                self.errors[name] = _first_error(e)
                self._log(f"[mcp] {name}: FAILED ({self.errors[name]})")
                ready.set_result(None)

    async def call_json(self, server: str, tool: str, args: dict[str, Any] | None = None) -> Any:
        """Call a tool directly (no LLM) and parse its JSON result. Raises on tool errors."""
        t = next((x for x in self.tools.get(server, []) if x.tool == tool), None)
        if t is None:
            raise LookupError(f"{server}.{tool} is not available" + (f" ({self.errors[server]})" if server in self.errors else ""))
        text = await (t.call_raw or t.call)(args or {})
        if text.startswith("TOOL ERROR:"):
            raise RuntimeError(f"{tool}: {text[12:].strip()}")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def tools_for(self, servers: list[str] | None) -> tuple[list[Tool], list[str]]:
        """Tools for the given server names (None = all). Returns (tools, missing_servers)."""
        names = list(self.tools) if servers is None else servers
        tools: list[Tool] = []
        missing: list[str] = []
        for n in names:
            if n in self.tools:
                tools.extend(self.tools[n])
            else:
                missing.append(n)
        return tools, missing

    # --- internals -----------------------------------------------------------------

    async def _connect(self, stack: AsyncExitStack, spec: dict[str, Any]) -> ClientSession:
        headers = {k: v for k, v in (spec.get("headers") or {}).items() if v and not v.endswith("Bearer ")}
        if spec.get("command"):
            params = StdioServerParameters(
                command=spec["command"],
                args=[str(a) for a in spec.get("args", [])],
                env={**os.environ, **{k: str(v) for k, v in (spec.get("env") or {}).items()}},
            )
            read, write = await stack.enter_async_context(stdio_client(params))
        elif spec.get("url"):
            if spec.get("transport") == "sse":
                read, write = await stack.enter_async_context(sse_client(spec["url"], headers=headers))
            else:
                http = await stack.enter_async_context(create_mcp_http_client(headers=headers))
                read, write = await stack.enter_async_context(streamable_http_client(spec["url"], http_client=http))
        else:
            raise ValueError("server needs either `url` or `command`")
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        return session

    def _wrap(self, server: str, spec: dict[str, Any], session: ClientSession, tools: list[Any]) -> list[Tool]:
        allow = set(spec.get("tools") or [])
        deny = set(spec.get("exclude") or [])
        timeout = float(spec.get("call_timeout", 120))
        out: list[Tool] = []
        for t in tools:
            if (allow and t.name not in allow) or t.name in deny:
                continue

            async def call(args: dict[str, Any], _name: str = t.name) -> str:
                return _result_text(await session.call_tool(_name, arguments=args, read_timeout_seconds=timeout))

            async def call_raw(args: dict[str, Any], _name: str = t.name) -> str:
                r = await session.call_tool(_name, arguments=args, read_timeout_seconds=timeout)
                sc = getattr(r, "structured_content", None)
                if sc is not None and not getattr(r, "is_error", False):
                    # Prefer structured output: list results otherwise arrive as one text block per item.
                    if isinstance(sc, dict) and set(sc) == {"result"}:
                        sc = sc["result"]
                    return json.dumps(sc, ensure_ascii=False, default=str)
                return _result_text(r, None)

            out.append(Tool(
                name=_safe(f"{server}__{t.name}"), server=server, tool=t.name,
                description=t.description or "", parameters=dict(t.input_schema or {}), call=call, call_raw=call_raw,
            ))
        return out

    @staticmethod
    def _builtin(t: dict[str, Any]) -> Tool:
        async def call(args: dict[str, Any], _fn=t["fn"]) -> str:
            return await _fn(**args)

        return Tool(name=f"builtin__{t['name']}", server="builtin", tool=t["name"],
                    description=t["description"], parameters=t["parameters"], call=call)

    def _log(self, msg: str) -> None:
        if self.verbose:
            self.log(msg)


def _first_error(e: BaseException) -> str:
    """Unwrap anyio ExceptionGroups to the first real error message."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    while e.__cause__ is not None and not str(e):
        e = e.__cause__
    if isinstance(e, asyncio.CancelledError):
        return "connection failed or timed out (check the URL and that the server is reachable)"
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
