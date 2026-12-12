"""The web page, driven by Streamlit's AppTest with stub nodes. Replay mode, no live calls."""
import contextvars
import json
import os
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import stubs
from scout import adzuna, analysis, approve, fetch, graph, mode, nodes, replay, report
from scout.schemas import PostingSkills, SkillBatch

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "app.py")


@pytest.fixture(autouse=True)
def stub_the_models(monkeypatch):
    st.cache_resource.clear()              # build a new graph with the stubs below
    for name in ("parse_request", "clarify", "merge_answers", "plan_search"):
        monkeypatch.setattr(nodes, name, getattr(stubs, name))
    monkeypatch.setattr(graph, "approve_plan", stubs.no_approval)   # tested on its own below
    monkeypatch.setattr(fetch, "get_llm_with_tools",
                        lambda tools: stubs.FakeToolModel(["Data Analyst", "Engineer"]))
    yield
    st.cache_resource.clear()              # never leave a stubbed graph behind


def open_page():
    return AppTest.from_file(APP).run(timeout=60)


def submit(at, query):
    at.text_input(key="query").input(query)
    at.button(key="run").click()
    return at.run(timeout=60)


def click_approve(at):
    at.button(key="approve").click()
    return at.run(timeout=60)


SAVED_ANSWER = "Engineer in Texas"      # what the page suggests for the stub question


def pause_on_texas():
    at = submit(open_page(), "Engineer, Texas")
    assert not at.exception
    return at


def answer(at, text):
    at.text_input[1].input(text)
    at.button(key="submit").click()
    return at.run(timeout=60)


def test_pause_answer_and_result():
    before = adzuna.calls_remaining()
    at = pause_on_texas()
    assert [box.label for box in at.text_input[1:]] == ["Which kind of engineer, and where in Texas?"]
    thread = at.session_state.thread_id

    at = answer(at, SAVED_ANSWER)

    assert not at.exception and not at.error
    assert at.session_state.thread_id == thread          # resumed, not restarted
    assert any("Talent market brief: Engineer, Texas" in m.value for m in at.markdown)
    assert len(at.get("download_button")) == 2
    assert adzuna.calls_remaining() == before


def test_run_details_are_shown_once():
    at = answer(pause_on_texas(), SAVED_ANSWER)
    assert [e.label for e in at.expander] == ["Run details"]
    everything = "".join(m.value for m in at.markdown)
    assert everything.count("Postings fetched:") == 1 and "## Run notes" not in everything


@pytest.mark.parametrize("query", ["Frontend, Bangalore", "Data Analyst, Pune"])
def test_unsaved_search_shows_the_message_without_running_the_agent(monkeypatch, query):
    def must_not_run(state):
        raise AssertionError("the agent ran")

    monkeypatch.setattr(nodes, "parse_request", must_not_run)
    at = submit(open_page(), query)
    assert [i.value for i in at.main.info] == [replay.message()]
    assert not at.exception and not at.error and not at.status


def test_answers_with_no_saved_data_stop_before_fetching(monkeypatch):
    """"Engineer, Texas", answered with a location that has nothing saved."""
    def must_not_run(*args, **kwargs):
        raise AssertionError("fetching started")

    monkeypatch.setattr(nodes, "merge_answers", lambda s: {
        "is_clear": True, "role": "Software Engineer", "location": "Texas",
        "country": "us", "currency": "USD"})
    save_austin_data()
    monkeypatch.setattr(fetch, "get_llm_with_tools", must_not_run)
    monkeypatch.setattr(adzuna, "search", must_not_run)

    at = pause_on_texas()
    at.text_input[1].input("Software Engineer in Austin")       # the suggestion: allowed through
    at.button(key="submit").click()
    at.run(timeout=60)

    assert not at.exception and not at.error and not at.warning
    message = at.info[0].value
    assert "no saved data for 'Software Engineer' in 'Texas'" in message and "'Austin'" in message
    state = at.session_state.state
    assert "brief" not in state and not state.get("retry_count")


