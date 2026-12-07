import pytest

from app.graph.critic import make_critic_node
from app.llm.schemas import Claim, ClaimReview, DataRequest
from app.llm.structured import LLMError
from tests.llm_fakes import FakeLLM, critique, thesis

FIGURE = {
    "id": "F1",
    "label": "Revenue",
    "period": "fiscal year ended 2026-09-26",
    "value": 478_834e6,
    "unit": "money",
    "currency": "USD",
    "display": "$478.8B",
    "source_url": "u",
}
PASSAGE = {
    "text": "The Company designs phones.",
    "form": "10-K",
    "report_date": "2026-09-26",
    "section_title": "Business",
}
FAKE = Claim(text="Revenue was $999 billion.", evidence=["F1"])
REVIEW = ClaimReview(claim="business.0", problem="unsupported", fix="Say what P1 says.")
REQUEST = DataRequest(question="services revenue", section="mdna", reason="not covered")


def state(revisions=0, **overrides) -> dict:
    return {
        "ticker": "AAPL",
        "figures": [FIGURE],
        "retrieved": [PASSAGE],
        "draft": thesis(**overrides).model_dump(),
        "revision_count": revisions,
    }


async def run(llm, **kwargs) -> dict:
    return await make_critic_node(llm, max_revisions=2)(state(**kwargs))


async def test_clean_draft_passes():
    out = await run(FakeLLM(critique()))
    assert out["critique"]["verdict"] == "pass"
    assert out["critique"]["route"] == "finalize"
    assert out["revision_count"] == 0


async def test_model_cannot_overrule_the_number_check():
    llm = FakeLLM(critique(confidence=1.0))  # the model finds nothing wrong
    out = await run(llm, bull=[FAKE])
    assert out["critique"]["verdict"] == "fail"
    assert out["critique"]["route"] == "analyst"
    assert out["draft_issues"][0]["section"] == "bull"
    [(_, prompt)] = llm.calls
    assert "## Already rejected by the automatic check\n- bull.0: numbers not found" in prompt
    assert "reads: Revenue was $478.8B." in prompt


GAP = "The latest quarter is missing."


@pytest.mark.parametrize(
    ("findings", "route"),
    [
        ({"claim_issues": [REVIEW]}, "analyst"),
        ({"claim_issues": [REVIEW], "coverage_gaps": [GAP]}, "analyst"),
        ({"claim_issues": [REVIEW], "data_requests": [REQUEST]}, "fetch_filings"),
    ],
)
async def test_substantive_findings_cost_a_revision(findings, route):
    out = await run(FakeLLM(critique(**findings)))
    assert out["critique"]["route"] == route
    assert out["revision_count"] == 1
    assert bool(out["data_requests"]) == (route == "fetch_filings")


@pytest.mark.parametrize(
    "findings",
    [
        {"coverage_gaps": [GAP]},
        {"data_requests": [REQUEST]},
        {"coverage_gaps": [GAP], "data_requests": [REQUEST]},
    ],
)
async def test_gaps_and_requests_alone_pass_without_a_revision(findings):
    out = await run(FakeLLM(critique(**findings)))
    assert out["critique"]["verdict"] == "pass"
    assert out["critique"]["route"] == "finalize"
    assert out["revision_count"] == 0
    assert out["data_requests"] == []
    assert out["critique"]["coverage_gaps"] == findings.get("coverage_gaps", [])  # kept to list


async def test_a_failed_number_check_with_a_request_searches_first():
    out = await run(FakeLLM(critique(data_requests=[REQUEST])), bull=[FAKE])
    assert out["critique"]["route"] == "fetch_filings"


async def test_no_route_back_at_the_cap():
    review = critique(claim_issues=[REVIEW], data_requests=[REQUEST])
    out = await run(FakeLLM(review), revisions=2)
    assert out["critique"]["verdict"] == "fail"
    assert out["critique"]["route"] == "finalize"
    assert out["revision_count"] == 2
    assert out["data_requests"] == []


async def test_without_the_model_the_number_check_still_drives_revision():
    down = FakeLLM(LLMError("timed out"))
    out = await run(down, bull=[FAKE])
    assert out["critique"]["route"] == "analyst"
    out = await run(down)
    assert out["critique"]["route"] == "finalize"
    assert out["critique"]["verdict"] == "fail"  # nothing reviewed it
    assert out["critique"]["error"] == "timed out"
