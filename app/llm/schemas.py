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
