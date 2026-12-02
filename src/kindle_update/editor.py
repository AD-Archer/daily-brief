"""The newsroom: generators (plain Python) and agents (LLM + MCP tools) per section, then a front-page pass.

Content lives in sections/:
  pages.yaml      the paper's pages in order: [{id, title}]
  NN-name.md      one section each: front matter (page, generator or tools, instructions…) + the brief
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from openai import AsyncOpenAI

from .agent import chat, parse_json, run_agent
from .config import role_model, root
from .generators import GeneratorContext, GeneratorState, available_generators
from .images import ImageStore, new_http
from .mcp_hub import MCPHub
from .models import Card, Edition

DEFAULT_PAGES = [{"id": "main", "title": "The Paper"}]


@dataclass
class Section:
    slug: str
    title: str
    prompt: str
    page: str = ""  # id of the newspaper page it appears on (sections/pages.yaml)
    generator: str | None = None  # name of a generator module: produced by Python, no LLM
    options: dict[str, Any] = field(default_factory=dict)  # generator options
    instructions: str = ""  # section-specific writing instructions (agents)
    model: str | None = None  # per-section model override (agents)
    servers: list[str] | None = None  # None = every connected server
    tools: list[str] | None = None  # "server.tool" names or globs, e.g. ["homeserver.caldav_*"]
    order: int = 50
    max_cards: int = 4
    max_steps: int = 12
    max_images: int = 2
    enabled: bool = True
    weekdays: list[str] | None = None  # e.g. ["mon"] for a weekly section


def load_pages(directory: Path) -> list[dict[str, str]]:
    try:
        pages = yaml.safe_load((directory / "pages.yaml").read_text()) or []
        pages = [{"id": str(p["id"]), "title": str(p.get("title") or p["id"]), **({"model": str(p["model"])} if p.get("model") else {})}
                 for p in pages if p.get("id")]
        return pages or DEFAULT_PAGES
    except FileNotFoundError:
        return DEFAULT_PAGES


def load_sections(directory: Path) -> list[Section]:
    sections: list[Section] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.startswith(("_", ".")):
            continue
        raw = path.read_text()
        meta: dict[str, Any] = {}
        body = raw
        if raw.startswith("---"):
            _, fm, body = raw.split("---", 2)
            meta = yaml.safe_load(fm) or {}
        servers = meta.get("servers")
        if servers in ("all", "*"):
            servers = None
        sections.append(Section(
            slug=path.stem,
            title=meta.get("title", path.stem.title()),
            prompt=body.strip(),
            page=str(meta.get("page") or ""),
            generator=meta.get("generator") or None,
            options=meta.get("options") or {},
            instructions=str(meta.get("instructions") or "").strip(),
            model=meta.get("model") or None,
            servers=servers,
            tools=[str(t) for t in meta["tools"]] if meta.get("tools") else None,
            order=int(meta.get("order", 50)),
            max_cards=int(meta.get("max_cards", 4)),
            max_steps=int(meta.get("max_steps", 12)),
            max_images=int(meta.get("max_images", 2)),
            enabled=bool(meta.get("enabled", True)),
            weekdays=[d.lower()[:3] for d in meta["weekdays"]] if meta.get("weekdays") else None,
        ))
    return sorted(sections, key=lambda s: (s.order, s.slug))


SECTION_SYSTEM = """You are a reporter for "{title}", a personal daily newspaper written for {owner} and read on an e-ink Kindle each morning.
Now: {now} ({tz}). {weekly}

You are writing the "{section}" section. Use your tools to gather real, current information first.
Never invent facts, names, numbers, links or events. Explore efficiently: start broad, then only drill into what matters.

Write about {owner}'s world, never about your process:
- Don't mention tools, queries, permissions, roles, truncated or missing results, or what you couldn't find. If a topic has no data, leave it out; failures are reported to {owner} separately.
- Don't tell {owner} things they obviously know about themselves (their role, their name, their job).
- Prefer numbers, changes and what needs action over descriptions of state.

Style: newspaper-terse, concrete, scannable. Lead with what {owner} must DO or KNOW. Include times, names, deadlines. No emojis or decorative symbols, no filler, no pleasantries.

