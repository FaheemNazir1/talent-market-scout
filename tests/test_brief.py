from scout import analysis, brief, report
from scout.brief import confidence, numbers_in, outlook, write_brief
from scout.schemas import DraftBrief, DraftInsight


def test_confidence_rules():
    level = lambda *a, **k: confidence(*a, **k)[0]
    assert level(30, 0.5) == "High"
    assert level(29, 1.0) == "Medium"
    assert level(40, 0.4) == "Medium"                     # partial coverage
    assert level(40, 1.0, cut_text=True) == "Medium"
    assert level(9, 1.0) == "Low"
    assert level(100, 1.0, about_change=True) == "Low"
    assert level(19, 0.5, concentrated=True) == "Low"     # one step down


def demand(total, recent, employers, top3, n=40):
    return {"status": "ok", "postings": n, "total_matches": total,
            "last_30_days": round(recent * n), "employers": employers, "top_3_share": top3}


def test_outlook_rules():
    label = lambda *a, **k: outlook(demand(*a, **k))[0]
    assert label(60_000, 0.9, 20, 0.4) == "Hard to fill"     # heavy, recent, many employers
    assert label(60_000, 0.9, 5, 0.9) == "Competitive"       # heavy but only a few hirers
    assert label(60_000, 0.2, 20, 0.4) == "Competitive"      # not recent
    assert label(600, 0.2, 40, 0.1) == "Competitive"         # many employers, same profile
    assert label(100, 0.9, 8, 0.5) == "Favourable"           # tiny market
    assert label(600, 0.2, 8, 0.5) == "Favourable"           # few new, few employers
    assert label(60_000, 0.9, 8, 0.5, n=9) == "Competitive"  # too small to judge
    assert "600 matching postings" in outlook(demand(600, 0.2, 8, 0.5))[1]


def test_recency_is_counted_from_retrieval_time():
    rows = [{"job_id": "1", "company": "A", "created": "2020-03-01T00:00:00Z"}]
    out = analysis.analyse_demand(rows, {"retrieved_at": "2020-03-05T00:00:00+00:00"})
    assert (out["last_7_days"], out["last_30_days"]) == (1, 1)


def test_advice_uses_only_metrics():
    salary = {"status": "ok", "usable": 9, "p25": 100, "p75": 200, "concentrated": False}
    text = brief.advise(["SQL"], salary, demand(600, 0.5, 8, 0.5), "INR")
    assert text == ("Lead with SQL, the skills named most often. Benchmark pay against INR 100 to 200. "
                    "20 of the 40 retrieved postings are from the last 30 days.")


def test_skill_names_are_written_properly():
    names = [analysis.display_name(s, [s.title()]) for s in ["sql", "python", "excel", "power bi"]]
    assert names == ["SQL", "Python", "Excel", "Power BI"]


def test_one_employer_salary_warning():
    rows = [{"job_id": str(i), "company": c, "salary_min": v, "salary_max": v}
            for i, (c, v) in enumerate([("Big", 200), ("Big", 200), ("Big", 200), ("A", 90), ("B", 110)])]
    out = analysis.analyse_salary(rows, "USD")
    assert out["concentrated"] and out["largest_employer_share"] == 0.6
    assert (out["median"], out["median_without_largest"]) == (200, 100)
    assert "Big supplies 3 of the 5" in out["warning"]


def test_numbers_keep_their_units():
    assert numbers_in("INR 900,000, 31 percent and 230k") == {"900000", "31%", "230k"}


STATE = {
    "role": "Data Analyst", "location": "Pune", "currency": "INR",
    "postings": [{}] * 40, "raw_postings": [{}] * 40,
    "demand": {"status": "ok", "postings": 40, "last_7_days": 2, "last_30_days": 9, "no_date": 0,
               "employers": 30, "top_employers": [("Test Co", 3)], "top_3_share": 0.2},
    "salary": {"status": "failed", "error": "boom"},
    "skills": {"status": "ok", "limited": True, "warning": "Skills are limited.",
               "postings_with_text": 40, "postings_naming_a_skill": 4,
               "skills": [{"skill": "autocad", "postings": 1, "share": 0.02, "job_ids": ["1"]}]},
}


class Fake:
    calls = 0

    def __init__(self, statement):
        self.statement = statement

    def invoke(self, prompt):
        Fake.calls += 1
        return DraftBrief(summary="From the postings retrieved. Two sentences.", job_title="Data Analyst",
                          insights=[DraftInsight(fact_id="demand", statement=self.statement)])


def test_invented_number_is_retried_once_then_rejected(monkeypatch):
    Fake.calls = 0
    monkeypatch.setattr(brief, "get_structured_llm", lambda s: Fake("There are 500 postings."))
    out = write_brief(STATE)["brief"]
    assert Fake.calls == 2
    assert "500" not in out["insights"][0]["statement"]
    assert any("text was not used" in w for w in out["run_notes"]["warnings"])


def test_failed_and_limited_sections_are_said_plainly(monkeypatch):
    monkeypatch.setattr(brief, "get_structured_llm", lambda s: Fake("Among 40 postings, 9 are recent."))
    out = write_brief(STATE)["brief"]
    assert out["sections_unavailable"] == ["salary"]
    assert out["recommendations"]["salary_band"] is None
    assert out["recommendations"]["lead_skills"] == []
    assert any("unavailable or limited" in i["statement"] for i in out["insights"])


def test_report_says_when_nothing_was_retrieved():
    empty = {**STATE, "postings": [], "raw_postings": [], "demand": {"status": "no_data"},
             "salary": {"status": "no_data"}, "skills": {"status": "no_data"}}
    markdown = report.to_markdown({**empty, **write_brief(empty)})
    assert "No postings were retrieved." in markdown and "Recency is counted" not in markdown
