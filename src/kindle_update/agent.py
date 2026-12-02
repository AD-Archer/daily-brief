"""A minimal tool-calling agent loop over any OpenAI-compatible chat endpoint."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from openai import AsyncOpenAI, BadRequestError

from .mcp_hub import Tool


async def run_agent(
    llm: AsyncOpenAI,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[Tool],
    temperature: float | None = None,
    max_steps: int = 12,
    log: Callable[[str], None] = print,
    on_tool_error: Callable[[str, str], None] | None = None,
    on_tool_call: Callable[[Tool, dict[str, Any], str], None] | None = None,
    usage: dict[str, int] | None = None,
) -> str:
    """Run the tool loop and return the final reply. `on_tool_call(tool, args, result)` sees every call made;
    `usage` (if given) accumulates prompt_tokens / completion_tokens when the endpoint reports them."""
    by_name = {t.name: t for t in tools}
    schemas = [t.openai_schema() for t in tools]
    base: dict[str, Any] = {"model": model}
    if temperature is not None:
        base["temperature"] = temperature

    for _ in range(max_steps):
        kwargs = dict(base, messages=messages)
        if schemas:
            kwargs["tools"] = schemas
        resp = await chat(llm, **kwargs)
        _add_usage(usage, resp)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return msg.content or ""
        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ],
        })
        for tc in msg.tool_calls:
            tool = by_name.get(tc.function.name)
            try:
                args = json.loads(tc.function.arguments or "{}") or {}
            except json.JSONDecodeError:
                args = {}
            if tool is None:
                out = f"Unknown tool: {tc.function.name}"
            else:
                log(f"    → {tool.server}.{tool.tool}({_short(args)})")
                try:
                    out = await tool.call(args)
                except Exception as e:  # noqa: BLE001
                    out = f"TOOL ERROR: {type(e).__name__}: {e}"
            if on_tool_call and tool:
                on_tool_call(tool, args, out)
            if on_tool_error and tool and out.startswith("TOOL ERROR"):
                on_tool_error(f"{tool.server}.{tool.tool}", out.removeprefix("TOOL ERROR:").strip())
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})

    # Out of steps: force a final answer without tools.
    messages.append({"role": "user", "content": "You are out of tool calls. Write your final answer now."})
    resp = await chat(llm, **dict(base, messages=messages))
    _add_usage(usage, resp)
    return resp.choices[0].message.content or ""


def _add_usage(usage: dict[str, int] | None, resp: Any) -> None:
    u = getattr(resp, "usage", None)
    if usage is None or u is None:
        return
    for k in ("prompt_tokens", "completion_tokens"):
        usage[k] = usage.get(k, 0) + int(getattr(u, k, 0) or 0)


_NO_TEMPERATURE: set[str] = set()  # models that rejected a custom temperature this run


async def chat(llm: AsyncOpenAI, **kwargs: Any) -> Any:
    """chat.completions.create, retrying without `temperature` for models that refuse it."""
    if kwargs.get("model") in _NO_TEMPERATURE:
        kwargs.pop("temperature", None)
    try:
        return await llm.chat.completions.create(**kwargs)
    except BadRequestError as e:
        if "temperature" not in kwargs or "temperature" not in str(e).lower():
            raise
        _NO_TEMPERATURE.add(kwargs["model"])
        kwargs.pop("temperature")
        return await llm.chat.completions.create(**kwargs)


def parse_json(text: str) -> dict[str, Any]:
    """Pull a JSON object out of a model reply (tolerates code fences / chatter)."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _short(args: dict[str, Any]) -> str:
    s = json.dumps(args, ensure_ascii=False)
    return s if len(s) < 90 else s[:87] + "..."
