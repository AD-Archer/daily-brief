"""The section designer: turns "I want a sports section for the Sixers" into a ready section file.

One LLM call per request. It sees the real tool catalog, the generators (zero-token Python sections), the paper's
pages and the existing sections, and must only use what exists.
"""

from __future__ import annotations

import json
import re
from typing import Any

import yaml
from openai import AsyncOpenAI

from .agent import chat, parse_json
from .config import role_model

COMMON = """You design sections for "{title}", a personal daily newspaper that {owner} reads on an e-ink Kindle.
About {owner} (their standing instructions): {instructions}

How a section can get its content:
1. A GENERATOR: plain Python, costs zero AI tokens, fast and exact. ALWAYS prefer a generator when one fits.
2. An AI AGENT: an LLM that calls MCP tools and writes the cards. Costs tokens; use it when judgment or synthesis is needed.

Generators available (name: what it does, then its options with defaults as YAML):
{generators}

MCP tools available to agents, as server.tool: description:
{tools}

The paper's pages (a section belongs to exactly one): {pages}
Existing sections (title, page, how, brief):
{sections}
"""

DRAFT = COMMON + """
Design ONE section for this request: "{request}"
{current}
Rules:
- If the request changes something an existing section already covers ("add X to my sports", "make Work shorter"),
  EDIT that section: set "edit" to its slug and return its complete new version (keep what it already has, e.g. keep
  existing teams/feeds in the options and add the new ones). Otherwise "edit" is null.
- Use only generators and tools listed above, with exact names. Never invent tools or generator options.
- For an agent, pick the smallest set of tools that does the job (usually 2-8) as "server.tool" names.
- For RSS-based news, use the news generator with real, well-known public feed URLs you are confident exist.
- Pick an existing page, or propose a new one in new_page if none fits (e.g. a Sports page for sports).
- Write the brief as clear plain-English steps for the reporter. Put tone/priorities in instructions.
Reply with ONLY JSON:
{{"edit": null or "<slug of the existing section being changed>", "title": "...", "page": "<page id>", "new_page": null or {{"id": "lowercase-id", "title": "..."}},
  "generator": null or "<generator name>", "options_yaml": "<YAML for the generator's options, or empty>",
  "tools": ["server.tool", ...], "prompt": "<the brief>", "instructions": "<section-specific style/priorities, or empty>",
  "max_cards": 4, "weekdays": [], "explanation": "<one or two sentences to {owner}: what you built and why, incl. any limits>"}}"""

DRAFT_MANY = COMMON + """
Design {count} NEW sections that together fulfil this request: "{request}"
They should complement each other and the existing sections (no overlaps). Same rules as always:
- Use only generators and tools listed above, with exact names; prefer generators where they fit.
- For an agent, the smallest set of tools that does the job, as "server.tool" names.
- Put them on an existing page or propose ONE new page (same new_page on each section that goes there).
Reply with ONLY JSON:
{{"sections": [{{"title": "...", "page": "<page id>", "new_page": null or {{"id": "...", "title": "..."}},
  "generator": null or "<name>", "options_yaml": "", "tools": ["server.tool"], "prompt": "...",
  "instructions": "", "max_cards": 4, "weekdays": [], "explanation": "<one sentence: what it gives {owner}>"}}]}}"""

SUGGEST = COMMON + """
Suggest 4 to 6 NEW sections {owner} would find genuinely useful each morning. Each must cover something NO existing
section already covers (read their briefs). Mix work and life: media, hobbies, health, learning, local life, sports,
not only work. Base them on the tools and generators available. Favour generators where possible. Be specific
(name the teams, feeds, programs or data involved). Reply with ONLY JSON:
{{"ideas": [{{"title": "...", "page": "<existing page id or a new one>", "why": "<one sentence>",
  "request": "<the request to pass to the designer to build it>", "uses": "generator name or 'AI agent'"}}]}}"""


