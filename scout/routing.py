"""Router functions: plain Python decides where the graph goes next."""
from langgraph.graph import END

from scout import adzuna
from scout.nodes import MAX_CLARIFY_ROUNDS

MAX_RETRIES = 2


def route_after_parse(state):
    if state.get("stop_reason"):
        return END
    return "plan_search" if state["is_clear"] else "clarify"


def route_after_merge(state):
    if state.get("stop_reason"):
        return END
    if state["is_clear"] or state.get("clarify_rounds", 0) >= MAX_CLARIFY_ROUNDS:
        return "plan_search"
    return "clarify"


def route_after_fetch(state):
    return END if state.get("stop_reason") else "process_postings"


def too_few(state):
    return len(state.get("postings", [])) < state.get("target_count", 0)


def why_no_retry(state):
    """None if another retry is allowed, otherwise the reason it is not."""
    if state.get("retry_count", 0) >= MAX_RETRIES:
        return f"after {MAX_RETRIES} retries"
    if adzuna.calls_left_in_run() == 0:
        return f"because the run cap of {adzuna.RUN_LIMIT} Adzuna calls is reached"
    return None


def route_after_process(state):
    if too_few(state) and why_no_retry(state) is None:
        return "broaden_search"
    return "analyse_market"
