"""approve_plan: the second pause. The user checks the search titles before any search."""
import re

from langgraph.types import interrupt

from scout import mode

MAX_TITLES = 3
MAX_LENGTH = 60
APPROVED_NOTE = "Plan: the search titles were approved"
EDITED_NOTE = "Plan: the search titles were edited"


def clean_titles(reply, role, original):
    """The titles to search, worked out from the user's reply. Python decides, not the model.

    reply: "ok" or empty keeps the titles; a list, or text split by commas or new lines,
    replaces them. If nothing usable is left, the original titles are kept.
    """
    if reply is None or (isinstance(reply, str) and reply.strip().lower() in ("", "ok")):
        return original
    parts = reply if isinstance(reply, list) else re.split(r"[,\n]", str(reply))

    titles = []
    for part in parts:
        title = " ".join(str(part).split())              # strip and single spaces
        usable = len(title) <= MAX_LENGTH and re.search(r"[a-z0-9]", title, re.IGNORECASE)
        if usable and title.lower() not in [t.lower() for t in titles]:
            titles.append(title)
    if not titles:
        return original

    # the role the user asked for always comes first
    others = [t for t in titles if t.lower() != role.lower()]
    return ([role] + others)[:MAX_TITLES]


def approve_plan(state):
    """Pause until the user approves. No Adzuna call, and nothing happens before interrupt():
    on resume LangGraph runs this function again from the top."""
    titles = state.get("search_titles", [])
    if not titles:
        return {}                                        # nothing to approve

    live = mode.is_live()
    message = ("Check the job titles before searching. " +
               ("You can edit them: the role stays first, at most 3 titles. "
                "Each search can use an Adzuna call."
                if live else "Saved mode: these titles cannot be edited."))
    reply = interrupt({"type": "approve_plan", "titles": titles, "allow_edit": live,
                       "message": message})

    # in saved mode an edit is ignored here, not just hidden on the page
    approved = clean_titles(reply, state["role"], titles) if live else titles
    if approved == titles:
        return {"run_notes": [f"{APPROVED_NOTE}: {', '.join(titles)}."]}
    return {
        "search_titles": approved,
        "title_keywords": approved,      # or the title filter would drop the new titles' postings
        "run_notes": [f"{EDITED_NOTE}. Searching: {', '.join(approved)}."],
    }
