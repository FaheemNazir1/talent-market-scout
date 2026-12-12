"""Builds the graph."""
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from scout import nodes
from scout.analysis import analyse_market
from scout.approve import approve_plan
from scout.brief import write_brief
from scout.report import export
from scout.broaden import broaden_search
from scout.fetch import fetch_postings
from scout.processing import process_postings
from scout.routing import (route_after_fetch, route_after_merge, route_after_parse,
                           route_after_process)
from scout.state import ScoutState


def build_graph(**overrides):
    """overrides lets tests swap a node, e.g. build_graph(parse_request=fake)."""
    names = ["parse_request", "clarify", "merge_answers", "plan_search"]
    node = {n: overrides.get(n, getattr(nodes, n)) for n in names}
    node["approve_plan"] = overrides.get("approve_plan", approve_plan)
    node["fetch_postings"] = overrides.get("fetch_postings", fetch_postings)
    node["process_postings"] = overrides.get("process_postings", process_postings)

    node["broaden_search"] = overrides.get("broaden_search", broaden_search)

    node["analyse_market"] = overrides.get("analyse_market", analyse_market)

    node["write_brief"] = overrides.get("write_brief", write_brief)
    node["export"] = overrides.get("export", export)

    g = StateGraph(ScoutState)
    for name, fn in node.items():
        g.add_node(name, fn)
    g.add_edge(START, "parse_request")
    g.add_conditional_edges("parse_request", route_after_parse, ["plan_search", "clarify", END])
    g.add_edge("clarify", "merge_answers")
    g.add_conditional_edges("merge_answers", route_after_merge, ["plan_search", "clarify", END])
    g.add_edge("plan_search", "approve_plan")     # pauses until the user approves the titles
    g.add_edge("approve_plan", "fetch_postings")
    g.add_conditional_edges("fetch_postings", route_after_fetch, ["process_postings", END])
    g.add_conditional_edges("process_postings", route_after_process, ["broaden_search", "analyse_market"])
    g.add_edge("broaden_search", "fetch_postings")
    g.add_edge("analyse_market", "write_brief")
    g.add_edge("write_brief", "export")
    g.add_edge("export", END)
    return g.compile(checkpointer=MemorySaver())
