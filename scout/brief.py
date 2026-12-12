"""write_brief: Python decides every number, rating and label. The model only writes words."""
import re

from scout.llm import get_structured_llm
from scout.schemas import DraftBrief, Insight, MarketBrief, Recommendations, RunNotes

LEVELS = ["Low", "Medium", "High"]
CHANGE_WORDS = r"\b(increas|decreas|ris(e|es|ing)|grow|declin|trend|surg|drop|fall|up from|down from)"


# ---------- confidence: rules, not the model's feeling ----------

def confidence(behind, coverage, cut_text=False, about_change=False, concentrated=False):
    """Return (level, reason). behind = postings supporting it, coverage = share of the sample."""
    if about_change:
        return "Low", "a claim about change over time, from a single snapshot"
    if behind < 10:
        level, reason = "Low", f"only {behind} postings behind it"
    elif behind < 30:
        level, reason = "Medium", f"{behind} postings behind it"
    elif coverage < 0.5:
        level, reason = "Medium", f"data covers only {coverage:.0%} of the sample"
    elif cut_text:
        level, reason = "Medium", "read from descriptions cut at 500 characters"
    else:
        level, reason = "High", f"{behind} postings, {coverage:.0%} of the sample"
    if concentrated:
        level = LEVELS[max(0, LEVELS.index(level) - 1)]
        reason += "; lowered because one employer supplies most of the salaries"
    return level, reason


# ---------- outlook: rules of thumb (heuristics) ----------
# Favourable  = plenty of talent relative to demand: little hiring activity
# Competitive = many employers after the same profile, or too little data to judge
# Hard to fill = very heavy AND recent demand from many employers

SMALL_SAMPLE = 10         # retrieved postings
LOW_VOLUME = 200          # Adzuna total matches
HEAVY_VOLUME = 10_000
LOW_RECENT = 0.3          # share of retrieved postings from the last 30 days
HIGH_RECENT = 0.6
MANY_EMPLOYERS = 15       # distinct employers among those retrieved
ONE_SIDED = 0.7           # top 3 share this high = really only a few hirers


def outlook(demand):
    """Return (label, one-line reason built from the signals that decided it).

    Postings show advertised demand, NOT how many candidates exist.
    """
    if demand.get("status") != "ok" or demand["postings"] < SMALL_SAMPLE:
        return "Competitive", "too few postings were retrieved to judge demand"
    total, employers, top3 = demand.get("total_matches"), demand["employers"], demand["top_3_share"]
    if total is None:
        return "Competitive", "Adzuna's total match count is missing, so demand cannot be judged"
    recent = demand["last_30_days"] / demand["postings"]
    few_employers = employers < MANY_EMPLOYERS or top3 >= ONE_SIDED
    few_new = total < LOW_VOLUME or recent < LOW_RECENT

    reason = (f"{total:,} matching postings, {recent:.0%} of those retrieved are from the last "
              f"30 days, {employers} employers, top 3 hold {top3:.0%}")
    if total >= HEAVY_VOLUME and recent >= HIGH_RECENT and not few_employers:
        return "Hard to fill", f"Demand is heavy and recent, spread over many employers: {reason}."
    if few_new and few_employers:
        return "Favourable", f"There is little posting activity: {reason}."
    if few_employers:
        return "Competitive", f"A few employers posted most of these: {reason}."
    return "Competitive", f"Many employers are after the same profile: {reason}."


# ---------- advice: written by Python, from metrics only ----------

def advise(skills_to_lead, salary, demand, currency):
    parts = []
    if skills_to_lead:
        parts.append(f"Lead with {', '.join(skills_to_lead)}, the skills named most often.")
    else:
        parts.append("Do not set skill requirements from this data, as too few postings name any.")
    if salary.get("status") == "ok" and salary.get("usable"):
        band = f"{currency} {salary['p25']:,.0f} to {salary['p75']:,.0f}"
        caution = ", with caution because one employer supplies most salaries" if salary["concentrated"] else ""
        parts.append(f"Benchmark pay against {band}{caution}.")
    if demand.get("status") == "ok":
        parts.append(f"{demand['last_30_days']} of the {demand['postings']} retrieved postings "
                     "are from the last 30 days.")
    return " ".join(parts)


# ---------- facts: the only material the model is given ----------

def money(value):
    return f"{value:,.0f}"


def fact(fact_id, text, behind, rating):
    return {"id": fact_id, "text": text, "behind": behind,
            "confidence": rating[0], "reason": rating[1]}


