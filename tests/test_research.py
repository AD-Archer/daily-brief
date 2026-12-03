"""The research bot: tasks and leads in the store, the evidence checks on save_lead, and the paper's lead cards."""

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from daily_brief import research
from daily_brief.generators import GeneratorState
from daily_brief.generators import research as research_gen
from daily_brief.store import Store

TZ = ZoneInfo("America/New_York")


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "paper.db")


def run(coro):
    return asyncio.run(coro)


def task(store, **kw):
    tid = store.save_research_task({"title": "Cheap catering", "goal": "Food for 40 teens", "program": "Phantom",
                                    "location": "Burlington, Vermont", "leads_per_run": 2, **kw})
    return store.get_research_task(tid)


PAGE = ("Green Mountain Deli\nhttps://gmdeli.example/catering\n\nWe cater community events and offer 20% off "
        "for nonprofits. Contact Maria Lopez at catering@gmdeli.example or call (802) 555-0142.")


def test_lead_keys():
    assert research.lead_key("Green Mountain Deli", "https://www.gmdeli.example/catering") == "gmdeli.example"
    # A directory listing is keyed by the name, so two places on Yelp stay two leads.
    assert research.lead_key("Green Mountain Deli", "https://www.yelp.com/biz/gm-deli") == "green mountain deli"
    assert research.lead_key("Pho  Hong!", "") == "pho hong"


def test_tasks_in_the_store(store):
    t = task(store, servers=["homeserver"])
    assert t["servers"] == ["homeserver"] and t["enabled"] is True and t["leads_per_run"] == 2
    store.save_research_task({"enabled": False, "title": "Catering"}, t["id"])
    assert store.get_research_task(t["id"])["enabled"] is False
    assert [x["title"] for x in store.list_research_tasks()] == ["Catering"]
    store.finish_research_run(t["id"], "2 new leads.")
    assert store.get_research_task(t["id"])["last_result"] == "2 new leads."
    assert store.delete_research_task(t["id"]) and store.list_research_tasks() == []


def test_save_lead_needs_an_opened_page(store):
    desk = research.LeadDesk(store, task(store), 2)
    desk.saw("builtin.web_search", {"query": "caterers"}, "1. GM Deli\n   https://gmdeli.example/catering")
    out = desk.save({"name": "Green Mountain Deli", "url": "https://gmdeli.example/catering", "why": "Discounts.",
                     "sources": ["https://gmdeli.example/catering"]})
    assert out.startswith("TOOL ERROR") and store.list_research_leads() == []  # a search hit alone isn't enough
    desk.saw("builtin.fetch_page", {"url": "https://gmdeli.example/catering"}, PAGE)
    out = desk.save({"name": "Green Mountain Deli", "url": "https://gmdeli.example/catering", "kind": "caterer",
                     "why": "Caters community events, 20% off for nonprofits.", "contact_name": "Maria Lopez",
                     "email": "catering@gmdeli.example", "phone": "802-555-0142",
                     "next_step": "Email Maria about lunch for 40.", "sources": ["https://gmdeli.example/catering"]})
    assert out.startswith("Saved Green Mountain Deli.") and "Left out" not in out
    [lead] = store.list_research_leads()
    assert (lead["email"], lead["phone"], lead["contact_name"], lead["status"]) == \
        ("catering@gmdeli.example", "802-555-0142", "Maria Lopez", "new")
    assert lead["sources"] == ["https://gmdeli.example/catering"]


def test_contacts_not_on_the_page_are_dropped(store):
    desk = research.LeadDesk(store, task(store), 3)
    desk.saw("builtin.fetch_page", {"url": "https://gmdeli.example/catering"}, PAGE)
    out = desk.save({"name": "Green Mountain Deli", "url": "https://gmdeli.example/catering", "why": "Fits.",
                     "email": "ceo@gmdeli.example", "phone": "802-555-9999", "contact_name": "John Smith",
                     "sources": ["https://gmdeli.example/catering"]})
    assert "Left out" in out and "ceo@gmdeli.example" in out
    [lead] = store.list_research_leads()
    assert lead["email"] == lead["phone"] == lead["contact_name"] == ""


