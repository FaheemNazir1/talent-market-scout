"""Build both sample briefs from the saved fixtures. Never calls Adzuna live.

The request and the search title are fixed here to match the fixtures;
everything after that (fetch, clean, analyse, brief) is the real graph.
"""
import os

os.environ["ADZUNA_MODE"] = "replay"

from scout.graph import build_graph   # noqa: E402

SAMPLES = [
    ("Data Analyst", "Bangalore", "in", "INR", ["Data Analyst"]),
    ("Engineer", "Texas", "us", "USD", ["Engineer", "Software Engineer", "Systems Engineer"]),
]

for role, location, country, currency, keywords in SAMPLES:
    graph = build_graph(
        parse_request=lambda s: {"is_clear": True, "role": role, "location": location,
                                 "country": country, "currency": currency},
        plan_search=lambda s: {"search_titles": [role], "title_keywords": keywords,
                               "target_count": 30})
    state = graph.invoke({"user_query": f"{role}, {location}"},
                         {"configurable": {"thread_id": role}})
    print(state.get("markdown") or state["stop_reason"])   # no saved data: say so
