"""export: turn the brief into Markdown and save it with the JSON in output/."""
import json
import re
from pathlib import Path

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"    # git-ignored

# Adzuna is credited on the page and in every brief
DATA_SOURCE = "Data source: Adzuna (https://www.adzuna.com). Jobs by Adzuna."
ADZUNA_SITES = {"in": "https://www.adzuna.in", "us": "https://www.adzuna.com",
                "gb": "https://www.adzuna.co.uk"}


def attribution(country=None):
    """The credit shown on the page, linking to Adzuna's site for that country."""
    return f"Jobs by [Adzuna]({ADZUNA_SITES.get(country, ADZUNA_SITES['us'])})"


def to_json(state):
    """The JSON brief. "evidence" holds the posting IDs behind every number."""
    return {"data_source": DATA_SOURCE, "brief": state["brief"],
            "evidence": {k: state.get(k) for k in ("demand", "salary", "skills")}}


def to_markdown(state):
    b = state["brief"]
    rec, notes = b["recommendations"], b["run_notes"]
    lines = [f"# Talent market brief: {state.get('role')}, {state.get('location')}", "",
             b["summary"], "",
             f"**Hiring outlook: {b['outlook']}** (rule of thumb): {b['outlook_reason']}", ""]
    if notes["postings_fetched"]:
        lines += [f"_Data retrieved from Adzuna: {notes['data_retrieved_at'] or 'unknown'}. "
                  "Recency is counted from that time._", "",
                  f"_{notes['sampling_note']}_", ""]
    else:
        lines += ["_No postings were retrieved._", ""]
    lines += [DATA_SOURCE, ""]
    if notes["warnings"]:
        lines += ["## Warnings", *[f"- {w}" for w in notes["warnings"]], ""]
    lines += ["## Insights"]
    lines += [f"- **{i['confidence']}** ({i['postings_behind']} postings): {i['statement']} "
              f"_Why: {i['reason']}._" for i in b["insights"]]
    lines += [f"- The {name} analysis is **unavailable**." for name in b["sections_unavailable"]]
    band = (f"{rec['currency']} {rec['salary_band'][0]:,.0f} to {rec['salary_band'][1]:,.0f} a year"
            if rec["salary_band"] else "not available")
    lines += ["", "## Recommendations",
              f"- Job title: {rec['job_title']}",
              f"- Salary band (middle 50%): {band}",
              f"- Lead skills: {', '.join(rec['lead_skills']) or 'unavailable or limited'}",
              f"- Advice: {rec['advice'] or 'none'}", "", "## Run notes",
              f"- Postings fetched: {notes['postings_fetched']}, analysed: {notes['postings_analysed']}",
              f"- Retries used: {notes['retries_used']}"]
    lines += [f"- Asked: {q} | Answered: {a}"
              for q, a in zip(notes["questions_asked"], notes["answers_given"])] or ["- No questions were asked."]
    lines += [f"- {a}" for a in notes["assumptions"]]
    lines += ["- Postings show advertised demand, not candidate supply or time to hire."]
    return "\n".join(lines) + "\n"


def file_name(state):
    text = f"{state.get('role')} {state.get('location')}".lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def export(state):
    markdown = to_markdown(state)
    name = file_name(state)
    OUTPUT_DIR.mkdir(exist_ok=True)
    (OUTPUT_DIR / f"{name}.md").write_text(markdown, encoding="utf-8")
    (OUTPUT_DIR / f"{name}.json").write_text(json.dumps(to_json(state), indent=2), encoding="utf-8")
    return {"markdown": markdown}
