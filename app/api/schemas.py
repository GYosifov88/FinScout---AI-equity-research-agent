import re

from pydantic import BaseModel, field_validator


class ResearchRequest(BaseModel):
    ticker: str

    @field_validator("ticker")
    @classmethod
    def valid_ticker(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{1,5}([.-][A-Z])?", v):
            raise ValueError("invalid ticker")
        return v


class ResearchResponse(BaseModel):
    run_id: str
    ticker: str
    status: str
    report: str
    sources: list[str]
    errors: list[str]