def test_warnings_appear_only_inside_the_brief(monkeypatch):
    monkeypatch.setattr(nodes, "plan_search", lambda s: {
        "search_titles": ["Engineer", "Nothing Saved"], "title_keywords": ["engineer"],
        "target_count": 1})
    monkeypatch.setattr(fetch, "get_llm_with_tools",
                        lambda tools: stubs.FakeToolModel(["Engineer", "Nothing Saved"]))
    at = answer(pause_on_texas(), SAVED_ANSWER)

    assert at.session_state.state["brief"]["run_notes"]["warnings"]
    assert not at.warning                                  # no yellow boxes beside a brief
    assert sum(m.value.count("No fixture") for m in at.markdown) == 1


def test_a_stopped_run_shows_its_problems_in_yellow(monkeypatch):
    monkeypatch.setattr(nodes, "parse_request", lambda s: {
        "stop_reason": "The language model is unavailable.", "is_clear": False,
        "errors": ["Model call failed: ConnectionError"]})
    at = submit(open_page(), "Data Analyst, Bangalore")
    assert [w.value for w in at.warning] == ["Model call failed: ConnectionError"]


@pytest.mark.parametrize("example", ["Data Analyst, Bangalore", "Engineer, Texas"])
def test_example_buttons_fill_the_box(example):
    at = open_page()
    at.button(key=example).click()
    at.run(timeout=60)
    assert at.text_input(key="query").value == example and not at.exception
    assert "state" not in at.session_state                # filling does not run anything


def test_new_search_clears_everything():
    at = pause_on_texas()
    thread = at.session_state.thread_id
    at.button(key="new").click()
    at.run(timeout=60)
    assert at.text_input(key="query").value == "" and len(at.text_input) == 1
    assert "state" not in at.session_state and at.session_state.thread_id != thread


def test_each_request_gets_a_new_thread():
    at = submit(open_page(), "Data Analyst, Bangalore")
    first = at.session_state.thread_id
    at = submit(at, "Data Analyst, Bangalore")
    assert at.session_state.thread_id != first
    assert at.session_state.state["brief"]["run_notes"]["postings_fetched"] == 50   # not 100


def test_stop_reason_is_shown_without_a_traceback(monkeypatch):
    monkeypatch.setattr(nodes, "parse_request",
                        lambda s: {"stop_reason": "Country not supported.", "is_clear": False})
    at = submit(open_page(), "Data Analyst, Bangalore")
    assert [e.value for e in at.error] == ["Country not supported."] and not at.exception
    assert "replay" in at.sidebar.markdown[0].value


# ---------- suggested answers for the saved example ----------

QUESTIONS = ["What type of engineering role are you looking for?", "Which city in Texas?"]


def two_questions(monkeypatch):
    monkeypatch.setattr(nodes, "parse_request",
                        lambda s: {"is_clear": False, "questions": QUESTIONS})


def save_austin_data(titles=("Software Engineer",)):
    """A made-up saved plan and response in the temporary local_fixtures folder."""
    (adzuna.LOCAL_DIR / "plans").mkdir(parents=True)
    (adzuna.LOCAL_DIR / "plans" / "us__software-engineer__austin.json").write_text(
        json.dumps({"search_titles": list(titles)}))
    (adzuna.LOCAL_DIR / "us__software-engineer__austin__p1.json").write_text("{}")


def labels(at):
    return [b.label for b in at.button if b.key.startswith("suggest_")]


def test_suggestions_come_from_the_saved_data(monkeypatch):
    two_questions(monkeypatch)
    save_austin_data()
    at = pause_on_texas()
    assert labels(at) == ["Software Engineer", "Austin"]
    assert [box.value for box in at.text_input[1:]] == ["", ""]        # nothing auto-filled
    assert "answering 'Software Engineer' and 'Austin'" in " ".join(c.value for c in at.caption)

    next(b for b in at.button if b.label == "Austin").click()
    at.run(timeout=60)
    assert [box.value for box in at.text_input[1:]] == ["", "Austin"]  # still paused
    assert at.session_state.state["__interrupt__"]


