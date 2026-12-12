"""A thin web page over the same graph main.py uses. Start with: streamlit run app.py"""
import hmac
import json
import os
import uuid

import streamlit as st
from langgraph.types import Command

from scout import adzuna, mode, replay, report
from scout.graph import build_graph
from scout.nodes import COUNTRY_NAME

# what the user sees while each graph node runs
STEPS = {
    "parse_request": "Reading the request",
    "clarify": "Preparing questions",
    "merge_answers": "Reading your answers",
    "plan_search": "Planning the search",
    "approve_plan": "Waiting for your approval of the search titles",
    "fetch_postings": "Fetching postings",
    "process_postings": "Cleaning and filtering postings",
    "broaden_search": "Too few postings: broadening the search",
    "analyse_market": "Analysing demand, salary and skills",
    "write_brief": "Writing the brief",
    "export": "Saving the brief",
}


@st.cache_resource
def get_graph():
    """Streamlit reruns this whole file on every click. Caching keeps ONE graph, and so
    one MemorySaver, alive between reruns. Without this a paused run would be forgotten."""
    return build_graph()


def run_graph(value):
    """Start a run, or resume a paused one. Both use the thread_id saved for this session."""
    config = {"configurable": {"thread_id": st.session_state.thread_id}}
    graph = get_graph()
    with st.status("Starting...", expanded=True) as status:
        try:
            # "tasks" streaming reports each node as it STARTS, so we can name the current step
            for task in graph.stream(value, config, stream_mode="tasks"):
                if "input" in task:
                    label = STEPS.get(task["name"], task["name"])
                    status.update(label=f"{label}...")
                    st.write(label)
            snapshot = graph.get_state(config)
            state = dict(snapshot.values)
            if snapshot.interrupts:                      # clarify or approve_plan
                state["__interrupt__"] = list(snapshot.interrupts)
            status.update(label="Finished", state="complete", expanded=False)
        except Exception as e:       # show a message, never a traceback
            state = {"stop_reason": f"The run failed ({type(e).__name__})."}
            status.update(label="Stopped", state="error")
    st.session_state.state = state


def plain(text):
    """Streamlit reads $...$ as maths, so escape dollar signs."""
    return text.replace("$", "\\$")


def fill(key, text):
    """Button callback: put text into the box with this key."""
    st.session_state[key] = text


def access_code():
    """LIVE_ACCESS_CODE from the environment or Streamlit secrets, "" if not set. Never shown."""
    code = os.getenv("LIVE_ACCESS_CODE", "").strip()
    if not code:
        try:
            code = str(st.secrets.get("LIVE_ACCESS_CODE", "")).strip()
        except FileNotFoundError:      # there is no secrets file
            code = ""
    return code


def forget_result():
    """A run started in one mode must not be shown or resumed in the other."""
    st.session_state.pop("state", None)


def live_switch():
    """Draw the switch in the sidebar and return True if this visitor is in live mode."""
    code = access_code()
    unlocked = not code or st.session_state.get("unlocked", False)
    with st.sidebar:
        st.header("Mode")
        if not unlocked:
            typed = st.text_input("Access code for live mode", type="password", key="code")
            if st.button("Unlock", key="unlock"):
                # compare_digest takes the same time however much of the code is right
                if hmac.compare_digest(typed.strip().encode(), code.encode()):
                    st.session_state.unlocked = True
                    st.rerun()
                st.error("Wrong access code.")
        chosen = st.toggle("Live mode (uses Adzuna calls)", key="live_switch",
                           value=unlocked and os.getenv("ADZUNA_MODE") == "live",
                           disabled=not unlocked, on_change=forget_result)
        if not code:
            st.info("Live mode is open because no access code is set.")
    return unlocked and chosen


def new_search():
    """Forget the result and questions, empty the box, and use a new thread."""
    st.session_state.pop("state", None)
    st.session_state.query = ""
    st.session_state.thread_id = str(uuid.uuid4())


st.title("Talent Market Scout")
live = live_switch()
mode.set_live(live)          # set on every rerun, before anything runs
if live:
    st.warning(f"LIVE mode: each run can use real Adzuna calls. {adzuna.calls_remaining()} "
               f"remain before the stop at {adzuna.DEV_HARD_STOP}.")

examples = replay.examples()          # read from the saved data that is present
st.text_input("Hiring request", key="query",
              placeholder="Role, location" + (f" (e.g. {examples[0]})" if examples else ""))
