"""The research bot: standing tasks ("cheap catering for Phantom in Burlington", "companies that sponsor teen
hackathons") that an agent works on overnight, saving real leads to a list you work through.

Each run gives the agent web search, page reading and any MCP servers the task names, plus two tools of its own:
`known_leads` (what was found before, so nothing is found twice) and `save_lead`. A lead is only saved when the agent
opened a page about it in this run, and an email or phone number is only kept when it appears on a page it opened:
the bot can't invent an organization or a contact. Leads are deduplicated per task by the organization's website
(or its name, for leads found on directories like Yelp).

The `research` job runs every enabled task (nightly by default; any schedule works, e.g. "every 3 hours"), and the
`research` generator prints the new leads in the paper with a next step for each.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import urlparse

from .mcp_hub import MCPHub, Tool
from .store import Store

STATUSES = {
    "new": "New",
    "saved": "Worth a try",
    "contacted": "Contacted",
    "replied": "Replied",
    "won": "Yes!",
    "declined": "Said no",
    "dismissed": "Not useful",
}

# Sites that list many organizations: a lead found there is keyed by its name, not the site.
DIRECTORIES = {
    "yelp.com", "facebook.com", "instagram.com", "linkedin.com", "google.com", "maps.google.com", "x.com",
    "twitter.com", "tripadvisor.com", "eventbrite.com", "peerspace.com", "yellowpages.com", "bbb.org",
    "guidestar.org", "candid.org", "causeiq.com", "propublica.org", "wikipedia.org", "reddit.com", "nextdoor.com",
    "thumbtack.com", "ezcater.com", "doordash.com", "grubhub.com", "ubereats.com", "giving.sidekick.com",
}

DEFAULT_TOOLS = {"web_search", "fetch_page"}  # from the builtin server, unless the task names servers

SYSTEM = """You are a research assistant for {owner}, who runs {program} at Hack Club, a nonprofit that helps
teenagers learn to code and run hackathons and other programs.

Task: {title}
What they need: {goal}
Where: {location}

Find up to {n} NEW real organizations, businesses or people that could help. Work like this:
1. Call known_leads first and never save any of those again.
2. Search the web, then open promising pages with fetch_page to confirm the organization exists, fits the need, and
   how to reach it (look for contact, partnership, sponsorship, donation or events pages).
3. Call save_lead for each good one, listing the pages you opened as sources. Use only contact details (email,
   phone, a named person) that appear on a page you opened; leave them out otherwise. A contact form is fine as the url.
4. Give each a next_step: one concrete action {owner} can take, e.g. "Email events@example.org asking whether they
   donate lunch for 40 teens at Phantom on 3 Feb; mention Hack Club is a 501(c)(3)."
