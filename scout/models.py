from typing import Literal, TypedDict

from pydantic import BaseModel, Field, computed_field, model_validator

from .jobs import Posting


class Intake(BaseModel):
    role: str
    location: str
    country: str = Field(description="Two-letter Adzuna country code, or empty if unresolved.")
    currency: str = Field(description="ISO currency code for the brief.")
    constraints: list[str]
    questions: list[str] = Field(max_length=3)

    @model_validator(mode="after")
    def require_resolved_market(self):
        if not self.questions and not (
            self.role.strip() and self.location.strip() and len(self.country) == 2 and len(self.currency) == 3
        ):
            raise ValueError("Ask for the missing role, location or currency.")
        return self


class Query(BaseModel):
    title: str = Field(min_length=1)
    location: str = Field(min_length=1)
    country: str = Field(pattern="^[a-z]{2}$")
    days: int = Field(ge=1, le=90)


class Reading(BaseModel):
    id: str
    relevant: bool
    skills: list[str] = Field(description="Literal skill names appearing in the posting.")


class Batch(BaseModel):
    postings: list[Reading]


class Answer(BaseModel):
    questions: list[str]
    answer: str


class Insight(BaseModel):
    finding: str
    confidence: Literal["High", "Medium", "Low"]
    posting_ids: list[str]

    @computed_field
    @property
    def count(self) -> int:
        return len(self.posting_ids)


class Source(BaseModel):
    url: str
    title: str
    employer: str
    posted: str | None
    skills: list[str]
    pay_excerpt: str | None
    annual_midpoint: float | None
    provider_marks_disclosed_pay: bool


class MarketBrief(BaseModel):
    summary: str
    insights: list[Insight]
    suggested_title: str
    annual_salary_band: tuple[int, int] | None
    currency: str
    top_skills: list[str]
    outlook: Literal["Favourable", "Competitive", "Hard to fill", "Insufficient evidence"]
    outlook_reason: str
    run_notes: list[str]
    clarifications: list[Answer]
    sources: dict[str, Source]


class State(TypedDict, total=False):
    request: str
    as_of: str
    answers: list[Answer]
    intake: Intake
    history: list[Query]
    query: Query
    postings: dict[str, Posting]
    readings: dict[str, Reading]
    notes: list[str]
    error: str
    brief: MarketBrief