if examples:
    for column, example in zip(st.columns(len(examples)), examples):
        column.button(example, key=example, on_click=fill, args=("query", example))
if not live:
    st.caption(replay.saved_summary())
run_column, new_column = st.columns(2)
start = run_column.button("Run", key="run", type="primary")
new_column.button("New search", key="new", on_click=new_search)

query = st.session_state.query.strip()
if start and query:
    # a fresh thread for each request, so two requests never share postings
    st.session_state.thread_id = str(uuid.uuid4())
    st.session_state.request = query
    adzuna.reset_run()
    if not live and not replay.has_saved_data(query):
        st.session_state.state = {"stop_reason": replay.message()}    # the agent is not run
    else:
        run_graph({"user_query": query})

state = st.session_state.get("state", {})

# ---------- pause and resume ----------
pause = state["__interrupt__"][0].value if "__interrupt__" in state else None
if pause and pause["type"] == "approve_plan":
    # approve_plan() called interrupt(): nothing has been searched yet
    st.subheader("Check the search titles")
    st.write(pause["message"])
    if pause["allow_edit"]:
        reply = st.text_area("Search titles (one per line)", value="\n".join(pause["titles"]),
                             key=f"{st.session_state.thread_id}_titles")
    else:
        st.markdown("\n".join(f"- {plain(title)}" for title in pause["titles"]))
        reply = "ok"
    if st.button("Approve", key="approve", type="primary"):
        run_graph(Command(resume=reply))       # a string, never None
        st.rerun()

elif pause:
    # clarify() called interrupt(): the graph is paused and saved under thread_id
    questions = pause["questions"]
    round_number = state.get("clarify_rounds", 0) + 1
    # suggestions only in replay mode, read from the saved data; in live mode answer freely
    suggested = None if live else replay.suggested_answers(st.session_state.request)
    st.subheader("A few questions first")
    if suggested:
        st.caption(replay.SUGGESTION_NOTE)
    answers = {}
    for i, question in enumerate(questions):
        # one box per question; the key is unique for each run and round
        key = f"{st.session_state.thread_id}_{round_number}_{i}"
        answers[question] = st.text_input(question, key=key)
        if suggested:            # fills the box only: the user still presses Submit
            text = replay.suggestion_for(question, suggested)
            st.button(text, key=f"suggest_{key}", on_click=fill, args=(key, text))
    if st.button("Submit", key="submit", type="primary"):
        if suggested and not replay.answers_match(answers, suggested):
            st.info(replay.NO_SAVED_ANSWER)          # stay paused, nothing runs
        else:
            # same format as main.py: {question: answer}, resumed on the same thread
            run_graph(Command(resume=answers))
            st.rerun()       # redraw: either new questions or the result

# ---------- results ----------
elif state.get("stop_reason"):
    reason = state["stop_reason"]
    if reason.startswith("Replay mode"):
        st.info(reason)          # not a failure, just nothing saved
    else:
        st.error(reason)
    for problem in state.get("errors", []):     # no brief, so warnings go in yellow boxes
        if problem not in reason:
            st.warning(plain(problem))

elif state.get("brief"):
    # the brief has its own Warnings section, so warnings are shown once
    # the brief file ends with its run notes: show that part once, folded away
    body, _, details = state["markdown"].partition("\n## Run notes\n")
    st.markdown(plain(body))
    with st.expander("Run details", expanded=False):
        st.markdown(plain(details))
    st.markdown(report.attribution(state.get("country")))

    name = report.file_name(state)
    st.download_button("Download JSON", json.dumps(report.to_json(state), indent=2), f"{name}.json",
                       "application/json")
    st.download_button("Download Markdown", state["markdown"], f"{name}.md", "text/markdown")

# ---------- sidebar (drawn last, so the call counts are up to date) ----------
with st.sidebar:
    st.header("Status")
    st.write(f"**Mode:** {'live' if live else 'replay'}")
    used = adzuna.DEV_HARD_STOP - adzuna.calls_remaining()
    st.write(f"**Adzuna calls:** {used} used, {adzuna.calls_remaining()} remaining "
             f"before the stop at {adzuna.DEV_HARD_STOP}")
    st.write("**Countries:** " + ", ".join(f"{name} ({code})" for code, name in COUNTRY_NAME.items()))
    st.markdown(report.attribution(state.get("country")))
