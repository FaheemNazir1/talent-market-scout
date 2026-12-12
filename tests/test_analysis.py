import threading

from scout import analysis
from scout.schemas import PostingSkills, SkillBatch


def posting(job_id, low=None, high=None, predicted=False, text="SQL and Microsoft Excel. Excel daily."):
    return {"job_id": job_id, "title": "Data Analyst", "company": "Test Co", "description": text,
            "created": None, "salary_min": low, "salary_max": high, "salary_is_predicted": predicted}


def test_salary_median_and_middle_50_percent():
    rows = [posting("1", 5, 15), posting("2", 15, 25), posting("3", 25, 35), posting("4", 35, 45),
            posting("5", 900, 900, predicted=True),     # ignored
            posting("6", 100, None)]                    # ignored, not treated as zero
    out = analysis.analyse_salary(rows, "INR")
    assert (out["p25"], out["median"], out["p75"]) == (17.5, 25.0, 32.5)
    assert (out["usable"], out["predicted_excluded"], out["missing"]) == (4, 1, 1)
    assert out["disclosure_rate"] == 0.67 and out["few_salaries"]


def test_skill_is_counted_once_per_posting():
    rows = [posting("1"), posting("2")]
    found = {"1": ["Excel", "Microsoft Excel", "excel", "SQL"], "2": ["SQL", "Tableau"], "99": ["SQL"]}
    job_ids, rejected, _ = analysis.count_skills(rows, found)
    assert job_ids == {"excel": {"1"}, "sql": {"1", "2"}}
    assert rejected == 1                                # "Tableau" is not in the text


def test_failed_skills_do_not_stop_the_other_sections(monkeypatch):
    class Broken:
        def invoke(self, prompt):
            raise ValueError("bad output")

    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: Broken())
    out = analysis.analyse_market({"postings": [posting("1", 10, 20)], "currency": "INR"})
    assert out["skills"]["status"] == "failed"
    assert out["demand"]["status"] == out["salary"]["status"] == "ok"


def test_skills_are_read_in_batches_of_50(monkeypatch):
    calls = []

    class Fake:
        def invoke(self, prompt):
            ids = [line.split(": ")[1] for line in prompt.splitlines() if line.startswith("job_id: ")]
            calls.append(len(ids))
            return SkillBatch(postings=[PostingSkills(job_id=i, skills=["SQL"]) for i in ids])

    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: Fake())
    out = analysis.analyse_skills([posting(str(i)) for i in range(120)])
    assert sorted(calls) == [20, 50, 50] and out["skills"][0]["postings"] == 120


def test_c_slash_cpp_is_two_skills_and_names_are_proper():
    rows = [posting("1", text="C/C++, .NET, RESTful APIs, AI and cloud native apps")]
    found = {"1": ["C/C++", ".NET", "RESTful APIs", "AI", "cloud native"]}
    job_ids, rejected, spellings = analysis.count_skills(rows, found)
    names = sorted(analysis.display_name(n, spellings[n]) for n in job_ids)
    assert names == [".NET", "AI", "C", "C++", "Cloud native", "REST APIs"] and rejected == 0


def test_batches_are_sent_at_the_same_time(monkeypatch):
    all_three = threading.Barrier(3, timeout=5)     # breaks unless 3 calls wait together

    class Fake:
        def invoke(self, prompt):
            all_three.wait()
            return SkillBatch(postings=[])

    monkeypatch.setattr(analysis, "get_structured_llm", lambda schema: Fake())
    out = analysis.analyse_skills([posting(str(i)) for i in range(120)])
    assert out["failed_batches"] == []
