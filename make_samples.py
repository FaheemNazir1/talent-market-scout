"""Run the two official samples through the real graph and save them in samples/.

    python make_samples.py                 # replay rehearsal, saved in output/rehearsal/
    python make_samples.py samples --rebuild   # rebuild from local_fixtures/, no network
    ADZUNA_MODE=live python make_samples.py   (PowerShell: $env:ADZUNA_MODE="live")
"""
import os
import re
import sys
from pathlib import Path

from langgraph.types import Command

from scout import adzuna, report
from scout.graph import build_graph

SAMPLES = [("clear_request", "Data Analyst, Bangalore"),
           ("ambiguous_request", "Engineer, Texas")]


REBUILD = False


def answer(question):
    """My two answers: the city for a question about place, the role otherwise."""
    words = question.lower()
    return "Austin" if any(w in words for w in ("city", "location", "where")) else "Software Engineer"


def pairs_make_sense(answers):
    """Exactly one role question and one place question, checked BEFORE any search."""
    return sorted(answers.values()) == ["Austin", "Software Engineer"]


def run(folder, query, out_root):
    adzuna.reset_run()
    before = adzuna.calls_remaining()
    graph = build_graph()
    config = {"configurable": {"thread_id": folder}}
    state = graph.invoke({"user_query": query}, config)
    asked, approved = [], []
    while "__interrupt__" in state:
        pause = state["__interrupt__"][0].value
        if pause["type"] == "approve_plan":      # approved unchanged, and recorded in run.md
            approved = pause["titles"]
            print("approving:", approved)
            state = graph.invoke(Command(resume="ok"), config)
            continue
        questions = pause["questions"]
        answers = {q: answer(q) for q in questions}
        print("asked and answering:", answers)
        if not pairs_make_sense(answers):
            raise SystemExit("Question/answer pairs look wrong. Stopped before any Adzuna call.")
        asked += answers.items()
        state = graph.invoke(Command(resume=answers), config)

    if state.get("stop_reason"):
        print("STOPPED:", state["stop_reason"])      # nothing is saved for a stopped run
        return
    used = str(before - adzuna.calls_remaining())
    target = out_root / folder
    record = target / "run.md"
    if REBUILD and record.exists():       # keep what was really spent when first fetched
        spent = re.search(r"Live Adzuna calls used: (.+)", record.read_text(encoding="utf-8")).group(1)
        used = spent.split(" (")[0] + " (spent on the first live run; rebuilt from saved responses with 0)"
    target.mkdir(parents=True, exist_ok=True)
    name = report.file_name(state)
    for suffix in ("md", "json"):
        text = (report.OUTPUT_DIR / f"{name}.{suffix}").read_text(encoding="utf-8")
        (target / f"brief.{suffix}").write_text(text, encoding="utf-8")
    mode = "rebuilt from saved live responses" if REBUILD else os.getenv("ADZUNA_MODE", "replay")
    lines = [f"# Run record: \"{query}\"", "", f"- Mode: {mode}",
             f"- Planned titles: {', '.join(state['search_titles'])}",
             f"- Titles searched: {', '.join(state.get('tried_titles', []))}",
             f"- Live Adzuna calls used: {used}", "", "## Questions and answers"]
    lines += [f"- {q}\n  - {a}" for q, a in asked] or ["- No questions were asked."]
    if approved:
        lines += ["", "## Plan approval",
                  f"- Paused to approve these search titles: {', '.join(approved)}",
                  "- Reply: ok (approved unchanged, automatically by make_samples.py)"]
    (target / "run.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    quality = state.get("data_quality", {})
    print({k: quality.get(k) for k in ("fetched", "duplicates_removed", "irrelevant_removed", "kept")})
    print(f"errors: {state.get('errors') or 'none'}\n")


if __name__ == "__main__":
    REBUILD = "--rebuild" in sys.argv
    if REBUILD:                           # replay mode cannot reach the network
        os.environ["ADZUNA_MODE"] = "replay"
        adzuna.FIXTURE_DIR = Path(__file__).parent / "local_fixtures"
        sys.argv.remove("--rebuild")
    # a replay rehearsal has "No fixture" errors, so it must never overwrite samples/
    live = os.getenv("ADZUNA_MODE") == "live"
    default = "samples" if live else "output/rehearsal"
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / default
    only = sys.argv[2] if len(sys.argv) > 2 else None      # run just one folder
    for folder, query in SAMPLES:
        if only in (None, folder):
            run(folder, query, root)
