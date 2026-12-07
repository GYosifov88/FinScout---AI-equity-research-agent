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
