"""Fake nodes with hardcoded values. They test the WIRING only, not real parsing."""
from langchain_core.messages import AIMessage
from langgraph.types import interrupt


def parse_request(state):
    if "Texas" in state["user_query"]:
        return {"is_clear": False, "questions": ["Which kind of engineer, and where in Texas?"]}
    return {"is_clear": True, "role": "Data Analyst", "location": "Bangalore",
            "country": "in", "currency": "INR"}


def clarify(state):
    answers = interrupt({"type": "clarify", "questions": state["questions"]})
    return {"answers": answers, "clarify_rounds": state.get("clarify_rounds", 0) + 1}


def merge_answers(state):
    return {"is_clear": True, "role": "Engineer", "location": "Texas",
            "country": "us", "currency": "USD"}


def plan_search(state):
    return {"search_titles": [state["role"]], "target_count": 30,
            "title_keywords": ["data analyst"] if state["country"] == "in" else ["engineer"]}


def no_approval(state):
    """A do-nothing approve_plan, for tests that are not about approval."""
    return {}


class FakeToolModel:
    """Stands in for Gemini: asks for exactly the titles given."""

    def __init__(self, titles):
        self.titles = titles

    def invoke(self, prompt):
        calls = [{"name": "search_jobs", "args": {"what": t}, "id": str(i)}
                 for i, t in enumerate(self.titles)]
        return AIMessage(content="", tool_calls=calls)
