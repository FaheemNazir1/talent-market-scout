from scout.processing import dedupe, is_relevant, normalise, useful_keywords


def raw(job_id, title="Data Analyst", company="Acme", url=None, city="Pune", desc="Build SQL reports."):
    return {"id": job_id, "title": title, "company": {"display_name": company},
            "location": {"display_name": city}, "redirect_url": url or f"http://x/{job_id}",
            "description": desc}


def test_dedupe_by_id_url_and_guess_rule():
    rows = [raw("1"),
            raw("1", company="Other"),                    # same id
            raw("2", company="B", url="http://x/1?se=9"),  # same URL without query
            raw("3"),                                     # same company+title+location+description
            raw("4", city="Delhi")]                       # different city: kept
    assert [p["job_id"] for p in dedupe([normalise(r) for r in rows])] == ["1", "4"]


def test_guess_rule_needs_the_same_description():
    rows = [raw("1", desc="Build SQL reports."),
            raw("2", desc="build  SQL reports"),      # same after normalising: merged
            raw("3", desc="Own the pricing models."),  # different text: kept
            raw("4", desc=""), raw("5", desc="")]      # no text to compare: kept
    assert [p["job_id"] for p in dedupe([normalise(r) for r in rows])] == ["1", "3", "4", "5"]


def test_relevance_matches_whole_words():
    assert is_relevant("Senior Data-Analyst (SQL)", ["data analyst"])
    assert not is_relevant("Data Analytics Lead", ["data analyst"])
    assert is_relevant("Analyst - Data", ["data analyst"])
    assert not is_relevant("Sales Executive", ["data analyst"])
    assert is_relevant("Software Engineers wanted", ["engineer"])
    assert not is_relevant("Engineering Manager", ["engineer"])


def test_bare_generic_keyword_is_dropped_unless_it_is_the_role():
    keywords = ["Data Analyst", "Analyst", "Engineers"]
    assert useful_keywords(keywords, "Data Analyst") == ["Data Analyst"]
    assert useful_keywords(["Engineer"], "Engineer") == ["Engineer"]


def test_words_in_any_order_and_development_means_developer():
    for title in ["Full Stack .NET Developer", "Full-Stack Web Developer", "Fullstack Developer",
                  "Software Development Engineer (React/.NET)"]:
        assert is_relevant(title, ["Full Stack Developer", "Software Developer"], "Software Engineer")


def test_managers_instructors_and_training_adverts_are_removed():
    for title in ["Software Development Manager", "Software Development Instructor",
                  "Software Development Career Training Program", "Director of Software Development"]:
        assert not is_relevant(title, ["Software Developer"], "Software Engineer")
    assert is_relevant("Senior Product Manager", ["Product Manager"], "Product Manager")


def test_engineer_and_developer_are_the_same_word():
    assert is_relevant("Senior Full Stack .NET Engineer", ["Full Stack Developer"], "Software Engineer")
    assert is_relevant("Software Developer II", ["Software Engineer"], "Software Engineer")
    assert not is_relevant("Software Engineering Manager", ["Software Engineer"], "Software Engineer")
