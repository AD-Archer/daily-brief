"""The newsroom: generators (plain Python) and agents (LLM + MCP tools) per section, then a front-page pass.

Content lives in the store (data/paper.db):
  pages           the paper's pages in order: [{id, title, model?, days?, lead_on?}]
  sections        one each, named like "NN-name": front matter (page, generator or tools, instructions…) + the brief

Before anything runs (no tokens), a section is skipped when its `days:` (or its page's `days:`) don't include today,
or its `when:` condition is false (conditions.py). Skipped sections leave no trace in the paper, only a line in the
build log ("[60-trip] skipped: no trip within 7 days") and a row in the section health table. A page with
`lead_on: weekends` moves to the front on those days.

AI sections whose config and tool results are unchanged since their last run reuse that run's cards (reuse.py).
Every section's run is recorded (store.section_runs, served by /api/health/sections), and every new card is
compared with the previous edition to set Card.status (markers.py).
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from openai import AsyncOpenAI

from . import builtin_tools, itinerary
from .agent import chat, parse_json, run_agent
from .conditions import ConditionContext, days_match, describe_days, evaluate, is_weekend, parse_days, validate
from .config import role_model, root
from .generators import GeneratorContext, GeneratorState, available_generators
from .health import SLOW_SECONDS
from .images import ImageStore, new_http
from .markers import mark_changes
from .mcp_hub import MCPHub
from .models import Card, Edition, edition_id
from .reuse import config_hash, dated_args, record, replay
from .store import Store, open_store

DEFAULT_PAGES = [{"id": "main", "title": "The Paper"}]


@dataclass
class Section:
    slug: str
    title: str
    prompt: str
    page: str = ""  # id of the newspaper page it appears on (see load_pages)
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
    days: Any = None  # None (daily) | "weekdays" | "weekends" | ["mon", …]; the older `weekdays: [mon]` means the same
    when: Any = None  # a condition checked before running, e.g. {"trip_within_days": 7} (see conditions.py)
    reuse_if_unchanged: bool = True  # AI sections: reprint the last cards if config and tool results are unchanged
    reuse_ignore: list[str] = field(default_factory=list)  # extra volatile JSON keys to ignore when comparing results
    meta: dict[str, Any] = field(default_factory=dict)  # the raw front matter

    @property
    def weekdays(self) -> list[str] | None:  # backward compatible view of `days`
        d = parse_days(self.days)
        return None if d is None else [["mon", "tue", "wed", "thu", "fri", "sat", "sun"][i] for i in sorted(d)]


def load_pages(store: Store) -> list[dict[str, Any]]:
    pages = store.get_doc("pages") or []
    pages = [{"id": str(p["id"]), "title": str(p.get("title") or p["id"]),
              **{k: p[k] for k in ("model", "days", "lead_on") if p.get(k)}}
             for p in pages if isinstance(p, dict) and p.get("id")]
    for p in pages:
        parse_days(p.get("days"))
        parse_days(p.get("lead_on"))
    return pages or DEFAULT_PAGES


def pages_for_day(pages: list[dict[str, Any]], d) -> list[dict[str, Any]]:
    """Today's page order: pages whose `lead_on` matches today come first, otherwise the order is kept."""
    return sorted(pages, key=lambda p: not (p.get("lead_on") and days_match(p["lead_on"], d)))


