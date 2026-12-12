"""broaden_search: the model proposes related titles, Python decides which to accept."""
from scout import adzuna, plan_cache
from scout.approve import EDITED_NOTE
from scout.llm import get_structured_llm
from scout.processing import clean_text
from scout.schemas import RelatedTitles

NEW_TITLES_PER_RETRY = 2          # each title can cost one Adzuna call
LEVEL_WORDS = {"i", "ii", "iii", "senior", "junior", "lead", "intern", "trainee"}
SAME_NOUN = {"developer": "engineer", "programmer": "engineer"}


def job_noun(title):
    """The word that says what the job is: 'Senior Data Analyst II' -> 'analyst'."""
    words = [w for w in clean_text(title).split() if w not in LEVEL_WORDS]
    if not words:
        return None
    noun = words[-1].rstrip("s")
    return SAME_NOUN.get(noun, noun)


def accept_titles(role, proposed, already):
    """Same job family = same job noun. Skip repeats. Keep at most 2."""
    seen = {clean_text(t) for t in already}
    accepted = []
    for title in proposed:
        title = title.strip()
        if job_noun(title) == job_noun(role) and clean_text(title) not in seen:
            seen.add(clean_text(title))
            accepted.append(title)
    return accepted[:NEW_TITLES_PER_RETRY]


def broaden_search(state):
    role, location, country = state["role"], state["location"], state["country"]
    retry = state.get("retry_count", 0) + 1
    titles = state.get("search_titles", [])
    errors = []

    # cached like the plan, so a repeated run asks Adzuna for the same titles
    key = f"{role} retry{retry}"
    cached = plan_cache.load(key, location, country)
    if cached:
        proposed = cached["titles"]
    else:
        prompt = (f"Too few job postings were found for '{role}' in {location}. Suggest 5 "
                  f"other job titles for the same kind of work. Do not repeat: {titles}")
        try:
            proposed = get_structured_llm(RelatedTitles).invoke(prompt).titles
            # suggestions asked for with edited titles are not saved for other runs
            if not any(n.startswith(EDITED_NOTE) for n in state.get("run_notes", [])):
                plan_cache.save(key, location, country, {"titles": proposed})
        except Exception as e:
            proposed = []
            errors.append(f"Model call failed in broaden_search: {type(e).__name__}")

    # never add more titles than the run can still afford to search
    new = accept_titles(role, proposed, titles)[:adzuna.calls_left_in_run()]
    rejected = [t for t in proposed if t not in new]
    notes = [f"Retry {retry}: added {new or 'no titles'}; not used: {rejected or 'none'}."]
    if new:
        notes.append(f"Plan: titles added by retry {retry} ({', '.join(new)}) "
                     "were not sent for approval.")
    return {
        "retry_count": retry,            # counts up even if nothing was accepted
        "search_titles": titles + new,
        "title_keywords": state.get("title_keywords", []) + new,
        "run_notes": notes,
        "errors": errors,
    }