def test_a_plan_with_a_missing_search_is_not_suggested(monkeypatch):
    two_questions(monkeypatch)
    save_austin_data(titles=("Software Engineer", "Not Saved"))
    assert labels(pause_on_texas()) == ["Engineer", "Texas"]     # the request's own saved search


def test_no_suggestions_in_live_mode(monkeypatch):
    two_questions(monkeypatch)
    save_austin_data()
    monkeypatch.setenv("ADZUNA_MODE", "live")     # requests.get is blocked in tests
    at = pause_on_texas()
    assert labels(at) == [] and not any("Suggested" in c.value for c in at.caption)


def test_another_answer_is_stopped_before_running(monkeypatch):
    two_questions(monkeypatch)
    save_austin_data()

    def must_not_run(state):
        raise AssertionError("the graph resumed")

    monkeypatch.setattr(nodes, "merge_answers", must_not_run)
    at = pause_on_texas()
    at.text_input[1].input("Chef")
    at.text_input[2].input("Austin")
    at.button(key="submit").click()
    at.run(timeout=60)
    assert [i.value for i in at.main.info] == [replay.NO_SAVED_ANSWER]
    assert not at.exception and not at.error
    assert len(at.text_input) == 3 and at.session_state.state["__interrupt__"]   # still paused


@pytest.mark.skipif(not (ROOT / "local_fixtures").exists(),
                    reason="needs the saved live responses, which are not in git")
def test_suggested_answers_give_the_full_saved_result(monkeypatch):
    two_questions(monkeypatch)
    monkeypatch.setattr(adzuna, "LOCAL_DIR", ROOT / "local_fixtures")      # the real saved data
    plan = json.loads((ROOT / "local_fixtures/plans/us__software-engineer__austin.json").read_text())

    def merge(state):
        role, location = state["answers"][QUESTIONS[0]], state["answers"][QUESTIONS[1]]
        return {"is_clear": True, "role": role, "location": location, "country": "us",
                "currency": "USD"}

    class Skills:
        """Names the first word of every title, so the skills section is not "limited"."""
        def invoke(self, prompt):
            blocks = [b.split("\n") for b in prompt.split("job_id: ")[1:]]
            return SkillBatch(postings=[PostingSkills(job_id=b[0], skills=[b[1].split()[0]])
                                        for b in blocks])

    monkeypatch.setattr(nodes, "merge_answers", merge)
    monkeypatch.setattr(nodes, "plan_search", lambda s: plan)
    monkeypatch.setattr(fetch, "get_llm_with_tools",
                        lambda tools: stubs.FakeToolModel(plan["search_titles"]))
    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: Skills())
    monkeypatch.setattr(graph, "approve_plan", approve.approve_plan)

    at = pause_on_texas()
    for text in ["Software Engineer", "Austin"]:       # look the button up again after each rerun
        next(b for b in at.button if b.label == text).click()
        at.run(timeout=60)
    assert [box.value for box in at.text_input[1:]] == ["Software Engineer", "Austin"]
    at.button(key="submit").click()
    at.run(timeout=60)
    click_approve(at)

    notes = at.session_state.state["brief"]["run_notes"]
    assert notes["postings_analysed"] == 128
    assert [w for w in notes["warnings"] if "model's text" not in w] == []
    assert not at.warning and not at.error


# ---------- a fresh clone: only tests/fixtures/, no local_fixtures/, no saved plans ----------

COMMITTED = ROOT / "tests" / "fixtures"


@pytest.mark.skipif(not list(COMMITTED.glob("*.json")),
                    reason="no saved responses in tests/fixtures/")