def load_sections(store: Store) -> list[Section]:
    sections: list[Section] = []
    for slug, meta, body in store.list_sections():
        servers = meta.get("servers")
        if servers in ("all", "*"):
            servers = None
        days = meta.get("days") or meta.get("weekdays") or None
        try:
            parse_days(days)
            validate(meta.get("when"))
        except (TypeError, ValueError) as e:
            raise ValueError(f"{slug}: {e}") from e
        sections.append(Section(
            slug=slug,
            title=meta.get("title", slug.title()),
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
            days=days,
            when=meta.get("when") or None,
            reuse_if_unchanged=bool(meta.get("reuse_if_unchanged", True)),
            reuse_ignore=[str(k) for k in meta.get("reuse_ignore") or []],
            meta=meta,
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
    if is_weekend(now.date()):
        return (f"It is the weekend ({now:%A}): lead with what makes a good {now:%A} (plans, sports, events, long "
                "reads); mention work only if it truly can't wait until Monday.")
    if now.weekday() == 0:
        return ("It is a weekday (Monday): where relevant, include a brief look back at last week and the shape of "
                "this week.")
    if now.weekday() == 4:
        return "It is a weekday (Friday): where relevant, flag anything that must close out before the weekend."
    return f"It is a weekday ({now:%A}). Cover today in detail and the rest of this week briefly."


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
        self.reuse = bool(llm.get("reuse_if_unchanged", True))  # global switch for reusing unchanged AI sections
        paper = cfg.get("paper") or {}
        self.title = paper.get("title", "The Daily Brief")
        self.owner = paper.get("owner", "the reader")
        self.tzname = paper.get("timezone", "UTC")
        self.now = datetime.now(ZoneInfo(self.tzname))
        self.instructions = (llm.get("instructions") or "(none)").strip()
        self.root = root(cfg)
        self.store = open_store(self.root)
        self.build_id = f"{self.now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
        builtin_tools.CACHE_DIR = self.root / "data" / "cache"

    def _fmt(self, template: str, **extra: Any) -> str:
        return template.format(
            title=self.title, owner=self.owner, tz=self.tzname,
            now=self.now.strftime("%A %d %B %Y, %H:%M"), weekly=_weekly_note(self.now),
            instructions=self.instructions, **extra,
        )

    @property
    def today(self) -> str:
        return self.now.strftime("%Y-%m-%d")

    async def build(self, only: list[str] | None = None, previous: Edition | None = None,
                    fresh: bool = False) -> Edition:
        """Research and write the edition.

        With `only` + `previous` (today's saved edition), just those sections are re-run and merged
        into the existing paper, then the front page is rewritten over everything. `only` ignores `days:` (so a
        weekly section can be tried any day) but still checks `when:`. `fresh` turns off reuse for this build.
        """
        self.fresh = fresh
        all_sections = [s for s in load_sections(self.store) if s.enabled]
        pages = load_pages(self.store)
        self.page_models = {p["id"]: p["model"] for p in pages if p.get("model")}
        page_ids = [p["id"] for p in pages]
        page_by_id = {p["id"]: p for p in pages}

        if only:
            sections = [s for s in all_sections if s.slug in only]
        else:
            sections = []
            for s in all_sections:
                page = page_by_id[s.page if s.page in page_ids else page_ids[0]]
                if not days_match(s.days, self.now.date()):
                    self._skipped(s, f"runs on {describe_days(s.days)}")
                elif not days_match(page.get("days"), self.now.date()):
                    self._skipped(s, f"page '{page['title']}' is printed on {describe_days(page.get('days'))}")
                else:
                    sections.append(s)
        notes: list[str] = []
        cards: list[Card] = []
        # A full build is a new version of today's paper; re-running sections updates the one already saved.
        merging = bool(only and previous and previous.date == self.today)
        self.version = previous.version if merging and previous else self.store.next_edition_version(self.today)
        self.edition_id = edition_id(self.today, self.version)
        if merging and previous:
            rerun = {s.slug for s in sections}
            titles = {s.title for s in sections}
            cards = [c for c in previous.cards if c.kind != "lead" and c.origin not in rerun
                     and not (not c.origin and c.section in titles)]
            notes = [n for n in previous.notes if not any(f"'{t}'" in n or n.startswith(f"{t}:") for t in titles)
                     and "MCP server" not in n]

        self.generators = available_generators(self.root)
        new_cards: list[Card] = []
        async with MCPHub(self.cfg.get("mcp_servers"), log=self.log) as hub, new_http() as http:
            self.hub, self.http = hub, http
            self.images = ImageStore(self.root / "data" / "cache" / "img", self.root / "output" / "editions" / "img", http)
            notes += [f"MCP server '{n}' unavailable: {e}" for n, e in hub.errors.items()]
            sem = asyncio.Semaphore(self.concurrency)
            cx = self._condition_context(all_sections)

            async def run(section: Section) -> list[Card]:
                if section.when:
                    try:
                        ok, reason = await evaluate(section.when, cx)
                    except Exception as e:  # noqa: BLE001
                        ok, reason = False, f"condition error: {e}"
                    if not ok:
                        self._skipped(section, reason)
                        return []
                    self.log(f"[{section.slug}] runs: {reason}")
                rec: dict[str, Any] = {"kind": "generator" if section.generator else "agent"}
                if section.generator:  # no LLM: don't hold an agent slot
                    t0 = time.monotonic()
                    out = await self._generate(section, notes, rec)
                else:
                    async with sem:
                        t0 = time.monotonic()
                        out = await self._section(section, notes, rec)
                for c in out:
                    c.origin = section.slug
                self._record(section, rec, out, time.monotonic() - t0)
                return out

            for result in await asyncio.gather(*(run(s) for s in sections)):
                new_cards += result

        mark_changes(new_cards, self._previous_cards())
        cards += new_cards
        layout = self._layout(pages_for_day(pages, self.now.date()), all_sections, cards)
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
            date=self.today, title=self.title, headline=headline, dek=dek,
            cards=cards, notes=list(dict.fromkeys(notes)), generated_at=self.now.isoformat(timespec="minutes"),
            layout=layout, version=self.version,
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

    # --- conditions, health, change markers -----------------------------------------------------

    def _condition_context(self, sections: list[Section]) -> ConditionContext:
        weather = next((s for s in sections if s.generator == "weather"), None)
        skip = list((weather.options if weather else {}).get("skip_calendars") or [])
        try:
            itin = itinerary.load(self.root)
        except Exception:  # noqa: BLE001
            itin = {}
        return ConditionContext(now=self.now, itinerary=itin, fetch_events=self._calendar_events,
                                default_skip_calendars=skip)

    async def _calendar_events(self, server: str, calendars: list[str] | None, skip: list[str]) -> list[dict[str, Any]]:
        """Today's events from every calendar on a CalDAV MCP server (for `meeting_today`)."""
        if server in self.hub.errors or server not in self.hub.tools:
            raise RuntimeError(f"server '{server}' not connected")
        start = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        cals = await self.hub.call_json(server, "caldav_list-calendars")
        cals = [c for c in cals if (not calendars or c.get("displayName") in calendars)
                and c.get("displayName") not in skip]
        gate = asyncio.Semaphore(2)  # CalDAV servers time out under parallel load
        failed: list[str] = []

        async def one(c: dict[str, Any]) -> list[dict[str, Any]]:
            args = {"calendarUrl": c["url"], "start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat()}
            async with gate:
                for attempt in (1, 2):
                    try:
                        evs = await self.hub.call_json(server, "caldav_list-events", args)
                        return evs if isinstance(evs, list) else []
                    except Exception as e:  # noqa: BLE001
                        if attempt == 2:
                            failed.append(f"{c.get('displayName')}: {e}")
            return []

        events = [e for evs in await asyncio.gather(*(one(c) for c in cals)) for e in evs]
        if failed and len(failed) == len(cals):
            raise RuntimeError(failed[0])
        for f in failed:
            self.log(f"[conditions] calendar {f}")
        return events

    def _skipped(self, s: Section, reason: str) -> None:
        self.log(f"[{s.slug}] skipped: {reason}")
        self._save_run({"slug": s.slug, "title": s.title, "kind": "generator" if s.generator else "agent",
                        "status": "skipped", "reason": reason})

    def _record(self, s: Section, rec: dict[str, Any], cards: list[Card], seconds: float) -> None:
        rec.setdefault("status", "ok" if cards else "empty")
        if rec["status"] == "empty" and rec.get("tool_errors") and not rec.get("source"):
            rec["source"] = ", ".join(sorted({e["tool"].split(".")[0] for e in rec["tool_errors"]}))
        rec.update(slug=s.slug, title=s.title, cards=len(cards), duration=round(seconds, 2))
        if seconds > SLOW_SECONDS:
            self.log(f"[{s.slug}] slow: {seconds:.0f}s")
        self._save_run(rec)

    def _save_run(self, rec: dict[str, Any]) -> None:
        try:
            self.store.add_section_run({"build_id": self.build_id, "date": self.today, **rec})
        except Exception as e:  # noqa: BLE001 - health bookkeeping never breaks the paper
            self.log(f"[{rec.get('slug')}] could not record run: {e}")

    def _previous_cards(self) -> list[Card] | None:
        """Cards of the newest edition before today (None if there is none)."""
        for ed in self.store.list_editions(limit=5):
            if ed.get("date", "") < self.today:
                return Edition.from_dict(ed).cards
        return None

    # --- generators (no LLM) ------------------------------------------------------------------

    async def _generate(self, s: Section, notes: list[str], rec: dict[str, Any]) -> list[Card]:
        mod = self.generators.get(s.generator or "")
        if not mod:
            notes.append(f"{s.title}: unknown generator '{s.generator}' (available: {', '.join(sorted(self.generators))})")
            rec.update(status="failed", reason=f"unknown generator '{s.generator}'", source=f"generator:{s.generator}")
            return []
        self.log(f"[{s.slug}] running generator '{s.generator}' (no AI)…")
        ctx = GeneratorContext(
            section=s.title, options={**getattr(mod, "DEFAULT_OPTIONS", {}), **s.options}, now=self.now,
            hub=self.hub, http=self.http, images=self.images,
            state=GeneratorState(self.store, f"section.{s.slug}"),
            cache_dir=self.root / "data" / "cache", project_root=self.root, log=self.log,
            edition=getattr(self, "edition_id", self.today), cfg=self.cfg,
        )
        try:
            cards = await mod.build(ctx)
            notes += ctx.notes
            if ctx.notes:
                rec["tool_errors"] = [{"tool": f"generator:{s.generator}", "error": n[:300]} for n in ctx.notes]
            self.log(f"[{s.slug}] done: {len(cards)} cards")
            return cards
        except Exception as e:  # noqa: BLE001
            notes.append(f"{s.title}: generator failed: {type(e).__name__}: {e}")
            self.log(f"[{s.slug}] FAILED: {e}")
            rec.update(status="failed", reason=f"{type(e).__name__}: {e}"[:500], source=f"generator:{s.generator}")
            return []

    # --- agents ---------------------------------------------------------------------------------

    async def _section(self, s: Section, notes: list[str], rec: dict[str, Any]) -> list[Card]:
        if not self.client:
            notes.append(f"Skipped '{s.title}': no AI model configured.")
            rec.update(status="failed", reason="no AI model configured", source="model")
            return []
        tools, missing = self.hub.tools_for(s.servers)
        if s.tools:
            tools = [t for t in tools if tool_matches(t.server, t.tool, s.tools)]
            if not tools:
                notes.append(f"Skipped '{s.title}': no connected tool matches {', '.join(s.tools)}.")
                self.log(f"[{s.slug}] skipped, tool filter matched nothing")
                rec.update(status="failed", reason=f"no connected tool matches {', '.join(s.tools)}",
                           source=", ".join(missing or s.servers or []))
                return []
        if s.servers and missing and len(missing) == len(s.servers):
            notes.append(f"Skipped '{s.title}': none of its servers are connected ({', '.join(missing)}).")
            self.log(f"[{s.slug}] skipped, no servers")
            rec.update(status="failed", reason="; ".join(f"{m}: {self.hub.errors.get(m, 'not connected')}" for m in missing),
                       source=", ".join(missing))
            return []
        model = s.model or self.page_models.get(s.page) or self.reporter_model
        rec["model"] = model
        rec["config_hash"] = config_hash(s.meta, s.prompt, model or "", {
            "instructions": self.instructions, "owner": self.owner, "title": self.title,
            "tools": sorted(t.name for t in tools)})
        if self.reuse and s.reuse_if_unchanged and not self.fresh:
            reused = await self._reuse(s, tools, rec)
            if reused is not None:
                return reused

        self.log(f"[{s.slug}] researching with {len(tools)} tools ({model})…")
        section_instructions = (f"\nInstructions for this section (these win over the general ones):\n{s.instructions}\n"
                                if s.instructions else "")
        messages = [
            {"role": "system", "content": self._fmt(SECTION_SYSTEM, section=s.title, max_cards=s.max_cards,
                                                    max_images=s.max_images, section_instructions=section_instructions)},
            {"role": "user", "content": s.prompt},
        ]
        calls: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        usage: dict[str, int] = {}

        def tool_failed(tool: str, err: str) -> None:
            notes.append(f"{s.title}: {tool} failed: {err[:160]}")
            errors.append({"tool": tool, "error": err[:300]})

        def tool_called(tool: Any, args: dict[str, Any], out: str) -> None:
            calls.append(record(f"{tool.server}.{tool.tool}", args, out, s.reuse_ignore))

        try:
            reply = await run_agent(self.client, model, messages, tools, self.temperature, s.max_steps,
                                    log=lambda m: self.log(f"[{s.slug}]{m}"), on_tool_error=tool_failed,
                                    on_tool_call=tool_called, usage=usage)
            try:
                data = parse_json(reply)
            except Exception:
                messages += [{"role": "assistant", "content": reply},
                             {"role": "user", "content": "That was not valid JSON. Reply with ONLY the JSON object."}]
                data = parse_json(await run_agent(self.client, model, messages, [], self.temperature, 1, usage=usage))
            raw = (data.get("cards") or [])[: s.max_cards]
            cards = [Card.from_dict({**c, "image": ""}, section=s.title) for c in raw]
            await self._attach_images(cards, raw, s.max_images)
            self.log(f"[{s.slug}] done: {len(cards)} cards")
            rec.update(calls=calls, output=[_card_output(c) for c in cards])
            return cards
        except Exception as e:  # noqa: BLE001
            notes.append(f"Section '{s.title}' failed: {type(e).__name__}: {e}")
            self.log(f"[{s.slug}] FAILED: {e}")
            rec.update(status="failed", reason=f"{type(e).__name__}: {e}"[:500], source=f"model:{model}")
            return []
        finally:
            rec["tool_errors"] = errors
            if usage:
                rec.update(prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"))

    async def _reuse(self, s: Section, tools: list[Any], rec: dict[str, Any]) -> list[Card] | None:
        """The last run's cards if the config is the same and replaying its tool calls gives identical results."""
        prev = await asyncio.to_thread(self.store.last_section_run, s.slug)
        if not prev:
            return None
        if prev.get("config_hash") != rec["config_hash"]:
            self.log(f"[{s.slug}] not reused: settings changed since the last run")
            return None
        calls = prev.get("calls") or []
        if prev.get("date") != self.today and dated_args(calls):
            self.log(f"[{s.slug}] not reused: the last run's tool calls were for {prev.get('date')}")
            return None
        by_name = {f"{t.server}.{t.tool}": t for t in tools}

        async def call(name: str, args: dict[str, Any]) -> str | None:
            t = by_name.get(name)
            return None if t is None else await t.call(args)

        self.log(f"[{s.slug}] checking {len(calls)} tool calls from {prev.get('date')} for changes (no AI)…")
        same, reason = await replay(calls, call, s.reuse_ignore)
        if not same:
            self.log(f"[{s.slug}] not reused: {reason}")
            return None
        cards = [Card.from_dict(c, section=s.title) for c in prev.get("output") or []]
        self.log(f"[{s.slug}] reused: {reason}, {len(cards)} cards from {prev.get('date')}")
        rec.update(status="reused", reason=reason, calls=calls, output=prev.get("output") or [])
        return cards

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
            self.client, role="editor",
            model=self.editor_model,
            messages=[{"role": "system", "content": self._fmt(FRONT_SYSTEM)}, {"role": "user", "content": drafts}],
            **({"temperature": self.temperature} if self.temperature is not None else {}),
        )
        return parse_json(resp.choices[0].message.content or "{}")


def _card_output(c: Card) -> dict[str, Any]:
    """A card as stored for reuse (without per-edition fields)."""
    d = asdict(c)
    for k in ("origin", "status", "section"):
        d.pop(k, None)
    return d
