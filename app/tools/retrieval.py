"""Passage model, retriever interface and errors."""

import datetime as dt
from typing import Protocol

from pydantic import BaseModel

from app.tools.filings import FilingDocument, SectionName


class RetrievalError(Exception):
    """Filing text could not be indexed or searched."""


class Query(BaseModel):
    """A search question and the filing section expected to answer it."""

    text: str
    section: SectionName | None = None  # None searches every section
    each_filing: bool = False  # split `k` between the filings instead of ranking them together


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
        self, ticker: str, accessions: list[str], queries: list[Query], k: int
    ) -> list[Passage]:
        """Up to `k` passages per query, from these filings only; each passage appears once.

        A query's section narrows the search without being required of the filing: text labelled
        `full_document` always qualifies, and a query that matches nothing searches everything.
        """
        ...
