"""Terminal runner: runs the graph and handles the pause."""
import sys
import uuid

from langgraph.types import Command

from scout import adzuna
from scout.graph import build_graph


def main(query):
    adzuna.reset_run()
    graph = build_graph()
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    state = graph.invoke({"user_query": query}, config)
    while "__interrupt__" in state:                      # the graph is paused
        pause = state["__interrupt__"][0].value
        if pause["type"] == "approve_plan":
            print(pause["message"], *pause["titles"], sep="\n  - ")
            hint = ("Press Enter to approve, or type new titles separated by commas"
                    if pause["allow_edit"] else "Press Enter to approve")
            reply = input(f"{hint}\n> ")               # a string, never None
        else:
            reply = {q: input(f"{q}\n> ") for q in pause["questions"]}
        state = graph.invoke(Command(resume=reply), config)     # same thread_id

    if state.get("stop_reason"):
        print("STOPPED:", state["stop_reason"])
        return
    print("country:", state.get("country"), "| currency:", state.get("currency"))
    print("data quality:", state.get("data_quality"))
    for p in state.get("postings", [])[:10]:
        print(f"  {p['title']} | {p['company']} | {p['location']}")
    for name in ("demand", "salary", "skills"):
        section = {k: v for k, v in state.get(name, {}).items() if k != "job_ids"}
        if name == "skills":
            section["skills"] = [(s["skill"], s["postings"]) for s in section.get("skills", [])[:10]]
        print(f"{name}:", section)
    print("notes:", *state.get("run_notes", []), sep="\n  ")
    print("\n" + state.get("markdown", ""))
    if state.get("errors"):
        print("errors:", *state["errors"], sep="\n  ")


if __name__ == "__main__":
    main(" ".join(sys.argv[1:]) or "Data Analyst, Bangalore")
