"""process_postings: pure Python. Normalise, deduplicate, relevance-filter."""
import re

from scout.nodes import is_generic
from scout.routing import too_few, why_no_retry

SALARY_NOTE = "Assumption: Adzuna gives no salary period, so salaries are treated as annual."
DEDUPE_NOTE = ("Heuristic: postings with the same company, title, location and description "
               "are counted once; two real openings could be merged.")


def clean_text(text):
    """Lower case, punctuation removed, single spaces."""
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", (text or "").lower()).split())


def normalise(raw):
    """One Adzuna result -> one flat record."""
    location = raw.get("location") or {}
    return {
        "job_id": str(raw.get("id") or ""),
        "title": raw.get("title") or "",
        "company": (raw.get("company") or {}).get("display_name"),
        "location": location.get("display_name"),
        "area": location.get("area", []),
        "description": raw.get("description") or "",
        "created": raw.get("created"),
        "url": raw.get("redirect_url") or "",
        "salary_min": raw.get("salary_min"),
        "salary_max": raw.get("salary_max"),
        "salary_is_predicted": str(raw.get("salary_is_predicted")) == "1",
        "search_title": raw.get("search_title"),
    }


def dedupe(postings):
    """Same job id, then same URL, then same company+title+location+description (a guess)."""
    seen, unique = set(), []
    for p in postings:
        keys = []
        if p["job_id"]:
            keys.append(("id", p["job_id"]))
        if p["url"]:
            keys.append(("url", p["url"].split("?")[0]))
        if p["company"] and p["title"] and p["description"]:
            keys.append(("guess", clean_text(p["company"]), clean_text(p["title"]),
                         clean_text(p["location"]), clean_text(p["description"])))
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        unique.append(p)
    return unique


# a title with one of these is not the job itself (managers, trainers, training adverts)
EXCLUDE_WORDS = {"instructor", "trainer", "teacher", "facilitator", "training",
                 "manager", "director", "supervisor"}
SAME_WORD = {"development": "engineer", "developer": "engineer"}


def title_words(text):
    words = {SAME_WORD.get(w, w) for w in clean_text(text).split()}
    return words | {"full", "stack"} if "fullstack" in words else words


def is_relevant(title, keywords, role=None):
    """True if ALL words of any keyword are in the title, in any order, plural "s" allowed.
    Titles with an excluded word are dropped, unless the role itself has that word.
    No keywords = keep all."""
    words = title_words(title)
    if (words & EXCLUDE_WORDS) - title_words(role or ""):
        return False
    if not keywords:
        return True
    return any(all(w in words or f"{w}s" in words for w in title_words(k)) for k in keywords)


def useful_keywords(keywords, role):
    """Drop a bare word like "Analyst" (it would keep any analyst), unless it is the role."""
    role = clean_text(role)
    return [k for k in keywords if not is_generic(k) or clean_text(k) == role]


def process_postings(state):
    raw = state.get("raw_postings", [])
    unique = dedupe([normalise(r) for r in raw])     # always rebuilt from ALL raw results
    keywords = useful_keywords(state.get("title_keywords", []), state.get("role"))
    relevant = [p for p in unique if is_relevant(p["title"], keywords, state.get("role"))]
    quality = {
        "fetched": len(raw),
        "duplicates_removed": len(raw) - len(unique),
        "irrelevant_removed": len(unique) - len(relevant),
        "kept": len(relevant),
        "avg_description_length": (round(sum(len(p["description"]) for p in relevant) / len(relevant))
                                   if relevant else 0),
    }
    searches = state.get("searches", [])
    # the first search is the role itself, so its total describes the request
    quality["total_matches"] = searches[0]["total_matches"] if searches else None
    quality["retrieved_at"] = max((s["retrieved_at"] for s in searches if s["retrieved_at"]),
                                  default=None)
    notes = [n for n in (SALARY_NOTE, DEDUPE_NOTE) if n not in state.get("run_notes", [])]
    result = {"postings": relevant, "data_quality": quality, "run_notes": notes}
    # a router cannot write state, so the limited-data note is added here
    reason = why_no_retry(state)
    if reason and too_few({**state, "postings": relevant}):
        notes.append(f"Limited data: {len(relevant)} relevant postings "
                     f"(target {state['target_count']}), no more searching {reason}.")
    return result
