import re
from typing import Any, Literal

from pydantic import BaseModel, field_validator


class ResearchRequest(BaseModel):
    ticker: str
    force: bool = False  # do not reuse a finished report

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, v: str) -> str:
        v = v.strip()
        # ASCII first: upper() turns some other letters into A-Z ("ſ" becomes "S").
        if not (v.isascii() and re.fullmatch(r"[A-Z]{1,5}([.-][A-Z])?", v.upper())):
            raise ValueError("invalid ticker")
        return v.upper().replace("-", ".")  # one spelling, so BRK-B and BRK.B share a run


RunStatus = Literal["queued", "running", "completed", "completed_with_warnings", "failed"]


class ResearchAccepted(BaseModel):
    run_id: str
    ticker: str
    status: RunStatus
    reused: bool  # an earlier request's run


class RunSummary(BaseModel):
    """The report in a few fields, for the digest. A null field had nothing that held up."""

    headline: str | None
    confidence: float | None  # null when the critic was unavailable
    top_risk: str | None
    filing_url: str | None  # the latest filing read


class ThesisSection(BaseModel):
    title: str
    claims: list[str]  # empty when none held up


class ThesisBody(BaseModel):
    """The report without its evidence appendix, for a chat reply."""

    headline: str | None
    sections: list[ThesisSection]
    warnings: list[str] = []  # claims removed or disputed; runs stored earlier have none


class RunResponse(BaseModel):
    """`report` is null until the run finishes, and stays null if it never produced one."""

    run_id: str
    ticker: str
    status: RunStatus
    as_of_date: str | None
    created_at: str  # UTC, as are the two below
    started_at: str | None
    finished_at: str | None
    report: str | None
    summary: RunSummary | None  # null whenever there is no report
    thesis: ThesisBody | None  # likewise
    sources: list[str]
    errors: list[str]
    usage: list[dict[str, Any]]  # tokens per model call