def _catalog_text(catalog: dict[str, Any]) -> str:
    lines = []
    for server, info in catalog.items():
        if not info.get("ok"):
            continue
        for t in info.get("tools", []):
            desc = (t.get("description") or "").strip().split("\n")[0][:150]
            lines.append(f"{server}.{t['name']}: {desc}")
    return "\n".join(lines) or "(none connected)"


def _generators_text(generators: dict[str, Any]) -> str:
    out = []
    for name, mod in sorted(generators.items()):
        opts = yaml.safe_dump(getattr(mod, "DEFAULT_OPTIONS", {}), sort_keys=False, allow_unicode=True).strip()
        doc = (mod.__doc__ or "").strip()
        out.append(f"- {name}: {getattr(mod, 'DESCRIPTION', '')}\n  {doc[:600]}\n  options:\n"
                   + "\n".join("    " + line for line in opts.splitlines()))
    return "\n".join(out)


def _sections_text(sections: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"- {s['meta'].get('title', s['slug'])} (page {s['meta'].get('page', '?')}, "
        f"{'generator ' + s['meta']['generator'] if s['meta'].get('generator') else 'AI agent'}"
        f"{', tools ' + ', '.join(s['meta']['tools']) if s['meta'].get('tools') else ''}) [slug {s['slug']}]: "
        + " ".join(s["prompt"].split())[:220]
        + (f"\n    current options: {' '.join(s['options_yaml'].split())[:500]}" if s.get("options_yaml") else "")
        for s in sections
    ) or "(none)"


