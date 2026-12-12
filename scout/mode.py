"""Live or replay. Every part of the agent asks here."""
import os
from contextvars import ContextVar

# The web page sets this for one visitor's run. A context variable belongs to that run only,
# so one visitor switching to live does not switch anyone else.
_chosen = ContextVar("live_mode", default=None)


def set_live(live):
    _chosen.set(live)


def is_live():
    """The page's choice if there is one, else ADZUNA_MODE (replay unless it says live)."""
    chosen = _chosen.get()
    if chosen is None:
        return os.getenv("ADZUNA_MODE", "replay") == "live"
    return chosen
