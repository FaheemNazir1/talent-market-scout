
from langgraph.types import interrupt

from scout.schemas import JobSearchRequest, SearchPlan
from scout.llm import get_structured_llm
from scout import plan_cache

CURRENCY = {"in": "INR", "us": "USD", "gb": "GBP"}
MAX_CLARIFY_ROUNDS = 2
TARGET_COUNT = 30       # enough relevant postings; fixed by Python, not the model


def model_down(error):
    """Stop the run with a clear message. Nothing is guessed."""
    return {
        "is_clear": False,
        "questions": [],
        "errors": [f"Model call failed: {type(error).__name__}"],
        "stop_reason": ("The language model is unavailable (primary and fallback both failed), "
                        "so the request could not be read. Check GOOGLE_API_KEY and try again.")
    }

# roles too broad to search for; Python forces a clarifying question
GENERIC_ROLES = {"engineer", "developer", "analyst", "manager"}

# a field is not a job title: as a keyword it would let managers and technicians in
FIELD_WORDS = {"engineering", "analytics", "analysis", "development", "management",
               "marketing", "data", "software", "technology", "it", "operations"}

# used only if the user still has not said after the last round
COUNTRY_NAME = {"in": "India", "us": "USA", "gb": "UK"}


# --------------------------------------------------
# Helper: Convert country into a supported country
# and get its currency.
# --------------------------------------------------

def validate_country(country):
    if not country:
        return None

    country = country.strip().lower()

    if country in CURRENCY:
        return country

    return None


def is_generic(role):
    return bool(role) and role.strip().lower().rstrip("s") in GENERIC_ROLES


# --------------------------------------------------
# Helper: Ask Gemini to understand the job request.
# --------------------------------------------------

def extract_request(query):

    prompt = f"""
You are a job search request parser.

Understand the user's job search request.

User request:
{query}

Extract the following:

1. role: The specific job title.
2. location: The city or specific location.
3. country: The ISO 2-letter country code.
   Examples: India = in, USA = us, UK = gb.
4. seniority: Experience level if mentioned.
5. remote: True if remote work is requested,
   False if on-site is requested, otherwise null.

Clarity rules:

- A specific role and city usually make a clear request.
- A vague role such as Engineer is unclear.
- A missing role is unclear.
- A missing location is unclear.
- A whole state or broad region without a city
  should normally be clarified.
- Do not invent missing information.
- Ask between 1 and 3 short questions if unclear.
- If clear, questions must be an empty list.

Return only the structured information.
"""

    llm = get_structured_llm(JobSearchRequest)

    return llm.invoke(prompt)


# --------------------------------------------------
# NODE 1: parse_request
# Understand the original user request.
# --------------------------------------------------

def parse_request(state):

    query = state.get("user_query", "").strip()

    if not query:
        return {
            "role": None,
            "location": None,
            "country": None,
            "currency": None,
            "seniority": None,
            "remote": None,
            "is_clear": False,
            "questions": ["Which job role and location are you interested in?"],
            "clarify_rounds": 0
        }

    try:
        result = extract_request(query)
    except Exception as e:
        return model_down(e)

    country = validate_country(result.country)

    # Python performs the final validation.
    is_clear = (
        bool(result.role)
        and not is_generic(result.role)
        and bool(result.location)
        and country is not None
        and result.is_clear
    )

    questions = [] if is_clear else (result.questions or [])

    if not is_clear and not questions:

        if not result.role:
            questions.append("Which job role are you looking for?")

        if is_generic(result.role):
            questions.append(f"What kind of {result.role} are you looking for?")

        if not result.location:
            questions.append("Which city or location should I search in?")

        if result.country and not country:
            questions.append("Which country is this location in?")

        if not questions:
            questions.append("Could you provide more details about your job search?")

    return {
        "role": result.role,
        "location": result.location,
        "country": country,
        "currency": CURRENCY.get(country) if country else None,
        "seniority": result.seniority,
        "remote": result.remote,
        "is_clear": is_clear,
        "questions": questions[:3],
        "clarify_rounds": 0
    }


# --------------------------------------------------
# NODE 2: clarify
# Pause the workflow and ask the user questions.
# --------------------------------------------------

def clarify(state):

    rounds = state.get("clarify_rounds", 0)

    questions = state.get("questions", [])

    if not questions:
        questions = ["Could you provide more details about your job search?"]

    # LangGraph pauses here and waits for user input.
    answers = interrupt({
        "type": "clarify",
        "message": "I need a little more information.",
        "questions": questions,
        "round": rounds + 1
    })

    return {
        "answers": answers,
        "clarify_rounds": rounds + 1
    }


# --------------------------------------------------
# NODE 3: merge_answers
# Combine the original request with user answers.
# Parse the updated request again.
# --------------------------------------------------

