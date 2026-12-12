"""The jobs tool the model is allowed to call."""
from email.utils import parsedate_to_datetime
from typing import Annotated

from langchain_core.tools import InjectedToolArg, tool

from scout import adzuna


@tool
def search_jobs(
    what: str,
    where: Annotated[str, InjectedToolArg],
    country: Annotated[str, InjectedToolArg],
) -> dict:
    """Search real job postings for one job title. Call once per title.

    Args:
        what: the job title to search for
    """
    # where and country are filled in by Python from state, never by the model
    r = adzuna.search(what, where, country, page=1)
    date = r.get("headers", {}).get("Date")          # when Adzuna answered, kept in the cache
    return {"results": r["body"]["results"], "source": r["source"],
            "total_matches": r["body"].get("count"),
            "retrieved_at": parsedate_to_datetime(date).isoformat() if date else None}
