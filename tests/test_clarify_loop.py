"""The graph must ask again while the request is unclear, and stop after 2 rounds."""
from langgraph.types import Command

from scout.graph import build_graph


def test_clarify_loops_then_moves_on():
    graph = build_graph(
        parse_request=lambda s: {"is_clear": False, "questions": ["Which role?"]},
        merge_answers=lambda s: {"is_clear": False},        # never becomes clear
        plan_search=lambda s: {"run_notes": ["planned"]},
        fetch_postings=lambda s: {},
        process_postings=lambda s: {},
    )
    config = {"configurable": {"thread_id": "loop"}}
    state = graph.invoke({"user_query": "x"}, config)
    pauses = 0
    while "__interrupt__" in state:
        pauses += 1
        state = graph.invoke(Command(resume={"Which role?": "not sure"}), config)
    assert pauses == 2
    assert state["run_notes"] == ["planned"]
