import re
from typing import Any, Literal

from pydantic import BaseModel, field_validator


class ResearchRequest(BaseModel):
    ticker: str
    force: bool = False  # a new run, whatever there is to reuse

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
    sources: list[str]
    errors: list[str]
    usage: list[dict[str, Any]]  # tokens per model call
