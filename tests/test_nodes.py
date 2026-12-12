"""Offline tests for nodes.py: the model is faked, only the Python rules are tested."""
from langgraph.graph import END

from scout import nodes
from scout.routing import route_after_merge
from scout.schemas import JobSearchRequest, SearchPlan


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply

    def invoke(self, prompt):
        return self.reply


def fake(monkeypatch, reply):
    monkeypatch.setattr(nodes, "get_structured_llm", lambda schema: FakeLLM(reply))


def test_last_round_never_leaves_fields_empty(monkeypatch):
    fake(monkeypatch, JobSearchRequest(is_clear=False, questions=["Which role?"]))
    out = nodes.merge_answers({"user_query": "help", "role": "Engineer", "country": "in",
                               "clarify_rounds": 2,
                               "answers": {"Which role?": "not sure"}})
    assert out["role"] and out["location"] and out["country"]
    assert out["currency"] == "INR" and out["questions"] == []
    assert any("Assumption" in n for n in out["run_notes"])
    assert "user_query" not in out


def test_unsupported_country_does_not_keep_the_old_one(monkeypatch):
    fake(monkeypatch, JobSearchRequest(role="Engineer", location="Berlin",
                                       country="de", is_clear=True))
    out = nodes.merge_answers({"country": "us", "clarify_rounds": 1, "answers": {"q": "Berlin"}})
    assert out["country"] is None and not out["is_clear"]


def test_plan_limits_titles_and_target(monkeypatch):
    fake(monkeypatch, SearchPlan(search_titles=["data analyst", "BI Analyst", "bi analyst",
                                                "Reporting Analyst", "MIS Analyst"],
                                 ))
    out = nodes.plan_search({"role": "Data Analyst", "location": "Bangalore"})
    assert out["search_titles"] == ["Data Analyst", "BI Analyst", "Reporting Analyst"]
    assert out["target_count"] == 30
    assert set(out["search_titles"]) <= set(out["title_keywords"])


def test_unsupported_country_stops_after_last_round(monkeypatch):
    fake(monkeypatch, JobSearchRequest(role="Data Analyst", location="Berlin",
                                       country="de", is_clear=True))
    state = {"clarify_rounds": 2, "answers": {"q": "Berlin"}}
    out = nodes.merge_answers(state)
    assert "not supported" in out["stop_reason"] and "India (in)" in out["stop_reason"]
    assert route_after_merge({**state, **out}) == END


def test_generic_role_is_never_clear(monkeypatch):
    for role in ["Engineer", "developer", "Analysts", "Manager"]:
        fake(monkeypatch, JobSearchRequest(role=role, location="Pune", country="in", is_clear=True))
        out = nodes.parse_request({"user_query": f"{role}, Pune"})
        assert not out["is_clear"] and out["questions"]
    assert not nodes.is_generic("Data Analyst")


def test_plan_is_reused_for_the_same_request(monkeypatch):
    state = {"role": "Data Analyst", "location": "Bangalore", "country": "in"}
    fake(monkeypatch, SearchPlan(search_titles=["BI Analyst"]))
    first = nodes.plan_search(state)
    fake(monkeypatch, SearchPlan(search_titles=["Something Else"]))
    assert nodes.plan_search(state) == first


def test_no_role_stops_after_last_round(monkeypatch):
    fake(monkeypatch, JobSearchRequest(location="Pune", country="in"))
    state = {"clarify_rounds": 2, "answers": {"q": "not sure"}}
    out = nodes.merge_answers(state)
    assert "No job role identified" in out["stop_reason"]
    assert route_after_merge({**state, **out}) == END


def test_field_words_are_dropped_from_keywords(monkeypatch):
    fake(monkeypatch, SearchPlan(search_titles=[], title_keywords=["Engineering", "engineer"]))
    out = nodes.plan_search({"role": "Engineer", "location": "Texas", "country": "us"})
    assert out["title_keywords"] == ["engineer", "Engineer"]
