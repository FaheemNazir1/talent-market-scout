"""What replay mode can do, worked out from the saved responses that are actually present."""
import json

from scout import adzuna, plan_cache
from scout.nodes import is_generic
from scout.processing import clean_text

NO_SAVED_ANSWER = ("No saved data for that answer. Use the suggested answers, "
                   "or switch to live mode.")
SUGGESTION_NOTE = ("Only these suggested answers have saved data here, "
                   "so use them each time you are asked.")

PLACE_WORDS = {"city", "location", "where"}              # a question about the place
ROLE_WORDS = {"role", "type", "kind", "discipline", "title"}    # a question about the job


def _words(text):
    """Lower case, no punctuation, without "in": "Data Analyst in Bangalore" = "... , Bangalore"."""
    return " ".join(w for w in clean_text(text).split() if w != "in")


def _searches(folder):
    """(role, location, country) of every saved response in one folder, read from its file name."""
    found = []
    for path in sorted(folder.glob("*__p1.json")):
        country, role, location, _ = path.stem.split("__")
        found.append((role.replace("-", " ").title(), location.replace("-", " ").title(), country))
    return found


def _find(query):
    """The saved search that a request such as "Engineer, Texas" names, or None."""
    for role, location, country in _searches(adzuna.FIXTURE_DIR) + _searches(adzuna.LOCAL_DIR):
        if _words(f"{role} {location}") == _words(query):
            return role, location, country
    return None


def examples():
    """Requests offered as buttons: the searches in tests/fixtures/, else in local_fixtures/."""
    found = _searches(adzuna.FIXTURE_DIR) or _searches(adzuna.LOCAL_DIR)
    return [f"{role}, {location}" for role, location, _ in found]


def has_saved_data(query):
    """Checked BEFORE the graph starts, so no model call is spent on an unsaved request."""
    return _find(query) is not None


def suggested_answers(query):
    """{"role": ..., "location": ...} that lead to saved data for this request, or None.

    A saved plan is preferred, but only if EVERY search in it has a saved response.
    Otherwise the answers are the request's own saved search.
    """
    found = _find(query)
    if not found:
        return None
    role, location, country = found
    for folder in (adzuna.LOCAL_DIR / "plans", plan_cache.PLAN_DIR):
        for path in sorted(folder.glob("*.json")):
            plan_country, role_slug, location_slug = path.stem.split("__")
            if plan_country != country or "retry" in role_slug:
                continue
            titles = json.loads(path.read_text()).get("search_titles", [])
            place = location_slug.replace("-", " ").title()
            if titles and all(adzuna.has_saved(t, place, country) for t in titles):
                return {"role": titles[0], "location": place}
    return {"role": role, "location": location}


def saved_summary():
    """One sentence naming what replay mode can run with the files present."""
    items = []
    for example in examples():
        answers = suggested_answers(example)
        text = f"'{example}'"
        # say what to answer if the agent is going to ask, or if the answers differ
        role = example.split(",")[0]
        if is_generic(role) or _words(f"{answers['role']} {answers['location']}") != _words(example):
            text += f" (answering '{answers['role']}' and '{answers['location']}' when asked)"
        items.append(text)
    if not items:
        return "No saved responses are present, so replay mode cannot run any search."
    return f"Replay mode here can run {' or '.join(items)}."


def message():
    """Shown for a request with nothing saved."""
    return (f"Replay mode has no saved data for this request. {saved_summary()} "
            "Switch to live mode to search others (this uses Adzuna calls).")


def no_saved_data(role, location):
    """Shown when the planned searches (after any answers) have nothing saved."""
    return (f"Replay mode has no saved data for '{role}' in '{location}'. {saved_summary()} "
            "Switch to live mode to search others (this uses Adzuna calls).")


def suggestion_for(question, suggested):
    """The text to offer under one question: the role, the location, or both."""
    words = set(clean_text(question).split())
    parts = []
    if words & ROLE_WORDS or not words & PLACE_WORDS:
        parts.append(suggested["role"])
    if words & PLACE_WORDS:
        parts.append(suggested["location"])
    return " in ".join(parts)


def answers_match(answers, suggested):
    """True if every typed answer is the suggested one (capitals and punctuation ignored)."""
    return all(_words(text) == _words(suggestion_for(question, suggested))
               for question, text in answers.items())
