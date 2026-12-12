"""fetch_postings: the model picks the searches, Python checks and runs them."""

from scout import adzuna, mode
from scout.adzuna import BudgetExceeded, ConfigError
from scout.llm import get_llm_with_tools
from scout.replay import no_saved_data
from scout.tools import search_jobs

MAX_TITLES = 3   # per search round, one page each


def fetch_postings(state):
    tried = state.get("tried_titles", [])
    pending = [t for t in state["search_titles"] if t not in tried][:MAX_TITLES]
    if not pending:
        return {"run_notes": ["No untried titles left to search."]}

    # replay mode: look for saved data BEFORE asking the model or fetching anything
    replaying = not mode.is_live()
    if replaying and not state.get("raw_postings") and not any(
            adzuna.has_saved(t, state["location"], state["country"]) for t in pending):
        return {"stop_reason": no_saved_data(state.get("role"), state["location"])}

    notes, errors, found, searches = [], [], [], []

    # 1. ask the model which searches to make
    prompt = (f"Find job postings for a hiring team. Call search_jobs once for each of "
              f"these titles, using the title exactly as written: {pending}")
    try:
        calls = get_llm_with_tools([search_jobs]).invoke(prompt).tool_calls
    except Exception as e:
        calls = []
        errors.append(f"Model call failed in fetch: {type(e).__name__}")

    # 2. Python accepts only planned titles, each once
    by_lower = {t.lower(): t for t in pending}
    titles = []
    for call in calls:
        title = by_lower.get(str(call["args"].get("what", "")).lower())
        if title and title not in titles:
            titles.append(title)
    if not titles:
        titles = pending
        notes.append("The model made no usable tool call, so Python searched the planned titles.")

    # 3. Python runs each search; where and country come from state
    for title in titles:
        try:
            out = search_jobs.invoke(
                {"what": title, "where": state["location"], "country": state["country"]}
            )
        except ConfigError as e:      # wrong keys: every other search would fail too
            return {"stop_reason": f"Configuration error: {e}", "errors": errors + [str(e)]}
        except (BudgetExceeded, FileNotFoundError, RuntimeError) as e:
            errors.append(f"Search '{title}' failed: {e}")
            continue
        found += [{**job, "search_title": title} for job in out["results"]]
        searches.append({"title": title, "total_matches": out["total_matches"],
                         "retrieved_at": out["retrieved_at"]})
        notes.append(f"Searched '{title}': {len(out['results'])} results ({out['source']}).")

    return {
        "raw_postings": found,            # appended, not replaced
        "searches": searches,
        "tried_titles": tried + titles,
        "run_notes": notes,
        "errors": errors,
    }
