
from typing import Literal, Optional
from pydantic import BaseModel, Field


class JobSearchRequest(BaseModel):
    role: Optional[str] = None
    location: Optional[str] = None
    country: Optional[str] = None
    seniority: Optional[str] = None
    remote: Optional[bool] = None

    is_clear: bool = False
    questions: list[str] = Field(default_factory=list)


class SearchPlan(BaseModel):
    search_titles: list[str] = Field(
        description="Relevant job title variations to search for"
    )
    title_keywords: list[str] = Field(
        default_factory=list,
        description="Short phrases that a relevant job title contains"
    )


class RelatedTitles(BaseModel):
    titles: list[str] = Field(description="Job titles closely related to the role")


class PostingSkills(BaseModel):
    job_id: str
    skills: list[str] = Field(description="Skills written in this posting's text")


class SkillBatch(BaseModel):
    postings: list[PostingSkills]


# ---------- what the model writes: words only ----------

class DraftInsight(BaseModel):
    fact_id: str
    statement: str


class DraftBrief(BaseModel):
    summary: str = Field(description="2 to 3 sentences")
    insights: list[DraftInsight]
    job_title: str = Field(description="Job title to advertise")


# ---------- the final brief: numbers and ratings come from Python ----------

Confidence = Literal["High", "Medium", "Low"]


class Insight(BaseModel):
    statement: str
    confidence: Confidence
    postings_behind: int
    reason: str


class Recommendations(BaseModel):
    job_title: str
    salary_band: Optional[tuple[float, float]] = None
    currency: Optional[str] = None
    lead_skills: list[str] = Field(default_factory=list)
    advice: str = ""


class RunNotes(BaseModel):
    questions_asked: list[str]
    answers_given: list[str]
    postings_fetched: int
    postings_analysed: int
    retries_used: int
    assumptions: list[str]
    warnings: list[str]
    data_retrieved_at: Optional[str] = None
    total_matches: Optional[int] = None
    sampling_note: str = ""


class MarketBrief(BaseModel):
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    outlook_reason: str
    run_notes: RunNotes
