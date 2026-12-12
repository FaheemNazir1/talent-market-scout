"""The retry loop, offline. adzuna.search is faked with obviously made-up test rows."""
import pytest

import stubs

from scout import adzuna, analysis, broaden, fetch
from scout.broaden import accept_titles
from scout.graph import build_graph
from scout.schemas import RelatedTitles, SkillBatch


class FakeTitles:
    calls = 0

    def invoke(self, prompt):
        FakeTitles.calls += 1
        n = FakeTitles.calls
        return RelatedTitles(titles=[f"Test{n} Analyst", "Sales Manager"])


def fake_search(what, where, country, page=1):
    row = {"id": what, "title": what, "company": {"display_name": "Test Co"},
           "description": what, "redirect_url": f"http://test/{what}"}
    return {"status": 200, "body": {"results": [row]}, "source": "test"}


def fake_page():
    """50 invented Bangalore rows, all different."""
    rows = [{"id": str(i), "title": "Data Analyst", "company": {"display_name": f"Test Co {i}"},
             "description": f"row {i}", "redirect_url": f"http://test/{i}"} for i in range(50)]
    return {"status": 200, "body": {"results": rows}, "source": "test"}


class NoSkills:
    def invoke(self, prompt):
        return SkillBatch(postings=[])


class NoToolCalls:
    def invoke(self, prompt):
        return type("Reply", (), {"tool_calls": []})()


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeTitles.calls = 0
    monkeypatch.setattr(broaden, "get_structured_llm", lambda schema: FakeTitles())
    monkeypatch.setattr(fetch, "get_llm_with_tools", lambda tools: NoToolCalls())
    monkeypatch.setattr(adzuna, "search", fake_search)
    monkeypatch.setattr(adzuna, "has_saved", lambda what, where, country: True)


def run(target):
    graph = build_graph(
        approve_plan=stubs.no_approval,
        parse_request=lambda s: {"is_clear": True, "role": "Data Analyst",
                                 "location": "Pune", "country": "in"},
        plan_search=lambda s: {"search_titles": ["Data Analyst"], "target_count": target,
                               "title_keywords": ["Data Analyst"]})
    return graph.invoke({"user_query": "x"}, {"configurable": {"thread_id": str(target)}})


def test_retry_stops_after_two_and_notes_limited_data():
    state = run(target=30)
    assert state["retry_count"] == 2 and FakeTitles.calls == 2
    assert [p["title"] for p in state["postings"]] == ["Data Analyst", "Test1 Analyst", "Test2 Analyst"]
    assert sum("Limited data" in n for n in state["run_notes"]) == 1


def test_no_retry_when_there_are_enough():
    state = run(target=1)
    assert state.get("retry_count", 0) == 0 and FakeTitles.calls == 0


def test_only_the_same_job_family_is_accepted():
    proposed = ["BI Analyst", "data analyst", "Data Engineer", "Sales Manager", "Reporting Analysts", "MIS Analyst"]
    assert accept_titles("Data Analyst", proposed, ["Data Analyst"]) == ["BI Analyst", "Reporting Analysts"]
    assert accept_titles("Software Engineer", ["Software Developer"], []) == ["Software Developer"]


class TwoTitles:
    def invoke(self, prompt):
        return RelatedTitles(titles=["BI Analyst", "Reporting Analyst"])


def test_retry_adds_only_as_many_titles_as_the_cap_allows(monkeypatch):
    monkeypatch.setattr(broaden, "get_structured_llm", lambda schema: TwoTitles())
    state = {"role": "Data Analyst", "location": "Pune", "country": "in",
             "search_titles": ["Data Analyst"]}
    monkeypatch.setattr(adzuna, "_run_calls", 5)        # one call left
    assert broaden.broaden_search(state)["search_titles"] == ["Data Analyst", "BI Analyst"]


def test_cap_reached_ends_the_loop_with_a_note(monkeypatch):
    monkeypatch.setattr(adzuna, "search", lambda what, where, country, page=1: fake_page())
    monkeypatch.setattr(fetch, "get_llm_with_tools", lambda tools: NoToolCalls())
    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: NoSkills())
    monkeypatch.setattr(adzuna, "_run_calls", adzuna.RUN_LIMIT)
    graph = build_graph(
        approve_plan=stubs.no_approval,
        parse_request=lambda s: {"is_clear": True, "role": "Data Analyst",
                                 "location": "Bangalore", "country": "in"},
        plan_search=lambda s: {"search_titles": ["Data Analyst"], "target_count": 500,
                               "title_keywords": ["Data Analyst"]})
    state = graph.invoke({"user_query": "x"}, {"configurable": {"thread_id": "cap"}})
    assert state.get("retry_count", 0) == 0 and len(state["postings"]) == 50
    assert any("run cap of 6" in n for n in state["run_notes"])
