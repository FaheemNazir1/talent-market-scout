"""The only file that talks to Adzuna.

Order for every request:
  1. replay mode (the DEFAULT) -> read tests/fixtures, never touch the network
  2. disk cache   -> raw_cache/, costs 0 calls
  3. live call    -> only if both budgets allow it
"""
import json
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from scout import mode

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "raw_cache"
FIXTURE_DIR = ROOT / "tests" / "fixtures"
LOCAL_DIR = ROOT / "local_fixtures"       # more saved responses, git-ignored
COUNTER_FILE = ROOT / ".adzuna_calls.json"   # git-ignored

ACCOUNT_TOTAL = 25      # calls on the pending-activation account
DEV_HARD_STOP = 17      # leaves 8 calls for the interview
RUN_LIMIT = 6           # live calls allowed in one agent run
RESULTS_PER_PAGE = 50

MAX_RETRIES = 2         # extra attempts after a timeout, 429 or 5xx (3 calls at most)
BACKOFF_SECONDS = 1     # waits 1, then 2 seconds

_run_calls = 0          # live calls made in this run


class BudgetExceeded(Exception):
    pass


class AdzunaError(RuntimeError):
    """This search failed. It is recorded and the run continues."""


class ConfigError(Exception):
    """The keys are wrong or missing. No search can work, so the run stops."""


def reset_run():
    """Call at the start of each agent run."""
    global _run_calls
    _run_calls = 0


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _filename(what, where, country, page):
    return f"{_slug(country)}__{_slug(what)}__{_slug(where)}__p{page}.json"


def _live_calls_used():
    if COUNTER_FILE.exists():
        return json.loads(COUNTER_FILE.read_text())["live_calls"]
    return 0


def _bump_counter():
    COUNTER_FILE.write_text(json.dumps({"live_calls": _live_calls_used() + 1}))


def calls_remaining():
    """How many live calls development may still make."""
    return DEV_HARD_STOP - _live_calls_used()


def search(what, where, country, page=1):
    """Return {'request', 'status', 'headers', 'body', 'source'}."""
    name = _filename(what, where, country, page)

    # 1. replay mode: fixtures only, unless ADZUNA_MODE=live is set on purpose
    if not mode.is_live():
        path = FIXTURE_DIR / name
        if not path.exists():
            path = LOCAL_DIR / name
        if not path.exists():
            raise FileNotFoundError(f"No fixture {name} (replay mode)")
        return {**json.loads(path.read_text()), "source": "fixture"}

    # 2. disk cache
    path = CACHE_DIR / name
    if path.exists():
        return {**json.loads(path.read_text()), "source": "cache"}

    # 3. live call
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        raise ConfigError("ADZUNA_APP_ID or ADZUNA_APP_KEY is missing from .env.")
    url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": RESULTS_PER_PAGE,
        "what": what,
        "where": where,
        "content-type": "application/json",
    }
    resp, body = _get_with_retries(url, params)
    result = {
        "request": {"what": what, "where": where, "country": country, "page": page},
        "status": resp.status_code,
        "headers": dict(resp.headers),
        "body": body,
    }
    CACHE_DIR.mkdir(exist_ok=True)       # only good responses reach this line
    # Adzuna repeats the app id inside every redirect_url: remove it before saving
    path.write_text(json.dumps(result, indent=2).replace(app_id, "APP_ID"))
    return {**result, "source": "live"}


def _spend_one_call():
    """Both budgets are checked here, in Python. Every attempt costs a call, retries too."""
    global _run_calls
    if _live_calls_used() >= DEV_HARD_STOP:
        raise BudgetExceeded(f"Dev hard stop reached ({DEV_HARD_STOP} live calls).")
    if _run_calls >= RUN_LIMIT:
        raise BudgetExceeded(f"Run limit reached ({RUN_LIMIT} live calls).")
    print(f"[adzuna] LIVE call. Used {_live_calls_used()}/{DEV_HARD_STOP} dev calls, "
          f"{calls_remaining()} left before the stop ({ACCOUNT_TOTAL - _live_calls_used()} on account).")
    _bump_counter()          # count before the request: a failed call may still be charged
    _run_calls += 1


def _get_with_retries(url, params):
    """Return (response, json body) for a 200. Error messages never include the URL or keys."""
    for attempt in range(MAX_RETRIES + 1):
        _spend_one_call()
        try:
            resp = requests.get(url, params=params, timeout=20)
        except requests.Timeout:
            problem = "timeout"
        except requests.RequestException as e:
            # do not re-raise e: its text contains the URL with the key
            raise AdzunaError(f"Network error calling Adzuna ({type(e).__name__})") from None
        else:
            if resp.status_code in (401, 403):
                raise ConfigError(f"Adzuna rejected the keys (HTTP {resp.status_code}). "
                                  "Check ADZUNA_APP_ID and ADZUNA_APP_KEY in .env.")
            if resp.status_code == 200:
                try:
                    return resp, resp.json()
                except ValueError:
                    raise AdzunaError("Adzuna sent a reply that is not JSON") from None
            problem = f"HTTP {resp.status_code}"
            if resp.status_code != 429 and resp.status_code < 500:
                raise AdzunaError(f"Adzuna returned {problem}")
        if attempt < MAX_RETRIES:
            time.sleep(BACKOFF_SECONDS * 2 ** attempt)
    raise AdzunaError(f"Adzuna still failing after {MAX_RETRIES} retries ({problem})")


def has_saved(what, where, country):
    """Is there a saved response replay mode could use for this search?"""
    name = _filename(what, where, country, 1)
    return (FIXTURE_DIR / name).exists() or (LOCAL_DIR / name).exists()


def calls_left_in_run():
    """How many more searches this run can afford."""
    left = RUN_LIMIT - _run_calls
    if mode.is_live():
        left = min(left, calls_remaining())     # the development stop applies too
    return max(0, left)
