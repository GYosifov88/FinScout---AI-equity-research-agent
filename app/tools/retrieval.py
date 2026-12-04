"""Passage model, retriever interface and errors."""

import datetime as dt
from typing import Protocol

from pydantic import BaseModel

from app.tools.filings import FilingDocument, SectionName


class RetrievalError(Exception):
    """Filing text could not be indexed or searched."""


class Passage(BaseModel):
    """A piece of filing text with everything needed to cite it."""

    id: str  # stable for the same ticker, filing and text
    ticker: str
    accession: str
    form: str
    filing_date: dt.date
    report_date: dt.date
    url: str
    section: SectionName
    section_title: str
    text: str
    score: float  # cosine similarity, best over the matching questions
    questions: list[str]


class Retriever(Protocol):
    async def index(self, ticker: str, document: FilingDocument) -> int:
        """Embeds what is not indexed yet and returns how many passages that was."""
        ...

    async def search(
        self, ticker: str, accessions: list[str], questions: list[str], k: int
    ) -> list[Passage]:
        """Up to `k` passages per question, from these filings only; each passage appears once."""
        ...