Prefer organizations that actually do this (donate to youth programs, sponsor hackathons, discount for nonprofits,
host community events), local ones when a place is given, and specific people over generic inboxes.
Never invent organizations, people, prices or contact details.
{instructions}
When you have saved {n} leads, or there is nothing good left to find, reply with a short paragraph: what you searched,
what you saved, and what to try next time."""


# --- leads ------------------------------------------------------------------------------------------------------


def host(url: str) -> str:
    h = (urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
    return h.removeprefix("www.")


def lead_key(name: str, url: str) -> str:
    """How a lead is recognised again: its website, or its name when the url is a directory listing."""
    h = host(url) if url else ""
    if h and not any(h == d or h.endswith("." + d) for d in DIRECTORIES):
        return h
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


class LeadDesk:
    """The research tools one run gives the agent, and what it saw (pages opened, search results) to check against."""

    def __init__(self, store: Store, task: dict[str, Any], n: int):
        self.store, self.task, self.n = store, task, n
        self.opened: dict[str, str] = {}  # url -> text the agent read
        self.searched: set[str] = set()  # urls that appeared in search results
        self.saved: list[dict[str, Any]] = []
        self.duplicates = 0
        self.rejected: list[str] = []

    def saw(self, tool: str, args: dict[str, Any], out: str) -> None:
        if tool.startswith("research."):  # its own tools are not evidence
            return
        if tool.endswith("fetch_page") and args.get("url") and not out.startswith(("TOOL ERROR", "No readable")):
            self.opened[str(args["url"])] = out
            final = out.split("\n", 2)[:2]  # fetch_page puts the final URL on its first or second line
            for line in final:
                if line.startswith("http"):
                    self.opened[line.strip()] = out
        elif tool.endswith("web_search"):
            self.searched.update(re.findall(r"https?://\S+", out))
        else:  # other MCP tools (a search API, email…): their text counts as read too
            self.opened[f"{tool}:{json.dumps(args, sort_keys=True)[:200]}"] = out

    def known(self) -> str:
        leads = self.store.list_research_leads(self.task["id"], limit=400)
        if not leads:
            return "Nothing found yet for this task."
        return "Already found (do not save these again):\n" + "\n".join(
            f"- {x['name']} ({host(x['url']) or 'no site'}) [{STATUSES.get(x['status'], x['status'])}]" for x in leads)

    def save(self, args: dict[str, Any]) -> str:
        if len(self.saved) >= self.n:
            return f"You have saved {self.n} leads, the limit for this run. Stop and write your summary."
        name = str(args.get("name") or "").strip()
        url = str(args.get("url") or "").strip()
        why = str(args.get("why") or "").strip()
        if not name or not why:
            return "TOOL ERROR: name and why are required."
        sources = [str(s).strip() for s in (args.get("sources") or []) if str(s).strip()]
        if url and url not in sources:
            sources.insert(0, url)
        read = [s for s in sources if s in self.opened or any(s.rstrip("/") == u.rstrip("/") for u in self.opened)]
        if not read:
            self.rejected.append(name)
            return ("TOOL ERROR: not saved. Open the organization's own page (or a page about it) with fetch_page "
                    "first, then save it with that URL in sources.")
        text = "\n".join(self.opened.get(s, "") for s in read) + "\n" + "\n".join(
            v for k, v in self.opened.items() if not k.startswith("http"))
        dropped = []
        email = str(args.get("email") or "").strip()
        if email and email.lower() not in text.lower():
            dropped.append(f"email {email}")
            email = ""
        phone = str(args.get("phone") or "").strip()
        if phone and (len(_digits(phone)) < 7 or _digits(phone)[-7:] not in _digits(text)):
            dropped.append(f"phone {phone}")
            phone = ""
        contact = str(args.get("contact_name") or "").strip()
        if contact and contact.split()[-1].lower() not in text.lower():
            dropped.append(f"contact {contact}")
            contact = ""
        lead = {"key": lead_key(name, url or read[0]), "name": name, "kind": str(args.get("kind") or ""),
                "url": url or read[0], "location": str(args.get("location") or ""), "contact_name": contact,
                "email": email, "phone": phone, "why": why, "next_step": str(args.get("next_step") or ""),
                "sources": read}
        lead_id, created = self.store.add_research_lead(self.task["id"], lead)
        if not created:
            self.duplicates += 1
            return f"Already known ({name}); not saved again. Find a different one."
        self.saved.append({**lead, "id": lead_id})
        note = f" Left out (not on the pages you opened): {', '.join(dropped)}." if dropped else ""
        left = self.n - len(self.saved)
        return f"Saved {name}.{note} " + (f"{left} more to find." if left else "That's enough: write your summary.")

    def tools(self) -> list[Tool]:
        async def known(_args: dict[str, Any]) -> str:
            return self.known()

        async def save(args: dict[str, Any]) -> str:
            return self.save(args)

        return [
            Tool(name="research__known_leads", server="research", tool="known_leads",
                 description="Every lead already found for this task. Check it before saving anything.",
                 parameters={"type": "object", "properties": {}}, call=known),
            Tool(name="research__save_lead", server="research", tool="save_lead",
                 description="Save one real lead you confirmed by opening a page about it with fetch_page.",
                 parameters={"type": "object", "properties": {
                     "name": {"type": "string", "description": "The organization, business or person"},
                     "kind": {"type": "string", "description": "e.g. caterer, venue, sponsor, foundation, donor"},
                     "url": {"type": "string", "description": "Their website or the best page to reach them"},
                     "location": {"type": "string"},
                     "contact_name": {"type": "string", "description": "A named person, only if on a page you opened"},
                     "email": {"type": "string", "description": "Only if it appears on a page you opened"},
                     "phone": {"type": "string", "description": "Only if it appears on a page you opened"},
                     "why": {"type": "string", "description": "Why they fit, with the evidence (one or two sentences)"},
                     "next_step": {"type": "string", "description": "One concrete action for the reader"},
                     "sources": {"type": "array", "items": {"type": "string"},
                                 "description": "URLs of the pages you opened that show this"},
                 }, "required": ["name", "why", "sources"]}, call=save),
        ]


# --- running tasks ----------------------------------------------------------------------------------------------


def _tools_for(hub: MCPHub, task: dict[str, Any]) -> list[Tool]:
    servers = task.get("servers") or []
    tools, _ = hub.tools_for(["builtin", *[s for s in servers if s != "builtin"]])
    return [t for t in tools if t.server != "builtin" or t.tool in DEFAULT_TOOLS]


async def run_task(cfg: dict[str, Any], store: Store, task: dict[str, Any], hub: MCPHub,
                   log: Callable[[str], None] = print) -> dict[str, Any]:
    """One task's research run. Returns {"task", "saved", "duplicates", "rejected", "summary"}."""
    from openai import AsyncOpenAI

    from .agent import run_agent
    from .config import role_model

    model = role_model(cfg, "researcher")
    if not model:
        raise RuntimeError("No AI model configured (llm.model or llm.roles.researcher).")
    llm = cfg.get("llm") or {}
    client = AsyncOpenAI(base_url=llm.get("base_url") or None, api_key=llm.get("api_key") or "none", timeout=120)
    n = max(1, int(task.get("leads_per_run") or 5))
    desk = LeadDesk(store, task, n)
    paper = cfg.get("paper") or {}
    owner = paper.get("owner") or "the reader"
    system = SYSTEM.format(owner=owner, program=task.get("program") or "their programs", title=task["title"],
                           goal=task.get("goal") or task["title"], location=task.get("location") or "anywhere",
                           n=n, instructions=(f"\nStanding instructions: {llm['instructions'].strip()}"
                                              if llm.get("instructions") else ""))
    tools = _tools_for(hub, task) + desk.tools()
    log(f"[research {task['id']}] {task['title']}: up to {n} leads, {len(tools)} tools ({model})")
    reply = await run_agent(
        client, model, [{"role": "system", "content": system},
                        {"role": "user", "content": f"Start on: {task['title']}"}],
        tools, llm.get("temperature"), int(task.get("max_steps") or 30),
        log=lambda m: log(f"[research {task['id']}]{m}"),
        on_tool_call=lambda t, args, out: desk.saw(f"{t.server}.{t.tool}", args, out), role="researcher")
    summary = re.sub(r"\*\*|__|^#+\s*", "", (reply or "").strip(), flags=re.M)  # plain text for the task list
    result = {"task": task["id"], "title": task["title"], "saved": len(desk.saved), "duplicates": desk.duplicates,
              "rejected": len(desk.rejected), "summary": summary[:800]}
    store.finish_research_run(task["id"], f"{len(desk.saved)} new lead{'' if len(desk.saved) == 1 else 's'}. {summary[:600]}")
    log(f"[research {task['id']}] saved {len(desk.saved)}, {desk.duplicates} already known, "
        f"{len(desk.rejected)} not confirmed")
    return result