{owner}'s standing instructions for the whole paper:
{instructions}
{section_instructions}
When finished, reply with ONLY a JSON object, no prose and no code fences:
{{"cards": [{{"title": "...", "body": "markdown, max ~100 words", "items": ["short markdown bullet", "..."], "priority": 1, "kind": "card", "link": "", "image": "", "image_query": ""}}]}}
- priority: 1 = must see today, 2 = useful, 3 = nice to know
- kind: "card" (default), "brief" (one or two lines), or "stat" (a single key number/fact as the title, one-line body)
- link: optional URL of the source (e.g. the article), copied exactly from tool results
- image: optional photo URL copied exactly from tool results (e.g. an RSS "image:" line). image_query: optional
  Wikipedia article title whose photo fits the card (a place, person, organisation or thing). Use at most {max_images}
  images in total, only where a photo genuinely helps.
- At most {max_cards} cards. If there is genuinely nothing worth printing, return {{"cards": []}}."""

FRONT_SYSTEM = """You are the editor-in-chief of "{title}", {owner}'s personal morning paper. Now: {now}. {weekly}
Below are today's section drafts as JSON. Write the front page:
- "headline": the single most important thing about {owner}'s day, max ~10 words, newspaper style.
- "dek": one sentence sub-headline that frames the day.
- "lead": a card titled like "Today at a glance" whose items are the 3-6 most important actions or facts across ALL sections, in the order they should be handled. Each item max ~15 words.
Use only facts present in the drafts. Reply with ONLY JSON:
{{"headline": "...", "dek": "...", "lead": {{"title": "...", "body": "optional short markdown", "items": ["..."]}}}}"""


def _weekly_note(now: datetime) -> str:
    if now.weekday() == 0:
        return "It is Monday: where relevant, include a brief look back at last week and the shape of this week."
    if now.weekday() == 4:
        return "It is Friday: where relevant, flag anything that must close out before the weekend."
    return "Cover today in detail and the rest of this week briefly."


def tool_matches(server: str, tool: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(f"{server}.{tool}", p) or fnmatch.fnmatch(tool, p) for p in patterns)


class Newsroom:
    def __init__(self, cfg: dict[str, Any], log=print):
        self.cfg = cfg
        self.log = log
        llm = cfg.get("llm") or {}
        self.model = llm.get("model") or None  # None: generators only, no AI
        self.reporter_model = role_model(cfg, "reporter")
        self.editor_model = role_model(cfg, "editor")
        self.page_models: dict[str, str] = {}
        self.temperature = llm.get("temperature")
        self.client = (AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none")
                       if self.model else None)
        self.concurrency = int(llm.get("concurrency", 3))
        paper = cfg.get("paper") or {}
        self.title = paper.get("title", "The Daily Brief")
        self.owner = paper.get("owner", "the reader")
        self.tzname = paper.get("timezone", "UTC")
        self.now = datetime.now(ZoneInfo(self.tzname))
        self.instructions = (llm.get("instructions") or "(none)").strip()
        self.root = root(cfg)

    def _fmt(self, template: str, **extra: Any) -> str:
        return template.format(
            title=self.title, owner=self.owner, tz=self.tzname,
            now=self.now.strftime("%A %d %B %Y, %H:%M"), weekly=_weekly_note(self.now),
            instructions=self.instructions, **extra,
        )

    async def build(self, only: list[str] | None = None, previous: Edition | None = None) -> Edition:
        """Research and write the edition.

        With `only` + `previous` (today's saved edition), just those sections are re-run and merged
        into the existing paper, then the front page is rewritten over everything.
        """
        sections_dir = self.root / "sections"
        all_sections = [s for s in load_sections(sections_dir) if s.enabled]
        pages = load_pages(sections_dir)
        self.page_models = {p["id"]: p["model"] for p in pages if p.get("model")}
        today = self.now.strftime("%a").lower()
        sections = [s for s in all_sections if not s.weekdays or today in s.weekdays]
        if only:
            sections = [s for s in all_sections if s.slug in only]
        notes: list[str] = []
        cards: list[Card] = []
        if only and previous and previous.date == self.now.strftime("%Y-%m-%d"):
            rerun = {s.slug for s in sections}
            titles = {s.title for s in sections}
            cards = [c for c in previous.cards if c.kind != "lead" and c.origin not in rerun
                     and not (not c.origin and c.section in titles)]
            notes = [n for n in previous.notes if not any(f"'{t}'" in n or n.startswith(f"{t}:") for t in titles)
                     and "MCP server" not in n]

        self.generators = available_generators(self.root)
        async with MCPHub(self.cfg.get("mcp_servers"), log=self.log) as hub, new_http() as http:
            self.hub, self.http = hub, http
            self.images = ImageStore(self.root / "data" / "cache" / "img", self.root / "output" / "editions" / "img", http)
            notes += [f"MCP server '{n}' unavailable: {e}" for n, e in hub.errors.items()]
            sem = asyncio.Semaphore(self.concurrency)

            async def run(section: Section) -> list[Card]:
                if section.generator:  # no LLM: don't hold an agent slot
                    out = await self._generate(section, notes)
                else:
                    async with sem:
                        out = await self._section(section, notes)
                for c in out:
                    c.origin = section.slug
                return out

            for result in await asyncio.gather(*(run(s) for s in sections)):
                cards += result

        layout = self._layout(pages, all_sections, cards)
        rank = {t: i for i, t in enumerate(t for pg in layout for t in pg["sections"])}
        cards.sort(key=lambda c: rank.get(c.section, 999))  # stable: keeps priority order within

        top = min(cards, key=lambda c: c.priority, default=None)
        headline, dek = (top.title if top else f"{self.now:%A}'s brief"), ""
        if cards and self.client:
            try:
                front = await self._front_page(cards)
                headline = front.get("headline") or headline
                dek = front.get("dek") or ""
                if front.get("lead"):
                    cards.insert(0, Card.from_dict({**front["lead"], "kind": "lead", "priority": 1}, section="Front"))
            except Exception as e:  # noqa: BLE001
                notes.append(f"Front page failed: {e}")

        return Edition(
            date=self.now.strftime("%Y-%m-%d"), title=self.title, headline=headline, dek=dek,
            cards=cards, notes=list(dict.fromkeys(notes)), generated_at=self.now.isoformat(timespec="minutes"),
            layout=layout,
        )

    @staticmethod
    def _layout(pages: list[dict[str, str]], sections: list[Section], cards: list[Card]) -> list[dict[str, Any]]:
        """Pages in order, each listing the section headings its sections produced (generators may make several)."""
        ids = [p["id"] for p in pages]
        out = []
        for pg in pages:
            titles: list[str] = []
            for s in sections:
                if (s.page if s.page in ids else ids[0]) != pg["id"]:
                    continue
                for c in cards:
                    if (c.origin == s.slug or (not c.origin and c.section == s.title)) and c.section not in titles:
                        titles.append(c.section)
            if titles:
                out.append({"id": pg["id"], "title": pg["title"], "sections": titles})
        return out

    # --- generators (no LLM) ------------------------------------------------------------------

    async def _generate(self, s: Section, notes: list[str]) -> list[Card]:
        mod = self.generators.get(s.generator or "")
        if not mod:
            notes.append(f"{s.title}: unknown generator '{s.generator}' (available: {', '.join(sorted(self.generators))})")
            return []
        self.log(f"[{s.slug}] running generator '{s.generator}' (no AI)…")
        ctx = GeneratorContext(
            section=s.title, options={**getattr(mod, "DEFAULT_OPTIONS", {}), **s.options}, now=self.now,
            hub=self.hub, http=self.http, images=self.images,
            state=GeneratorState(self.root / "data" / "state" / f"{s.slug}.json"),
            cache_dir=self.root / "data" / "cache", project_root=self.root, log=self.log,
        )
        try:
            cards = await mod.build(ctx)
            notes += ctx.notes
            self.log(f"[{s.slug}] done: {len(cards)} cards")
            return cards
        except Exception as e:  # noqa: BLE001
            notes.append(f"{s.title}: generator failed: {type(e).__name__}: {e}")
            self.log(f"[{s.slug}] FAILED: {e}")
            return []

    # --- agents ---------------------------------------------------------------------------------

    async def _section(self, s: Section, notes: list[str]) -> list[Card]:
        if not self.client:
            notes.append(f"Skipped '{s.title}': no AI model configured.")
            return []
        tools, missing = self.hub.tools_for(s.servers)
        if s.tools:
            tools = [t for t in tools if tool_matches(t.server, t.tool, s.tools)]
            if not tools:
                notes.append(f"Skipped '{s.title}': no connected tool matches {', '.join(s.tools)}.")
                self.log(f"[{s.slug}] skipped, tool filter matched nothing")
                return []
        if s.servers and missing and len(missing) == len(s.servers):
            notes.append(f"Skipped '{s.title}': none of its servers are connected ({', '.join(missing)}).")
            self.log(f"[{s.slug}] skipped, no servers")
            return []
        model = s.model or self.page_models.get(s.page) or self.reporter_model
        self.log(f"[{s.slug}] researching with {len(tools)} tools ({model})…")
        section_instructions = (f"\nInstructions for this section (these win over the general ones):\n{s.instructions}\n"
                                if s.instructions else "")
        messages = [
            {"role": "system", "content": self._fmt(SECTION_SYSTEM, section=s.title, max_cards=s.max_cards,
                                                    max_images=s.max_images, section_instructions=section_instructions)},
            {"role": "user", "content": s.prompt},
        ]

        def tool_failed(tool: str, err: str) -> None:
            notes.append(f"{s.title}: {tool} failed: {err[:160]}")

        try:
            reply = await run_agent(self.client, model, messages, tools, self.temperature, s.max_steps,
                                    log=lambda m: self.log(f"[{s.slug}]{m}"), on_tool_error=tool_failed)
            try:
                data = parse_json(reply)
            except Exception:
                messages += [{"role": "assistant", "content": reply},
                             {"role": "user", "content": "That was not valid JSON. Reply with ONLY the JSON object."}]
                data = parse_json(await run_agent(self.client, model, messages, [], self.temperature, 1))
            raw = (data.get("cards") or [])[: s.max_cards]
            cards = [Card.from_dict({**c, "image": ""}, section=s.title) for c in raw]
            await self._attach_images(cards, raw, s.max_images)
            self.log(f"[{s.slug}] done: {len(cards)} cards")
            return cards
        except Exception as e:  # noqa: BLE001
            notes.append(f"Section '{s.title}' failed: {type(e).__name__}: {e}")
            self.log(f"[{s.slug}] FAILED: {e}")
            return []

    async def _attach_images(self, cards: list[Card], raw: list[dict[str, Any]], limit: int) -> None:
        """Resolve the agent's image hints into local greyscale files (no tokens)."""
        async def one(card: Card, hint: dict[str, Any]) -> None:
            url, query = str(hint.get("image") or ""), str(hint.get("image_query") or "")
            if url:
                card.image = await self.images.from_url(url) or ""
                # Feed thumbnails are tiny (BBC: 240px); the article's og:image is usually full size.
                if card.image and card.link and self.images.width(card.image) < 400:
                    card.image = await self.images.og_image(card.link) or card.image
            if not card.image and query:
                card.image, card.image_caption = await self.images.wikipedia(query)
                card.image = card.image or ""
            if not card.image and (url or query) and card.link:
                card.image = await self.images.og_image(card.link) or ""

        wanted = [(c, h) for c, h in zip(cards, raw) if h.get("image") or h.get("image_query")][:limit]
        await asyncio.gather(*(one(c, h) for c, h in wanted))

    async def _front_page(self, cards: list[Card]) -> dict[str, Any]:
        drafts = json.dumps([{"section": c.section, "title": c.title, "body": c.body[:400], "items": c.items,
                              "priority": c.priority} for c in cards if c.priority <= 2], ensure_ascii=False)
        resp = await chat(
            self.client,
            model=self.editor_model,
            messages=[{"role": "system", "content": self._fmt(FRONT_SYSTEM)}, {"role": "user", "content": drafts}],
            **({"temperature": self.temperature} if self.temperature is not None else {}),
        )
        return parse_json(resp.choices[0].message.content or "{}")
