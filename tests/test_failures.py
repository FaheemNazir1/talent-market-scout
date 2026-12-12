"""Failure handling with fakes. No network, no real model, no real call counter."""
import pytest
import requests
from langchain_core.runnables import RunnableLambda

from scout import adzuna, analysis, brief, broaden, fetch, llm, nodes
from scout.graph import build_graph
import stubs
from scout.schemas import JobSearchRequest, SearchPlan


class Reply:
    def __init__(self, status, body=None):
        self.status_code, self.headers, self._body = status, {}, body

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def job(title):
    return {"id": title, "title": title, "company": {"display_name": "Test Co"},
            "description": "SQL", "redirect_url": f"http://test/{title}?utm_source=testid"}


@pytest.fixture
def live(monkeypatch, tmp_path):
    """Live mode with a fake requests.get. replies = list used in order, last one repeats."""
    sent, waits = [], []
    monkeypatch.setenv("ADZUNA_MODE", "live")
    monkeypatch.setenv("ADZUNA_APP_ID", "testid")
    monkeypatch.setenv("ADZUNA_APP_KEY", "secretkey")
    monkeypatch.setattr(adzuna, "COUNTER_FILE", tmp_path / "calls.json")
    monkeypatch.setattr(adzuna, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(adzuna.time, "sleep", waits.append)

    def use(*replies):
        def fake_get(url, params, timeout):
            reply = replies[min(len(sent), len(replies) - 1)]
            sent.append(params["what"])
            if isinstance(reply, Exception):
                raise reply
            return reply

        monkeypatch.setattr(requests, "get", fake_get)
        return sent, waits

    return use


OK = Reply(200, {"results": [job("Data Analyst")], "count": 1})


@pytest.mark.parametrize("failure", [requests.Timeout(), Reply(429), Reply(500), Reply(503)])
def test_transient_errors_are_retried_with_backoff(live, failure):
    sent, waits = live(failure, failure, OK)
    assert adzuna.search("Data Analyst", "Pune", "in")["status"] == 200
    assert len(sent) == 3 and waits == [1, 2]
    assert adzuna.RUN_LIMIT - adzuna.calls_left_in_run() == 3      # every attempt is counted


def test_gives_up_after_two_retries(live):
    sent, waits = live(Reply(500))
    with pytest.raises(adzuna.AdzunaError, match="after 2 retries"):
        adzuna.search("Data Analyst", "Pune", "in")
    assert len(sent) == 3 and waits == [1, 2]


def test_retries_stop_at_the_run_cap(live, monkeypatch):
    sent, _ = live(Reply(429))
    monkeypatch.setattr(adzuna, "_run_calls", 4)                   # two calls left
    with pytest.raises(adzuna.BudgetExceeded):
        adzuna.search("Data Analyst", "Pune", "in")
    assert len(sent) == 2


@pytest.mark.parametrize("failure", [Reply(400), Reply(200), requests.ConnectionError("url?app_key=secretkey")])
def test_other_errors_are_not_retried_cached_or_leaked(live, failure):
    sent, _ = live(failure)
    with pytest.raises(adzuna.AdzunaError) as error:
        adzuna.search("Data Analyst", "Pune", "in")
    assert len(sent) == 1 and "secretkey" not in str(error.value)
    assert not adzuna.CACHE_DIR.exists()


def test_app_id_is_not_saved_in_the_cache(live):
    live(OK)
    adzuna.search("Data Analyst", "Pune", "in")
    assert "testid" not in next(adzuna.CACHE_DIR.glob("*.json")).read_text()


def run(monkeypatch, titles):
    """The real graph from fetch onwards, with a fixed request and plan."""
    monkeypatch.setattr(fetch, "get_llm_with_tools", lambda tools: RunnableLambda(broken))
    graph = build_graph(
        approve_plan=stubs.no_approval,
        parse_request=lambda s: {"is_clear": True, "role": "Data Analyst", "location": "Pune",
                                 "country": "in", "currency": "INR"},
        plan_search=lambda s: {"search_titles": titles, "title_keywords": titles, "target_count": 1})
    return graph.invoke({"user_query": "x"}, {"configurable": {"thread_id": "f"}})


def broken(_):
    raise ConnectionError("model is down")


@pytest.mark.parametrize("status", [401, 403])
def test_bad_keys_stop_the_run_with_a_clear_message(live, monkeypatch, status):
    sent, _ = live(Reply(status))
    state = run(monkeypatch, ["Data Analyst", "BI Analyst"])
    assert len(sent) == 1                                           # no retry, no second search
    assert "Configuration error" in state["stop_reason"] and "ADZUNA_APP_KEY" in state["stop_reason"]
    assert "brief" not in state and "postings" not in state


def test_one_failed_search_does_not_stop_the_run(live, monkeypatch):
    live(Reply(400), OK)
    state = run(monkeypatch, ["BI Analyst", "Data Analyst"])
    assert [p["title"] for p in state["postings"]] == ["Data Analyst"]
    assert any("HTTP 400" in e for e in state["errors"])
    assert any("HTTP 400" in w for w in state["brief"]["run_notes"]["warnings"])


def test_every_search_failing_gives_an_empty_brief_not_invented_data(live, monkeypatch):
    live(Reply(400))
    state = run(monkeypatch, ["Data Analyst"])
    assert state["postings"] == [] and "No postings were retrieved." in state["markdown"]
    assert state["brief"]["recommendations"]["salary_band"] is None
    assert state["brief"]["recommendations"]["lead_skills"] == []


# ---------- the model is down ----------

@pytest.fixture
def both_models_down(monkeypatch):
    """Fake the models themselves, so the real primary -> fallback chain runs."""
    tried = []

    class Down:
        def __init__(self, name):
            self.name = name

        def fail(self, _):
            tried.append(self.name)
            raise ConnectionError("down")

        def with_structured_output(self, schema):
            return RunnableLambda(self.fail)

        def bind_tools(self, tools):
            return RunnableLambda(self.fail)

    monkeypatch.setattr(llm, "get_llm", lambda model=llm.PRIMARY_MODEL, temperature=0: Down(model))
    for module in (nodes, broaden, analysis, brief):
        monkeypatch.setattr(module, "get_structured_llm", llm.get_structured_llm)
    monkeypatch.setattr(fetch, "get_llm_with_tools", llm.get_llm_with_tools)
    return tried


def test_model_down_at_parse_ends_with_a_clear_message(both_models_down):
    graph = build_graph()
    state = graph.invoke({"user_query": "Data Analyst, Pune"}, {"configurable": {"thread_id": "p"}})
    assert "language model is unavailable" in state["stop_reason"]
    assert both_models_down == [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]
    assert "role" not in state and "brief" not in state


def test_model_down_at_merge_ends_with_a_clear_message(both_models_down):
    out = nodes.merge_answers({"user_query": "x", "answers": {"q": "a"}, "clarify_rounds": 1})
    assert "language model is unavailable" in out["stop_reason"] and "role" not in out


def test_model_down_after_parse_still_gives_a_limited_brief(both_models_down):
    """plan, fetch, skills and the brief all lose the model; the fixture data still works."""
    graph = build_graph(approve_plan=stubs.no_approval, parse_request=lambda s: {
        "is_clear": True, "role": "Data Analyst", "location": "Bangalore",
        "country": "in", "currency": "INR"})
    state = graph.invoke({"user_query": "x"}, {"configurable": {"thread_id": "l"}})
    assert state["search_titles"] == ["Data Analyst"] and state["postings"]
    assert state["skills"]["status"] == "failed"
    assert state["brief"]["sections_unavailable"] == ["skills"]
    assert state["brief"]["recommendations"]["lead_skills"] == []
    assert state["brief"]["recommendations"]["salary_band"] is not None
    assert any("text was not used" in w for w in state["brief"]["run_notes"]["warnings"])


def test_model_down_in_broaden_is_recorded(both_models_down):
    out = broaden.broaden_search({"role": "Data Analyst", "location": "Pune", "country": "in",
                                  "search_titles": ["Data Analyst"]})
    assert out["search_titles"] == ["Data Analyst"] and out["errors"] and out["retry_count"] == 1


def test_an_empty_model_reply_counts_as_a_failure():
    with pytest.raises(ValueError):
        llm._require_reply(None)


def test_replay_also_reads_local_fixtures(monkeypatch):
    adzuna.LOCAL_DIR.mkdir()
    (adzuna.LOCAL_DIR / "in__chef__pune__p1.json").write_text('{"status": 200, "body": {"results": []}}')
    monkeypatch.setenv("ADZUNA_MODE", "replay")
    assert adzuna.search("Chef", "Pune", "in")["source"] == "fixture"


def fake_models(monkeypatch, reply):
    """A fake Gemini that counts how often it is really asked."""
    asked = []

    class Model:
        def with_structured_output(self, schema):
            return RunnableLambda(lambda prompt: asked.append(prompt) or reply(schema))

    monkeypatch.setattr(llm, "get_llm", lambda model=llm.PRIMARY_MODEL, temperature=0: Model())
    return asked


def test_replay_reuses_a_saved_model_reply(monkeypatch):
    asked = fake_models(monkeypatch, lambda schema: schema(search_titles=["A"]))
    first = llm.get_structured_llm(SearchPlan).invoke("same question")
    assert llm.get_structured_llm(SearchPlan).invoke("same question") == first and len(asked) == 1
    llm.get_structured_llm(SearchPlan).invoke("another question")
    assert len(asked) == 2


def test_live_mode_always_calls_the_model(monkeypatch):
    monkeypatch.setenv("ADZUNA_MODE", "live")
    asked = fake_models(monkeypatch, lambda schema: schema(search_titles=["A"]))
    for _ in range(2):
        llm.get_structured_llm(SearchPlan).invoke("same question")
    assert len(asked) == 2 and not llm.CACHE_DIR.exists()