def test_known_leads_are_not_saved_twice_and_the_limit_holds(store):
    t = task(store)
    desk = research.LeadDesk(store, t, 1)
    desk.saw("builtin.fetch_page", {"url": "https://gmdeli.example/catering"}, PAGE)
    lead = {"name": "Green Mountain Deli", "url": "https://gmdeli.example/catering", "why": "Fits.",
            "sources": ["https://gmdeli.example/catering"]}
    assert desk.save(lead).startswith("Saved")
    assert "limit" in desk.save(lead)
    again = research.LeadDesk(store, t, 2)
    again.saw("builtin.fetch_page", {"url": "https://www.gmdeli.example/"}, "Green Mountain Deli home page")
    assert again.save({**lead, "url": "https://www.gmdeli.example/", "sources": ["https://www.gmdeli.example/"]}) \
        .startswith("Already known")
    assert again.duplicates == 1 and "Green Mountain Deli" in again.known()
    # The bot's own tool output is never evidence for a contact.
    again.saw("research.known_leads", {}, "boss@other.example")
    assert again.opened.get("research.known_leads:{}") is None


def test_status_updates_and_csv(store):
    t = task(store)
    lid, _ = store.add_research_lead(t["id"], {"key": "a.example", "name": "A", "why": "w", "url": "https://a.example"})
    assert store.update_research_lead(lid, status="contacted", notes="Emailed Monday")
    assert not store.update_research_lead(lid, name="nope")
    csv = research.leads_csv(store.list_research_leads(), {t["id"]: t["title"]})
    assert "Contacted" in csv and "Emailed Monday" in csv and csv.startswith("task,name")


def test_paper_prints_each_new_lead_once(store):
    t = task(store)
    for k in ("a", "b", "c"):
        store.add_research_lead(t["id"], {"key": k, "name": k.upper(), "why": "Fits.", "next_step": "Call them.",
                                          "email": f"{k}@x.example"})

    class Ctx:
        section = "Leads"
        options = {"max_leads": 2}
        now = datetime(2026, 12, 3, 6, 30, tzinfo=TZ)
        state = GeneratorState(store, "section.33-research-leads")
        edition = "2026-12-03"

    cards = run(research_gen.build(Ctx()))
    assert [c.title for c in cards] == ["A", "B"]
    assert "**Next:** Call them." in cards[0].body and "Email: a@x.example" in cards[0].items
    assert cards[0].items[0] == "For: Cheap catering"
    assert [c.title for c in run(research_gen.build(Ctx()))] == ["A", "B"]  # rebuilding the edition keeps them
    Ctx.edition = "2026-12-03-v2"
    assert [c.title for c in run(research_gen.build(Ctx()))] == ["C"]
    store.update_research_lead(store.list_research_leads()[0]["id"], status="dismissed")
    Ctx.edition = "2026-12-04"
    assert run(research_gen.build(Ctx())) == []


def test_run_research_with_a_scripted_model(store, monkeypatch):
    """The whole run without a network: a fake agent that searches, opens a page and saves a lead."""
    t = task(store)

    async def fake_agent(client, model, messages, tools, temperature, max_steps, log=print, on_tool_call=None,
                         role="reporter", **kw):
        by = {x.tool: x for x in tools}
        assert set(by) >= {"web_search", "fetch_page", "known_leads", "save_lead"}
        assert "Phantom" in messages[0]["content"] and "Burlington, Vermont" in messages[0]["content"]
        on_tool_call(by["fetch_page"], {"url": "https://gmdeli.example/catering"}, PAGE)
        await by["save_lead"].call({"name": "Green Mountain Deli", "url": "https://gmdeli.example/catering",
                                    "why": "Fits.", "sources": ["https://gmdeli.example/catering"]})
        return "Searched Burlington caterers; saved one."

    import daily_brief.agent as agent_mod

    monkeypatch.setattr(agent_mod, "run_agent", fake_agent)
    cfg = {"llm": {"model": "m", "base_url": "http://localhost:1", "api_key": "x"}, "paper": {"owner": "Antonio"}}
    results = run(research.run_research(cfg, store, log=lambda m: None))
    assert results[0]["saved"] == 1 and "saved one" in results[0]["summary"]
    assert store.get_research_task(t["id"])["last_result"].startswith("1 new lead.")
