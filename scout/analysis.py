"""analyse_market: Python does all the counting and maths. The model only reads out skills."""
from collections import Counter
from datetime import datetime, timedelta, timezone

import numpy as np
from langchain_core.runnables.config import ContextThreadPoolExecutor

from scout.llm import get_structured_llm
from scout.processing import clean_text
from scout.schemas import SkillBatch

BATCH_SIZE = 50
PARALLEL_BATCHES = 4          # skill batches sent to the model at the same time
FEW_SALARIES = 5
ONE_EMPLOYER_LIMIT = 0.5      # more than this share of salaries = concentrated
MIN_SKILL_COVERAGE = 0.25     # fewer postings naming any skill = skills "limited"

# different spellings of one skill -> one name (keys are lower case, punctuation removed)
ALIASES = {
    "ms excel": "excel", "microsoft excel": "excel", "advanced excel": "excel",
    "powerbi": "power bi", "microsoft power bi": "power bi",
    "structured query language": "sql", "amazon web services": "aws",
    "artificial intelligence": "ai", "ml": "machine learning",
    "js": "javascript", "big query": "bigquery", "elt etl": "etl",
    "dotnet": "net", "dot net": "net",
    "rest api": "rest apis", "restful api": "rest apis", "restful apis": "rest apis",
}
SPLIT = {"c c++": ["c", "c++"], "c and c++": ["c", "c++"]}     # "C/C++" is two skills

# names whose spelling is known. Anything else is shown as the postings write it.
DISPLAY = {
    "ai": "AI", "sql": "SQL", "aws": "AWS", "etl": "ETL", "gis": "GIS", "bim": "BIM",
    "cadd": "CADD", "sas": "SAS", "dax": "DAX", "api": "API", "erp": "ERP", "plc": "PLC",
    "scada": "SCADA", "html": "HTML", "css": "CSS", "llm": "LLM", "nlp": "NLP", "gcp": "GCP",
    "sdlc": "SDLC", "ci cd": "CI/CD", "i c": "I&C", "net": ".NET", "asp net": "ASP.NET",
    "c": "C", "c++": "C++", "c#": "C#", "r": "R", "rest apis": "REST APIs",
    "bigquery": "BigQuery", "power bi": "Power BI", "numpy": "NumPy", "pandas": "pandas",
    "autocad": "AutoCAD", "javascript": "JavaScript", "typescript": "TypeScript",
    "node js": "Node.js", "devops": "DevOps", "hvac repair": "HVAC Repair",
}


def display_name(skill, spellings=()):
    """Known names from DISPLAY; otherwise the most common spelling found in the postings."""
    if skill in DISPLAY:
        return DISPLAY[skill]
    written = Counter(spellings).most_common(1)
    name = written[0][0].strip() if written else skill
    return name[0].upper() + name[1:]


# ---------- demand ----------

def analyse_demand(postings, quality=None):
    """Recency is counted from when the data was retrieved, so results are reproducible."""
    quality = quality or {}
    as_of = quality.get("retrieved_at")
    now = datetime.fromisoformat(as_of) if as_of else datetime.now(timezone.utc)
    dates = [datetime.fromisoformat(p["created"].replace("Z", "+00:00"))
             for p in postings if p.get("created")]
    employers = Counter(p["company"] for p in postings if p.get("company"))
    top = employers.most_common(10)
    return {
        "postings": len(postings),                    # "among the N postings retrieved"
        "total_matches": quality.get("total_matches"),   # Adzuna's count, not capped at 50
        "as_of": now.isoformat(),
        "last_7_days": sum(d >= now - timedelta(days=7) for d in dates),
        "last_30_days": sum(d >= now - timedelta(days=30) for d in dates),
        "no_date": len(postings) - len(dates),
        "employers": len(employers),
        "top_employers": top,
        "top_3_share": round(sum(n for _, n in top[:3]) / len(postings), 2),
        "job_ids": [p["job_id"] for p in postings],
    }


# ---------- salary ----------

def analyse_salary(postings, currency=None):
    usable, predicted, missing = [], 0, 0
    for p in postings:
        if p.get("salary_is_predicted"):
            predicted += 1                            # Adzuna's guess, not the employer's
        elif not p.get("salary_min") or not p.get("salary_max"):
            missing += 1                              # missing pay is never zero
        else:
            employer = p.get("company") or f"unknown {p['job_id']}"   # unknowns are not one employer
            usable.append((p["job_id"], (p["salary_min"] + p["salary_max"]) / 2, employer))
    result = {
        "currency": currency,
        "usable": len(usable),
        "predicted_excluded": predicted,
        "missing": missing,
        "disclosure_rate": round(len(usable) / len(postings), 2),
        "few_salaries": len(usable) < FEW_SALARIES,
        "job_ids": [job_id for job_id, _, _ in usable],
        "concentrated": False,
        "warning": None,
    }
    if usable:
        values = [mid for _, mid, _ in usable]
        p25, median, p75 = np.percentile(values, [25, 50, 75])
        result.update(median=float(median), p25=float(p25), p75=float(p75),
                      lowest=float(min(values)), highest=float(max(values)))

        # how much of the figure comes from one employer?
        name, count = Counter(e for _, _, e in usable).most_common(1)[0]
        others = [mid for _, mid, e in usable if e != name]
        result.update(largest_employer=name,
                      largest_employer_share=round(count / len(usable), 2),
                      median_without_largest=float(np.median(others)) if others else None)
        if count / len(usable) > ONE_EMPLOYER_LIMIT:
            without = (f"{currency} {np.median(others):,.0f}" if others else "not available")
            result["concentrated"] = True
            result["warning"] = (f"{name} supplies {count} of the {len(usable)} usable salaries. "
                                 f"The median is {currency} {median:,.0f} with them and "
                                 f"{without} without them.")
    return result


