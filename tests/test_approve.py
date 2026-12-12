"""The second pause: approving the search titles. Made-up data, no network."""
import pytest
from langchain_core.messages import AIMessage
from langgraph.types import Command

import stubs
from scout import adzuna, broaden, fetch, plan_cache
from scout.approve import clean_titles
from scout.graph import build_graph
from scout.schemas import RelatedTitles

ROLE = "Data Analyst"
PLANNED = ["Data Analyst", "BI Analyst", "MIS Analyst"]


# ---------- cleaning the reply ----------

@pytest.mark.parametrize("reply", ["ok", " OK ", "", "   ", [], None])
def test_approve_or_empty_reply_keeps_the_titles(reply):
    assert clean_titles(reply, ROLE, PLANNED) == PLANNED


def test_a_list_or_text_replaces_the_titles():
    assert clean_titles(["Reporting Analyst"], ROLE, PLANNED) == [ROLE, "Reporting Analyst"]
    assert clean_titles("Data Analyst, Reporting Analyst\nBI Analyst", ROLE, PLANNED) == [
        ROLE, "Reporting Analyst", "BI Analyst"]


def test_the_role_stays_first_and_three_is_the_maximum():
    assert clean_titles("A Analyst, B Analyst, data analyst, C Analyst", ROLE, PLANNED) == [
        ROLE, "A Analyst", "B Analyst"]


def test_duplicates_and_blanks_are_dropped():
    assert clean_titles("  BI   Analyst ,bi analyst,, ,BI Analyst", ROLE, PLANNED) == [ROLE, "BI Analyst"]


def test_odd_titles_are_dropped():
    too_long = "x" * 61
    assert clean_titles([too_long, "!!!", "—", "x" * 60], ROLE, PLANNED) == [ROLE, "x" * 60]
    assert clean_titles([too_long, "???"], ROLE, PLANNED) == PLANNED        # nothing usable left


# ---------- the pause inside the real graph ----------

@pytest.fixture
def searched(monkeypatch, tmp_path):
    """Fake Adzuna and a fake model that calls only the first title. Returns the searches made."""
    made = []

    def fake_search(what, where, country, page=1):
        made.append(what)
        row = {"id": what, "title": what, "company": {"display_name": "Made Up Co"},
               "description": what, "redirect_url": f"https://example.invalid/{len(made)}"}
        return {"status": 200, "headers": {}, "body": {"results": [row]}, "source": "test"}

    class FirstTitleOnly:
        def invoke(self, prompt):
            calls = [{"name": "search_jobs", "args": {"what": w}, "id": w}
                     for w in (ROLE, "Chef")]                # leaves titles out, adds one
            return AIMessage(content="", tool_calls=calls)

    monkeypatch.setattr(adzuna, "search", fake_search)
    monkeypatch.setattr(adzuna, "COUNTER_FILE", tmp_path / "calls.json")
    monkeypatch.setattr(fetch, "get_llm_with_tools", lambda tools: FirstTitleOnly())
    return made


def start(thread, live, monkeypatch, titles=PLANNED, target=1):
    monkeypatch.setenv("ADZUNA_MODE", "live" if live else "replay")
    monkeypatch.setattr(adzuna, "has_saved", lambda what, where, country: True)
    graph = build_graph(
        parse_request=lambda s: {"is_clear": True, "role": ROLE, "location": "Pune",
                                 "country": "in", "currency": "INR"},
        plan_search=lambda s: {"search_titles": list(titles), "title_keywords": list(titles),
                               "target_count": target})
    config = {"configurable": {"thread_id": thread}}
    return graph, config, graph.invoke({"user_query": "x"}, config)


def test_pause_then_resume_on_the_same_thread(searched, monkeypatch):
    graph, config, paused = start("pause", True, monkeypatch)
    pause = paused["__interrupt__"][0].value
    assert (pause["type"], pause["titles"], pause["allow_edit"]) == ("approve_plan", PLANNED, True)
    assert graph.get_state(config).next == ("approve_plan",)
    assert searched == []                                    # nothing before the approval

    state = graph.invoke(Command(resume="ok"), config)
    assert "__interrupt__" not in state and state["brief"]
    assert "Plan: the search titles were approved" in state["markdown"]


def test_every_approved_title_is_searched_and_no_other(searched, monkeypatch):
    graph, config, _ = start("all", True, monkeypatch)
    state = graph.invoke(Command(resume="ok"), config)
    assert searched == PLANNED                               # the model asked for one, plus "Chef"
    assert any("left out" in n for n in state["run_notes"])
    assert any("not approved" in n for n in state["run_notes"])


def test_an_edit_replaces_titles_and_keywords(searched, monkeypatch):
    graph, config, _ = start("edit", True, monkeypatch)
    state = graph.invoke(Command(resume="Reporting Analyst"), config)
    wanted = [ROLE, "Reporting Analyst"]
    assert searched == wanted
    assert state["search_titles"] == wanted and state["title_keywords"] == wanted
    assert [p["title"] for p in state["postings"]] == wanted     # the new title is not filtered out
    assert any("edited" in n for n in state["brief"]["run_notes"]["assumptions"])


def test_an_empty_reply_keeps_the_titles(searched, monkeypatch):
    graph, config, _ = start("empty", True, monkeypatch)
    graph.invoke(Command(resume=""), config)
    assert searched == PLANNED


def test_saved_mode_ignores_an_edit(searched, monkeypatch):
    graph, config, paused = start("saved", False, monkeypatch)
    assert paused["__interrupt__"][0].value["allow_edit"] is False
    state = graph.invoke(Command(resume="Chef, Pilot"), config)
    assert searched == PLANNED and state["search_titles"] == PLANNED
    assert not any("edited" in n for n in state["run_notes"])


@pytest.mark.parametrize("reply, cached", [("ok", True), ("Reporting Analyst", False)])
def test_retry_titles_after_an_edit_are_not_cached(searched, monkeypatch, reply, cached):
    class Related:
        def invoke(self, prompt):
            return RelatedTitles(titles=["Sales Analyst"])

    monkeypatch.setattr(broaden, "get_structured_llm", lambda schema: Related())
    graph, config, _ = start(f"retry-{cached}", True, monkeypatch, titles=[ROLE], target=99)
    state = graph.invoke(Command(resume=reply), config)

    assert "__interrupt__" not in state and "Sales Analyst" in searched     # not approved again
    assert "were not sent for approval" in state["markdown"]
    assert (plan_cache.load(f"{ROLE} retry1", "Pune", "in") is not None) == cached
