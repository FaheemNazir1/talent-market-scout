"""fetch_postings: the model calls the search tool, Python runs every approved title."""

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

    # 2. Python searches every approved title, in plan order (the role first). The model's
    #    calls cannot drop one, and a title it adds is not approved, so it is not searched.
    proposed = [str(call["args"].get("what", "")) for call in calls]
    asked = [t.lower() for t in proposed]
    titles = pending
    missed = [t for t in pending if t.lower() not in asked]
    extra = [t for t in proposed if t.lower() not in [p.lower() for p in pending]]
    if missed == pending:
        notes.append("The model made no usable tool call, so Python searched the planned titles.")
    elif missed:
        notes.append(f"The model left out {missed}; Python searched them too.")
    if extra:
        notes.append(f"The model also proposed {extra}: not approved, so not searched.")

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