# ---------- skills ----------

def normalise_skill(skill):
    """One raw skill -> list of skill names (usually one; "C/C++" gives two)."""
    name = clean_text(skill)
    name = ALIASES.get(name, name)
    return SPLIT.get(name, [name])


def extract_batch(batch):
    """Ask the model which skills each posting mentions. One retry."""
    text = "\n\n".join(f"job_id: {p['job_id']}\n{p['title']}\n{p['description']}" for p in batch)
    prompt = ("For each job posting, list the skills and tools written in its text. Copy each "
              "skill's wording from the text. Never add a skill that is not written there.\n\n" + text)
    llm = get_structured_llm(SkillBatch)
    try:
        return llm.invoke(prompt)
    except Exception:
        return llm.invoke(prompt)


def count_skills(postings, found):
    """found = {job_id: [raw skills]}. Each skill counts once per posting."""
    by_id = {p["job_id"]: p for p in postings}
    job_ids, not_in_text, spellings = {}, 0, {}
    for job_id, skills in found.items():
        posting = by_id.get(job_id)
        if posting is None:                           # the model mistyped an id
            continue
        text = f" {clean_text(posting['title'] + ' ' + posting['description'])} "
        for raw in skills:
            if f" {clean_text(raw)} " not in text:    # Python checks the model's claim
                not_in_text += 1
                continue
            for name in normalise_skill(raw):
                job_ids.setdefault(name, set()).add(job_id)
                spellings.setdefault(name, []).append(raw)
    return job_ids, not_in_text, spellings


def analyse_skills(postings):
    with_text = [p for p in postings if p["description"]]
    found, failed = {}, []
    # batches do not depend on each other, so they are sent together
    # this pool passes the live/replay choice on to its threads
    with ContextThreadPoolExecutor(max_workers=PARALLEL_BATCHES) as pool:
        futures = [pool.submit(extract_batch, with_text[start:start + BATCH_SIZE])
                   for start in range(0, len(with_text), BATCH_SIZE)]
    for number, future in enumerate(futures, 1):     # read in order: same result every time
        try:
            reply = future.result()
            found.update({item.job_id: item.skills for item in reply.postings})
        except Exception as e:
            failed.append(f"batch {number} ({type(e).__name__})")
    if failed and not found:
        raise RuntimeError(f"every skill batch failed: {', '.join(failed)}")

    job_ids, not_in_text, spellings = count_skills(with_text, found)
    naming = set().union(*job_ids.values())          # postings that name at least one skill
    top_count = max((len(ids) for ids in job_ids.values()), default=0)
    limited = len(naming) < MIN_SKILL_COVERAGE * len(with_text) or top_count <= 1
    warning = None
    if limited:
        warning = (f"Skills are limited: only {len(naming)} of {len(with_text)} postings name any "
                   f"skill, because descriptions are cut at 500 characters.")
    ranked = sorted(job_ids.items(), key=lambda item: (-len(item[1]), item[0]))
    return {
        "postings_with_text": len(with_text),
        "postings_read": len(set(found) & {p["job_id"] for p in with_text}),
        "rejected_not_in_text": not_in_text,
        "failed_batches": failed,
        "max_confidence": "Medium",                   # descriptions are cut at 500 characters
        "postings_naming_a_skill": len(naming),
        "limited": limited,
        "warning": warning,
        "skills": [{"skill": display_name(name, spellings[name]), "postings": len(ids), "share": round(len(ids) / len(with_text), 2),
                    "job_ids": sorted(ids)} for name, ids in ranked[:15]],
    }


# ---------- the node ----------

def run_section(function, postings, *args):
    """One section failing never stops the others."""
    if not postings:
        return {"status": "no_data", "error": "No relevant postings."}
    try:
        result = function(postings, *args)
    except Exception as e:
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"}
    status = "partial" if result.get("failed_batches") else "ok"
    return {"status": status, "error": None, **result}


def analyse_market(state):
    postings = state.get("postings", [])
    skills = run_section(analyse_skills, postings)
    return {
        "demand": run_section(analyse_demand, postings, state.get("data_quality")),
        "salary": run_section(analyse_salary, postings, state.get("currency")),
        "skills": skills,
        "run_notes": [f"Skill extraction skipped {b}." for b in skills.get("failed_batches", [])],
    }
