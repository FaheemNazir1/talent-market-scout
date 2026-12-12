import pytest
from langgraph.types import Command

import stubs
from scout import adzuna, fetch
from scout.graph import build_graph

NODES = dict(parse_request=stubs.parse_request, clarify=stubs.clarify,
             merge_answers=stubs.merge_answers, plan_search=stubs.plan_search)


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    monkeypatch.setattr(fetch, "get_llm_with_tools",
                        lambda tools: stubs.FakeToolModel(["Data Analyst", "Engineer"]))


def run(query, thread):
    graph = build_graph(**NODES)
    config = {"configurable": {"thread_id": thread}}
    return graph, config, graph.invoke({"user_query": query}, config)


def test_clear_request_skips_the_pause():
    before = adzuna.calls_remaining()
    graph, config, paused = run("Data Analyst, Bangalore", "clear")
    assert paused["__interrupt__"][0].value["type"] == "approve_plan"     # no questions asked
    state = graph.invoke(Command(resume="ok"), config)
    assert "__interrupt__" not in state
    assert state["country"] == "in"
    assert state["postings"] and not state["errors"]
    assert adzuna.calls_remaining() == before


def test_ambiguous_request_pauses_then_resumes_on_same_thread():
    graph, config, paused = run("Engineer, Texas", "ambiguous")
    assert paused["__interrupt__"][0].value["questions"]
    assert graph.get_state(config).next == ("clarify",)
    assert "raw_postings" not in paused or paused["raw_postings"] == []

    approval = graph.invoke(Command(resume={"q": "any engineer, whole state"}), config)
    assert approval["__interrupt__"][0].value["type"] == "approve_plan"
    state = graph.invoke(Command(resume="ok"), config)          # same thread_id both times
    assert (state["country"], state["currency"]) == ("us", "USD")
    assert state["clarify_rounds"] == 1
    assert state["postings"] and not state["errors"]
