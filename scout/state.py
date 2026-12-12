"""The shared notebook every node reads and writes. Nodes return only what they change."""
import operator
from typing import Annotated, Optional, TypedDict


class ScoutState(TypedDict, total=False):
    # request
    user_query: str
    role: Optional[str]
    location: Optional[str]      # exactly what we send to Adzuna as `where`
    country: Optional[str]       # Adzuna code: in, us or gb
    currency: Optional[str]
    seniority: Optional[str]
    remote: Optional[bool]
    # clarify
    is_clear: bool
    questions: list[str]
    answers: Optional[dict]      # {question: answer}
    clarify_rounds: int
    stop_reason: Optional[str]    # set when the run cannot continue
    # plan
    search_titles: list[str]
    title_keywords: list[str]
    target_count: int
    # postings
    raw_postings: Annotated[list[dict], operator.add]   # append only
    postings: list[dict]                                # recomputed after every fetch
    searches: Annotated[list[dict], operator.add]       # title, total_matches, retrieved_at
    data_quality: dict
    # retry
    tried_titles: list[str]
    retry_count: int
    # analysis and output
    demand: dict
    salary: dict
    skills: dict
    brief: dict
    markdown: str
    # notes
    run_notes: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