def build_facts(state):
    """Return (facts, unavailable section names, warnings)."""
    total = len(state.get("postings", []))
    facts, unavailable, warnings = [], [], []
    demand, salary, skills = (state.get(k, {}) for k in ("demand", "salary", "skills"))

    for name, section in (("demand", demand), ("salary", salary), ("skills", skills)):
        if section.get("status") in (None, "failed", "no_data"):
            unavailable.append(name)
            warnings.append(f"The {name} analysis is unavailable: {section.get('error') or 'not run'}")
        elif section.get("warning"):
            warnings.append(section["warning"])

    if "demand" not in unavailable:
        dated = (total - demand["no_date"]) / total
        matches = demand.get("total_matches")
        overall = f" Adzuna reports {matches:,} matching postings in all." if matches else ""
        facts.append(fact("demand", f"Among the {total} postings retrieved, {demand['last_30_days']} were "
                          f"posted in the last 30 days and {demand['last_7_days']} in the last 7 days."
                          + overall, total, confidence(total, dated)))
        name, count = demand["top_employers"][0] if demand["top_employers"] else ("unknown", 0)
        facts.append(fact("employers", f"{demand['employers']} employers posted these; the top 3 hold "
                          f"{demand['top_3_share']:.0%} of postings, led by {name} with {count}.",
                          total, confidence(total, 1.0)))

    if "salary" not in unavailable:
        usable, rate, cur = salary["usable"], salary["disclosure_rate"], salary["currency"]
        if usable:
            text = (f"Median disclosed salary is {cur} {money(salary['median'])} a year (middle 50%: "
                    f"{money(salary['p25'])} to {money(salary['p75'])}), from {usable} of {total} "
                    f"postings ({rate:.0%}).")
        else:
            text = f"None of the {total} postings discloses a usable salary."
        facts.append(fact("salary", text, usable,
                          confidence(usable, rate, concentrated=salary["concentrated"])))

    if "skills" not in unavailable:
        read, naming = skills["postings_with_text"], skills["postings_naming_a_skill"]
        if skills["limited"]:
            facts.append(fact("skills", f"Skills are unavailable or limited: only {naming} of {read} "
                              "postings name any skill, as descriptions are cut at 500 characters.",
                              naming, ("Low", "too few postings name a skill")))
        else:
            top = skills["skills"][:3]
            listed = ", ".join(f"{s['skill']} in {s['postings']} ({s['share']:.0%})" for s in top)
            behind = len(set().union(*(s["job_ids"] for s in top)))
            facts.append(fact("skills", f"Most named skills, out of {read} postings: {listed}.",
                              behind, confidence(behind, naming / read, cut_text=True)))

    warnings += [n for n in state.get("run_notes", []) if n.startswith(("Limited data", "Skill extraction"))]
    warnings += state.get("errors", [])
    return facts, unavailable, warnings


# ---------- checking the model's words ----------

def numbers_in(text):
    """Every number as written, with its unit: {'900000', '31%', '230k'}."""
    text = re.sub(r"\s*per\s?cent\b", "%", text.lower())
    found = re.findall(r"\d+(?:,\d+)*(?:\.\d+)?(?:\s?(?:%|k\b|m\b|lakhs?|crores?|million|thousand))?", text)
    return {f.replace(",", "").replace(" ", "") for f in found}


