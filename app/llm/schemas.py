"""Structured outputs of the LLM nodes.

Strict JSON schema mode needs every field required, so there are no defaults here.
"""

from typing import Literal

from pydantic import BaseModel, Field

PlanSection = Literal["business", "mdna", "risk_factors"]


class ResearchQuestion(BaseModel):
    question: str = Field(description="Worded like the filing text that would answer it")
    section: PlanSection


class ResearchPlan(BaseModel):
    questions: list[ResearchQuestion]


class Claim(BaseModel):
    text: str = Field(description="One statement; figures appear as placeholders such as {F3}")
    evidence: list[str] = Field(description="IDs of the figures and passages that support it")


class Thesis(BaseModel):
    headline: Claim
    business: list[Claim]
    trend: list[Claim]
    bull: list[Claim]
    bear: list[Claim]
    risks: list[Claim]
    valuation: list[Claim]


THESIS_SECTIONS = tuple(Thesis.model_fields)


class ClaimReview(BaseModel):
    claim: str = Field(description="ID of the claim, such as bull.0")
    problem: Literal["unsupported", "overclaim", "advice"]
    fix: str = Field(description="What is wrong and what would put it right, in one sentence")


class DataRequest(BaseModel):
    question: str = Field(description="The missing text, worded like the filing passage wanted")
    section: PlanSection
    reason: str


class Critique(BaseModel):
    """There is no verdict field: it follows from the lists, in Python."""

    claim_issues: list[ClaimReview]
    coverage_gaps: list[str] = Field(description="Points the evidence covers but the draft omits")
    data_requests: list[DataRequest] = Field(description="Evidence missing from what was given")
    confidence: float = Field(description="0 to 1: how well the evidence supports the thesis")
