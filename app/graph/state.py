from typing import Any, Literal, TypedDict

Status = Literal["running", "completed", "completed_with_warnings", "failed"]


class ResearchState(TypedDict, total=False):
    ticker: str
    as_of_date: str
    plan: list[dict[str, Any]]  # retrieval queries: text and target section
    market_data: dict[str, Any]
    filings: list[dict[str, Any]]  # references only; document text stays in the cache
    company_facts: dict[str, Any]  # XBRL values, authoritative for fundamentals
    retrieved: list[dict[str, Any]]  # passages with their source metadata
    figures: list[dict[str, Any]]  # citable reported and derived numbers (F1, F2, ...)
    draft: dict[str, Any]  # the Thesis; figures are still placeholders
    draft_issues: list[dict[str, Any]]  # claims that failed the evidence check
    critique: dict[str, Any]  # the LLM review, the verdict and the next step
    revision_count: int
    revision_failed: bool  # the previous draft stands
    data_requests: list[dict[str, Any]]  # what the critic wants fetched, until retrieve has run
    searches: list[dict[str, Any]]  # requests already searched, with what they added
    final_report: str
    summary: dict[str, Any] | None  # headline, confidence, top risk, latest filing URL
    thesis: dict[str, Any] | None  # every section of the reviewed thesis, without evidence
    sources: list[str]
    status: Status
    errors: list[str]
    usage: list[dict[str, Any]]  # tokens per model call
