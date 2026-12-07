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
    critique: dict[str, Any]
    revision_count: int
    final_report: str
    sources: list[str]
    status: Status
    errors: list[str]
    usage: list[dict[str, Any]]  # tokens per model call