def test_fresh_clone_only_offers_what_works(monkeypatch):
    monkeypatch.setattr(adzuna, "FIXTURE_DIR", COMMITTED)
    monkeypatch.setattr(graph, "approve_plan", approve.approve_plan)
    assert not adzuna.LOCAL_DIR.exists()
    two_questions(monkeypatch)
    monkeypatch.setattr(nodes, "parse_request", lambda s: stubs.parse_request(s)
                        if "Bangalore" in s["user_query"]
                        else {"is_clear": False, "questions": QUESTIONS})
    monkeypatch.setattr(nodes, "merge_answers", lambda s: {
        "is_clear": True, "role": s["answers"][QUESTIONS[0]],
        "location": s["answers"][QUESTIONS[1]], "country": "us", "currency": "USD"})

    at = open_page()
    said = " ".join(c.value for c in at.caption)
    assert ("Replay mode here can run 'Data Analyst, Bangalore' or 'Engineer, Texas' "
            "(answering 'Engineer' and 'Texas' when asked).") in said
    assert "Austin" not in said and "Software Engineer" not in said

    # example 1: a brief straight away
    at.button(key="Data Analyst, Bangalore").click()
    at.run(timeout=60)
    at.button(key="run").click()
    at.run(timeout=60)
    click_approve(at)
    assert at.session_state.state["brief"]["run_notes"]["postings_fetched"] == 50
    assert not at.error and not at.exception

    # example 2: pauses, and the suggested answers lead to a brief
    at = open_page()
    at.button(key="Engineer, Texas").click()
    at.run(timeout=60)
    at.button(key="run").click()
    at.run(timeout=60)
    assert labels(at) == ["Engineer", "Texas"]
    for text in ["Engineer", "Texas"]:
        next(b for b in at.button if b.label == text).click()
        at.run(timeout=60)
    at.button(key="submit").click()
    at.run(timeout=60)
    click_approve(at)
    assert at.session_state.state["brief"]["run_notes"]["postings_fetched"] == 50
    assert not at.error and not at.exception


def test_with_no_saved_data_at_all_the_page_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(adzuna, "FIXTURE_DIR", tmp_path / "nothing")

    def must_not_run(state):
        raise AssertionError("the agent ran")

    monkeypatch.setattr(nodes, "parse_request", must_not_run)
    at = open_page()
    assert not at.exception
    assert [b.key for b in at.button] == ["run", "new"]          # no example buttons
    at = submit(at, "Engineer, Texas")
    assert "No saved responses are present" in at.main.info[0].value and not at.exception


# ---------- the live switch and its access code ----------

NOTE = "Live mode is open because no access code is set."
CODE = "made-up-test-code"


def page():
    return AppTest.from_file(APP, default_timeout=30).run()


def shown(at):
    """Everything written on the page, to check the code never appears."""
    kinds = (at.markdown, at.caption, at.info, at.warning, at.error)
    return " ".join(str(e.value) for kind in kinds for e in kind)


def enter(at, code):
    at.text_input(key="code").input(code)
    at.button(key="unlock").click()
    return at.run()


def test_without_a_code_the_switch_is_free():
    at = page()
    assert NOTE in shown(at) and not at.toggle[0].disabled and not at.toggle[0].value
    at.toggle[0].set_value(True).run()
    assert "LIVE mode" in at.warning[0].value
    assert os.environ["ADZUNA_MODE"] == "replay" and not page().toggle[0].value   # this session only


@pytest.mark.parametrize("source", ["environment", "secrets"])
def test_with_a_code_the_switch_is_locked_until_it_is_entered(monkeypatch, source):
    at = AppTest.from_file(APP, default_timeout=30)
    if source == "environment":
        monkeypatch.setenv("LIVE_ACCESS_CODE", CODE)
    else:
        at.secrets["LIVE_ACCESS_CODE"] = CODE
    at.run()
    assert at.toggle[0].disabled and NOTE not in shown(at)

    enter(at, "wrong")
    assert at.toggle[0].disabled and at.error[0].value == "Wrong access code."

    enter(at, CODE)
    assert not at.toggle[0].disabled and not at.toggle[0].value     # unlocked, still replay
    at.toggle[0].set_value(True).run()
    assert "LIVE mode" in at.warning[0].value
    assert CODE not in shown(at)


def test_adzuna_mode_live_does_not_get_past_the_code(monkeypatch):
    monkeypatch.setenv("ADZUNA_MODE", "live")
    monkeypatch.setenv("LIVE_ACCESS_CODE", CODE)
    at = page()
    assert not at.toggle[0].value and at.toggle[0].disabled and not at.warning