def find_problems(draft, facts, warnings, banned_skills, why):
    by_id = {f["id"]: f["text"] for f in facts}
    everything = numbers_in(" ".join(list(by_id.values()) + warnings + [why]))
    problems = []
    for item in draft.insights:
        if item.fact_id not in by_id:
            problems.append(f"unknown fact_id {item.fact_id}")
        elif numbers_in(item.statement) - numbers_in(by_id[item.fact_id]):
            problems.append(f"insight '{item.fact_id}' has numbers not in its fact: "
                            f"{sorted(numbers_in(item.statement) - numbers_in(by_id[item.fact_id]))}")
    free_text = " ".join([draft.summary, draft.job_title])
    if numbers_in(free_text) - everything:
        problems.append(f"numbers that are not in the facts: {sorted(numbers_in(free_text) - everything)}")
    if not 2 <= len(re.split(r"(?<=[.!?])\s+", draft.summary.strip())) <= 3:
        problems.append("the summary must be 2 or 3 sentences")
    if "retrieved" not in draft.summary.lower():
        problems.append("the summary must speak of the postings retrieved, not of the whole market")
    if re.search(r"employers? (are|is)( currently| actively)? hiring|hiring employers", free_text.lower()
                 + " ".join(i.statement.lower() for i in draft.insights)):
        problems.append("say employers 'posted these', never that they are hiring")
    named = [s for s in banned_skills if re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", free_text.lower())]
    if named:
        problems.append(f"skills are limited, so do not name any: {named}")
    return problems


def ask_model(state, facts, warnings, label, why, banned_skills):
    """Return (draft or None, problems). Retries once."""
    listed = "\n".join(f"[{f['id']}] {f['text']}" for f in facts)
    prompt = f"""Write a short hiring market brief for a recruiter.
Role searched: {state.get('role')} in {state.get('location')}.
Use ONLY the facts and warnings below. Copy numbers exactly as written; never
calculate, round, abbreviate or add a number. Do not claim anything changed over time.

Facts:
{listed}

Warnings:
{chr(10).join(warnings) or 'none'}

Hiring outlook (already decided): {label}. The only reason: {why}.
The counts describe the postings retrieved, never all jobs in the market.
Say employers "posted these"; never say they are hiring.

Write: a summary of 2-3 sentences that states facts only, with no advice;
one insight per fact with its fact_id; and a job title to advertise."""
    problems = []
    for _ in range(2):
        try:
            draft = get_structured_llm(DraftBrief).invoke(
                prompt + (f"\n\nFix these problems: {problems}" if problems else ""))
        except Exception as e:
            problems = [f"model call failed: {type(e).__name__}"]
            continue
        problems = find_problems(draft, facts, warnings, banned_skills, why)
        if not problems:
            return draft, []
    return None, problems


# ---------- the node ----------

ORDER_NOTE = ("These postings are not necessarily the newest: they are the ones Adzuna "
              "returned first.")

def run_notes_of(state, warnings):
    asked = [n for n in state.get("run_notes", []) if n.startswith("Asked: ")]
    pairs = [n[len("Asked: "):].split(" | Answered: ", 1) for n in asked]
    return RunNotes(
        questions_asked=[p[0] for p in pairs],
        answers_given=[p[-1] for p in pairs],
        postings_fetched=len(state.get("raw_postings", [])),
        postings_analysed=len(state.get("postings", [])),
        retries_used=state.get("retry_count", 0),
        data_retrieved_at=state.get("data_quality", {}).get("retrieved_at"),
        total_matches=state.get("data_quality", {}).get("total_matches"),
        sampling_note=ORDER_NOTE if state.get("raw_postings") else "",
        assumptions=[n for n in state.get("run_notes", []) if n.startswith(("Assumption", "Heuristic", "Plan:"))],
        warnings=warnings,
    )


def write_brief(state):
    facts, unavailable, warnings = build_facts(state)
    label, why = outlook(state.get("demand", {}))
    skills, salary = state.get("skills", {}), state.get("salary", {})
    skills_ok = "skills" not in unavailable and not skills["limited"]
    banned = [] if skills_ok else [s["skill"] for s in skills.get("skills", [])]

    draft, problems = (ask_model(state, facts, warnings, label, why, banned)
                       if facts else (None, ["no facts to write about"]))
    if draft is None:
        warnings.append(f"The model's text was not used ({'; '.join(problems)}); "
                        "this brief shows Python's own wording.")

    words = {i.fact_id: i.statement for i in draft.insights} if draft else {}
    insights = []
    for f in facts:
        statement, level, reason = words.get(f["id"], f["text"]), f["confidence"], f["reason"]
        if re.search(CHANGE_WORDS, statement.lower()):
            level, reason = confidence(f["behind"], 1.0, about_change=True)
        insights.append(Insight(statement=statement, confidence=level,
                                postings_behind=f["behind"], reason=reason))

    has_salary = "salary" not in unavailable and salary["usable"]
    lead = [s["skill"] for s in skills["skills"][:3]] if skills_ok else []
    brief = MarketBrief(
        summary=draft.summary if draft else " ".join(f["text"] for f in facts[:3]) or "No relevant postings.",
        insights=insights,
        recommendations=Recommendations(
            job_title=draft.job_title if draft else state.get("role") or "unknown",
            salary_band=(salary["p25"], salary["p75"]) if has_salary else None,
            currency=state.get("currency"),
            lead_skills=lead,
            advice=advise(lead, salary, state.get("demand", {}), state.get("currency")),
        ),
        outlook=label,
        outlook_reason=why,
        run_notes=run_notes_of(state, warnings),
    )
    return {"brief": {**brief.model_dump(), "sections_unavailable": unavailable}}
