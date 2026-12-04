"""Filing models, provider interface and errors.

Document text is not part of the bundle: it stays in the cache and is read with
`get_document`, so checkpointed graph state only holds references and compact data.
"""

import datetime as dt
from typing import Literal, Protocol

from pydantic import BaseModel, Field

SectionName = Literal["business", "risk_factors", "mdna", "full_document"]


class FilingsError(Exception):
    """The source could not deliver usable filings."""


class FilingsNotFound(FilingsError):
    pass


class UnsupportedFiler(FilingsError):
    pass


class Section(BaseModel):
    name: SectionName
    title: str
    text: str


class SectionRef(BaseModel):
    name: SectionName
    title: str
    chars: int


class FilingRef(BaseModel):
    accession: str
    form: str
    filing_date: dt.date
    report_date: dt.date
    url: str


class Filing(FilingRef):
    sections: list[SectionRef]


class FilingDocument(FilingRef):
    sections: list[Section]


class FactValue(BaseModel):
    """One reported XBRL value. `start` is None for balance-sheet (point in time) values."""

    value: float
    start: dt.date | None = None
    end: dt.date
    tag: str
    form: str
    accession: str
    filed: dt.date


class Metric(BaseModel):
    """Periods are oldest first and classified by their length, not by XBRL fy/fp labels."""

    unit: str
    annual: list[FactValue] = Field(default_factory=list)
    quarterly: list[FactValue] = Field(default_factory=list)
    year_to_date: list[FactValue] = Field(default_factory=list)
    instant: list[FactValue] = Field(default_factory=list)


class CompanyFacts(BaseModel):
    source_url: str
    metrics: dict[str, Metric] = Field(default_factory=dict)


class FilingsBundle(BaseModel):
    ticker: str
    cik: int
    company_name: str
    filings: list[Filing]
    facts: CompanyFacts | None = None
    warnings: list[str] = Field(default_factory=list)


class FilingsProvider(Protocol):
    async def get_filings(self, ticker: str) -> FilingsBundle: ...

    async def get_document(self, accession: str) -> FilingDocument:
        """A document already returned by `get_filings`."""
        ...