def test_the_switch_reaches_the_graph(monkeypatch):
    seen = []

    def parse(state):
        seen.append(mode.is_live())
        return {"stop_reason": "stopped by the test"}

    monkeypatch.setattr(nodes, "parse_request", parse)
    at = page()
    at.toggle[0].set_value(True).run()
    submit(at, "Chef, Paris")               # in live mode any request is accepted
    assert seen == [True]


def test_skill_threads_see_the_chosen_mode(monkeypatch):
    seen = []

    class Skills:
        def invoke(self, prompt):
            seen.append(mode.is_live())
            return SkillBatch(postings=[])

    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: Skills())
    postings = [{"job_id": str(i), "title": "t", "description": "d"} for i in range(120)]

    def live_run():
        mode.set_live(True)
        analysis.analyse_skills(postings)

    contextvars.copy_context().run(live_run)
    assert len(seen) > 1 and all(seen)


# ---------- Adzuna is credited everywhere its data is shown ----------

def links(block):
    return [m.value for m in block.markdown if m.value.startswith("Jobs by [Adzuna]")]


@pytest.mark.parametrize("query, site", [("Data Analyst, Bangalore", "https://www.adzuna.in"),
                                         ("Engineer, Texas", "https://www.adzuna.com")])
def test_attribution_on_the_page_and_in_both_briefs(query, site):
    at = submit(open_page(), query)
    if "Texas" in query:
        at = answer(at, SAVED_ANSWER)
    credit = f"Jobs by [Adzuna]({site})"

    assert links(at.main) == [credit] and links(at.sidebar) == [credit]          # page
    assert report.DATA_SOURCE in at.session_state.state["markdown"]              # Markdown brief
    [saved] = report.OUTPUT_DIR.glob("*.json")                                   # JSON brief
    assert json.loads(saved.read_text(encoding="utf-8"))["data_source"] == report.DATA_SOURCE


def test_the_sidebar_credits_adzuna_before_any_run():
    assert links(open_page().sidebar) == ["Jobs by [Adzuna](https://www.adzuna.com)"]


def test_each_country_links_to_its_own_adzuna_site():
    assert report.attribution("gb") == "Jobs by [Adzuna](https://www.adzuna.co.uk)"
    assert report.DATA_SOURCE == "Data source: Adzuna (https://www.adzuna.com). Jobs by Adzuna."


# ---------- the approval pause on the page ----------

def real_approval(monkeypatch):
    monkeypatch.setattr(graph, "approve_plan", approve.approve_plan)
    monkeypatch.setattr(nodes, "plan_search", lambda s: {
        "search_titles": ["Data Analyst", "BI Analyst"], "title_keywords": ["analyst"],
        "target_count": 1})


def test_saved_mode_shows_the_titles_without_an_edit_box(monkeypatch):
    real_approval(monkeypatch)
    at = submit(open_page(), "Data Analyst, Bangalore")
    assert any("- Data Analyst\n- BI Analyst" == m.value for m in at.main.markdown)
    assert not at.text_area and "brief" not in at.session_state.state
    thread = at.session_state.thread_id

    click_approve(at)
    assert at.session_state.thread_id == thread and not at.exception
    assert at.session_state.state["brief"]


def test_live_mode_shows_an_edit_box_and_searches_the_edited_titles(monkeypatch, tmp_path):
    real_approval(monkeypatch)
    searched = []

    def fake_search(what, where, country, page=1):
        searched.append(what)
        return {"body": {"results": []}, "source": "test", "headers": {}, "status": 200}

    monkeypatch.setenv("ADZUNA_MODE", "live")
    monkeypatch.setattr(adzuna, "COUNTER_FILE", tmp_path / "calls.json")
    monkeypatch.setattr(adzuna, "search", fake_search)
    at = submit(open_page(), "Data Analyst, Bangalore")
    assert at.text_area[0].value == "Data Analyst\nBI Analyst" and searched == []

    at.text_area[0].input("Reporting Analyst")
    click_approve(at)
    assert searched[:2] == ["Data Analyst", "Reporting Analyst"] and not at.exception
