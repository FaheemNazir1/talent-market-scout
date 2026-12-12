"""Saves each search plan on disk, so the same request reuses the same titles."""
import json
import re
from pathlib import Path

from scout import adzuna, mode

PLAN_DIR = Path(__file__).resolve().parent.parent / "raw_cache" / "plans"   # git-ignored


def _path(role, location, country):
    parts = [re.sub(r"[^a-z0-9]+", "-", str(p).lower()).strip("-") for p in (country, role, location)]
    return PLAN_DIR / ("__".join(parts) + ".json")


def load(role, location, country):
    path = _path(role, location, country)
    saved = adzuna.LOCAL_DIR / "plans" / path.name      # the plans the samples were made with
    if not mode.is_live() and saved.exists():
        path = saved
    return json.loads(path.read_text()) if path.exists() else None


def save(role, location, country, plan):
    PLAN_DIR.mkdir(parents=True, exist_ok=True)
    _path(role, location, country).write_text(json.dumps(plan, indent=2))