async def run_research(cfg: dict[str, Any], store: Store, log: Callable[[str], None] = print,
                       task_ids: list[int] | None = None) -> list[dict[str, Any]]:
    """Run every enabled task (or the given ones, enabled or not), one after another."""
    tasks = [t for t in store.list_research_tasks() if (t["id"] in task_ids if task_ids else t["enabled"])]
    if not tasks:
        log("No research tasks to run.")
        return []
    servers = sorted({s for t in tasks for s in t.get("servers") or [] if s != "builtin"})
    specs = {n: (cfg.get("mcp_servers") or {}).get(n, {}) for n in servers}
    results = []
    async with MCPHub(specs, log=log) as hub:
        for name, err in hub.errors.items():
            log(f"server {name} unavailable: {err}")
        for t in tasks:
            try:
                results.append(await run_task(cfg, store, t, hub, log))
            except Exception as e:  # noqa: BLE001 - one task failing never stops the others
                log(f"[research {t['id']}] FAILED: {type(e).__name__}: {e}")
                store.finish_research_run(t["id"], f"Failed: {type(e).__name__}: {e}")
                results.append({"task": t["id"], "title": t["title"], "error": f"{type(e).__name__}: {e}"})
    return results


def leads_csv(leads: list[dict[str, Any]], tasks: dict[int, str]) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["task", "name", "kind", "status", "url", "contact", "email", "phone", "location", "why",
                "next step", "notes", "found"])
    for x in leads:
        w.writerow([tasks.get(x["task_id"], ""), x["name"], x["kind"], STATUSES.get(x["status"], x["status"]),
                    x["url"], x["contact_name"], x["email"], x["phone"], x["location"], x["why"], x["next_step"],
                    x["notes"], x["found_at"][:10]])
    return buf.getvalue()
