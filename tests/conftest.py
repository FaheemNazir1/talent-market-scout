import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ADZUNA_MODE"] = "replay"      # tests can never spend a live call
os.environ["LIVE_ACCESS_CODE"] = ""       # not taken from the developer's .env


@pytest.fixture(autouse=True)
def no_real_skill_model(monkeypatch):
    """No test calls Gemini for skills, and every test starts a new run."""
    from scout import adzuna, analysis
    from scout.schemas import SkillBatch

    class NoSkills:
        def invoke(self, prompt):
            return SkillBatch(postings=[])

    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: NoSkills())
    adzuna.reset_run()


@pytest.fixture(autouse=True)
def no_real_brief_model(tmp_path, monkeypatch):
    """No test calls Gemini for the brief or writes into output/."""
    from scout import brief, report

    class Offline:
        def invoke(self, prompt):
            raise RuntimeError("offline")

    monkeypatch.setattr(brief, "get_structured_llm", lambda schema: Offline())
    monkeypatch.setattr(report, "OUTPUT_DIR", tmp_path / "output")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    import requests

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(requests, "get", refuse)


@pytest.fixture(autouse=True)
def made_up_fixtures(tmp_path, monkeypatch):
    """Invented postings for the two saved searches, so the tests do not need any Adzuna data
    and pass with or without the files in tests/fixtures/."""
    from scout import adzuna

    folder = tmp_path / "fixtures"
    folder.mkdir()
    for name, title in [("in__data-analyst__bangalore__p1.json", "Data Analyst"),
                        ("us__engineer__texas__p1.json", "Software Engineer")]:
        results = [{"id": f"{name[:2]}-{i}", "title": title,
                    "company": {"display_name": f"Made Up Company {i}"},
                    "location": {"display_name": "Made Up Place"},
                    "description": f"Invented posting number {i}.",
                    "redirect_url": f"https://example.invalid/{name[:2]}/{i}",
                    "created": "2026-12-01T00:00:00Z", "salary_is_predicted": "0",
                    "salary_min": 500000 + i * 1000, "salary_max": 700000 + i * 1000} for i in range(50)]
        (folder / name).write_text(json.dumps({
            "status": 200, "headers": {"Date": "Sat, 12 Dec 2026 10:00:00 GMT"},
            "body": {"count": 50, "results": results}}))
    monkeypatch.setattr(adzuna, "FIXTURE_DIR", folder)


@pytest.fixture(autouse=True)
def no_local_files(tmp_path, monkeypatch):
    """Tests behave the same on a fresh clone: they never read local_fixtures/."""
    from scout import adzuna, llm
    monkeypatch.setattr(adzuna, "LOCAL_DIR", tmp_path / "local_fixtures")
    monkeypatch.setattr(llm, "CACHE_DIR", tmp_path / "llm_cache")


@pytest.fixture(autouse=True)
def temp_plan_cache(tmp_path, monkeypatch):
    """Tests never read or write the real plan cache."""
    from scout import plan_cache
    monkeypatch.setattr(plan_cache, "PLAN_DIR", tmp_path / "plans")