def merge_answers(state):

    original_query = state.get("user_query", "")
    answers = state.get("answers", "")

    # Support both dictionary and string answers.
    if isinstance(answers, dict):
        answer_text = "\n".join(
            f"{key}: {value}"
            for key, value in answers.items()
        )
    else:
        answer_text = str(answers)

    combined_query = f"""
Original job search request:
{original_query}

Already understood:
role={state.get("role")}, location={state.get("location")}, country={state.get("country")}

User's clarification (question: answer):
{answer_text}

If the user chooses a whole state or region, accept it as the location.
"""

    try:
        result = extract_request(combined_query)
    except Exception as e:
        return model_down(e)

    country = validate_country(result.country)

    # Preserve existing information if the model
    # does not repeat it in its updated response.
    role = result.role or state.get("role")
    location = result.location or state.get("location")
    # keep the old country only if the model named none; never silently
    # keep "us" when the user has moved to an unsupported country
    if not result.country:
        country = state.get("country")

    is_clear = (
        bool(role)
        and not is_generic(role)
        and bool(location)
        and country in CURRENCY
        and result.is_clear
    )

    questions = [] if is_clear else (result.questions or [])

    if not is_clear and not questions:

        if not role:
            questions.append("Which job role are you looking for?")

        if is_generic(role):
            questions.append(f"What kind of {role} are you looking for?")

        if not location:
            questions.append("Which city or location should I search in?")

        if country not in CURRENCY:
            questions.append("Which country should I search in?")

        if not questions:
            questions.append("Could you clarify your job search request further?")

    # record what was asked and answered
    if isinstance(answers, dict):
        notes = [f"Asked: {q} | Answered: {a}" for q, a in answers.items()]
    else:
        notes = [f"Asked: {state.get('questions')} | Answered: {answers}"]

    # last round used and still unclear: Python fills the gaps and says so
    if not is_clear and state.get("clarify_rounds", 0) >= MAX_CLARIFY_ROUNDS:
        # never guess a country: stop the run instead
        if country is None:
            supported = ", ".join(f"{name} ({code})" for code, name in COUNTRY_NAME.items())
            return {
                "run_notes": notes,
                "country": None,
                "is_clear": False,
                "questions": [],
                "stop_reason": (f"Country not supported or not identified "
                                f"(got: {result.country or 'none'}). Supported: {supported}.")
            }

        # never guess a role either
        if not role:
            return {
                "run_notes": notes,
                "is_clear": False,
                "questions": [],
                "stop_reason": "No job role identified. Please start again and name a job title."
            }

        location = location or COUNTRY_NAME[country]
        questions = []
        notes.append(
            f"Assumption: still unclear after {MAX_CLARIFY_ROUNDS} rounds, "
            f"so searching '{role}' in '{location}' (country {country})."
        )

    return {
        "run_notes": notes,
        "role": role,
        "location": location,
        "country": country,
        "currency": CURRENCY.get(country) if country else None,
        "seniority": result.seniority or state.get("seniority"),
        "remote": result.remote if result.remote is not None else state.get("remote"),
        "is_clear": is_clear,
        "questions": questions[:3]
    }


# --------------------------------------------------
# NODE 4: plan_search
# Generate job title variations and target count.
# --------------------------------------------------

def plan_search(state):

    role = state.get("role")
    location = state.get("location")

    if not role or not location:
        return {
            "search_titles": [],
            "target_count": 50,
            "errors": ["Cannot plan a search without a job role and location."]
        }

    # same role, location and country -> same titles -> same cached Adzuna calls
    cached = plan_cache.load(role, location, state.get("country"))
    if cached:
        return cached

    prompt = f"""
You are a job market research search planner.

Create a search plan for this request.

Job role: {role}
Location: {location}
Country: {state.get("country")}
Seniority: {state.get("seniority")}
Remote preference: {state.get("remote")}

Instructions:

1. Generate up to 3 job title variations.
2. Include the original job title.
3. Include closely related titles only.
4. Do not include unrelated professions.
5. Keep titles suitable for a job search API.
6. title_keywords: job titles (like "analyst" or "data analyst") that a relevant
   posting title contains. Never a field or department such as "engineering".

Return the structured search plan.
"""

    try:
        llm = get_structured_llm(SearchPlan)
        result = llm.invoke(prompt)
    except Exception as e:
        # limited search: only the role the user asked for, nothing invented, not cached
        return {
            "search_titles": [role],
            "title_keywords": [role],
            "target_count": TARGET_COUNT,
            "errors": [f"Model call failed in plan_search ({type(e).__name__}); "
                       "searched the role only."]
        }

    # The role comes first, exactly as written. Skip duplicates, ignoring case.
    titles = [role]
    for title in result.search_titles:
        title = title.strip()
        if title and title.lower() not in [t.lower() for t in titles]:
            titles.append(title)
    titles = titles[:3]

    # Always include the searched titles, so their results are not filtered out.
    keywords = [k.strip() for k in result.title_keywords
                if k.strip() and k.strip().lower() not in FIELD_WORDS] + titles

    plan = {
        "search_titles": titles,
        "title_keywords": keywords,
        "target_count": TARGET_COUNT
    }
    plan_cache.save(role, location, state.get("country"), plan)
    return plan