class Designer:
    def __init__(self, cfg: dict[str, Any], catalog: dict[str, Any], generators: dict[str, Any],
                 pages: list[dict[str, str]], sections: list[dict[str, Any]]):
        llm = cfg.get("llm") or {}
        if not role_model(cfg, "designer"):
            raise ValueError("Set an AI model first (AI model tab).")
        self.client = AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none",
                                  timeout=120, max_retries=1)
        self.model = role_model(cfg, "designer")
        self.catalog, self.generators, self.pages, self.sections = catalog, generators, pages, sections
        paper = cfg.get("paper") or {}
        self.vars = {
            "title": paper.get("title", "The Daily Brief"), "owner": paper.get("owner", "the reader"),
            "instructions": (llm.get("instructions") or "(none)").strip(),
            "generators": _generators_text(generators), "tools": _catalog_text(catalog),
            "pages": ", ".join(f"{p['id']} ({p['title']})" for p in pages), "sections": _sections_text(sections),
        }

    async def _ask(self, prompt: str) -> dict[str, Any]:
        resp = await chat(self.client, role="designer", model=self.model, messages=[{"role": "user", "content": prompt}])
        return parse_json(resp.choices[0].message.content or "{}")

    async def suggest(self) -> list[dict[str, Any]]:
        data = await self._ask(SUGGEST.format(**self.vars))
        return [i for i in data.get("ideas", []) if i.get("title") and i.get("request")][:6]

    async def draft(self, request: str, current: dict[str, Any] | None = None) -> dict[str, Any]:
        cur = ""
        if current:
            cur = ("This is an EDIT of the existing section below; keep what works and change what the request asks.\n"
                   + json.dumps(current, ensure_ascii=False)[:4000])
        d = await self._ask(DRAFT.format(**self.vars, request=request, current=cur))
        if current and current.get("slug"):
            d["edit"] = current["slug"]
        return self._validate(d)

    async def draft_many(self, request: str, count: int = 4) -> list[dict[str, Any]]:
        """Several new sections from one request, each validated like a single draft."""
        count = max(1, min(int(count or 4), 8))
        data = await self._ask(DRAFT_MANY.format(**self.vars, request=request, count=count))
        return self._number([self._validate({**d, "edit": None}) for d in (data.get("sections") or [])[:count]])

    async def draft_each(self, requests: list[str]) -> list[dict[str, Any]]:
        """One draft per request (e.g. several suggested ideas), in parallel."""
        import asyncio

        results = await asyncio.gather(*(self.draft(r) for r in requests[:8]), return_exceptions=True)
        return self._number([r for r in results if isinstance(r, dict)])

    def _number(self, drafts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Give drafts in one batch distinct positions and file names."""
        base = max([int(s["meta"].get("order", 50)) for s in self.sections] + [0])
        taken = {s["slug"] for s in self.sections}
        for i, d in enumerate(drafts, start=1):
            sec = d["section"]
            if d.get("edit"):
                continue
            order = base + 10 * i
            sec["meta"]["order"] = order
            name = re.sub(r"[^a-z0-9]+", "-", sec["meta"]["title"].lower()).strip("-") or "section"
            slug, n = f"{order}-{name}", 2
            while slug in taken:
                slug, n = f"{order}-{name}-{n}", n + 1
            taken.add(slug)
            sec["slug"] = slug
        return drafts

    def _validate(self, d: dict[str, Any]) -> dict[str, Any]:
        """Keep the draft honest: only real tools/generators/pages; work out servers and a file name."""
        warnings = []
        page_ids = {p["id"] for p in self.pages}
        new_page = d.get("new_page") if isinstance(d.get("new_page"), dict) else None
        page = str(d.get("page") or "")
        if new_page and new_page.get("id"):
            new_page = {"id": re.sub(r"[^a-z0-9-]", "-", str(new_page["id"]).lower()).strip("-"),
                        "title": str(new_page.get("title") or new_page["id"])}
            page = new_page["id"] if new_page["id"] not in page_ids else new_page["id"]
            if new_page["id"] in page_ids:
                new_page = None
        elif page not in page_ids:
            page = self.pages[0]["id"]

        meta: dict[str, Any] = {"title": str(d.get("title") or "New section").strip(), "page": page}
        gen = d.get("generator")
        options_yaml = ""
        if gen and gen in self.generators:
            meta["generator"] = gen
            options_yaml = str(d.get("options_yaml") or "")
            try:
                if options_yaml.strip() and not isinstance(yaml.safe_load(options_yaml), dict):
                    raise ValueError
            except Exception:  # noqa: BLE001
                warnings.append("The generator options weren't valid YAML, so defaults are used.")
                options_yaml = yaml.safe_dump(getattr(self.generators[gen], "DEFAULT_OPTIONS", {}), sort_keys=False)
        else:
            if gen:
                warnings.append(f"There is no '{gen}' generator, so this is an AI agent section.")
            known = {f"{srv}.{t['name']}" for srv, info in self.catalog.items() if info.get("ok")
                     for t in info.get("tools", [])}
            tools = [t for t in (d.get("tools") or []) if t in known]
            dropped = [t for t in (d.get("tools") or []) if t not in known]
            if dropped:
                warnings.append(f"Removed tools that don't exist: {', '.join(dropped)}.")
            meta["servers"] = sorted({t.split(".", 1)[0] for t in tools}) or ["builtin"]
            if tools:
                meta["tools"] = tools
            if d.get("instructions"):
                meta["instructions"] = str(d["instructions"]).strip()
            meta["max_cards"] = int(d.get("max_cards") or 4)
        if d.get("weekdays"):
            meta["weekdays"] = [str(w).lower()[:3] for w in d["weekdays"]]
        existing = next((s for s in self.sections if s["slug"] == d.get("edit")), None)
        if existing:  # an edit keeps the section's file, position and anything the draft didn't set
            slug = existing["slug"]
            meta = {**{k: v for k, v in existing["meta"].items() if k not in ("tools", "servers", "generator")}, **meta}
        else:
            order = max([int(s["meta"].get("order", 50)) for s in self.sections] + [0]) + 10
            meta["order"] = order
            slug = f"{order}-" + (re.sub(r"[^a-z0-9]+", "-", meta["title"].lower()).strip("-") or "section")
        return {
            "edit": slug if existing else None,
            "section": {"slug": slug, "meta": meta, "prompt": str(d.get("prompt") or "").strip(),
                        "options_yaml": options_yaml},
            "new_page": new_page,
            "explanation": str(d.get("explanation") or ""),
            "warnings": warnings,
        }
