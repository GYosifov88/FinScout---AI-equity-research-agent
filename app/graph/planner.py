"""Planner node: which questions to put to the filings, and which section should answer each."""

from dataclasses import asdict
from typing import get_args

from app.graph.state import ResearchState
from app.llm.prompts import load_prompt
from app.llm.schemas import PlanSection, ResearchPlan
from app.llm.structured import LLMError, StructuredLLM
from app.tools.retrieval import Query

MAX_QUESTIONS = 6

# Used when the model is unavailable, and to cover a section its plan leaves out.
DEFAULT_PLAN = [
    Query(text="What products and services does the company sell?", section="business"),
    Query(
        text="Results of operations: what drove changes in revenue, gross margin and "
        "operating income?",
        section="mdna",
    ),
    Query(text="What are the most significant risks to the business?", section="risk_factors"),
]


def complete_plan(proposed: list[Query]) -> list[Query]:
    """At most MAX_QUESTIONS, with every section covered."""
    unique = list({q.text.strip().lower(): q for q in proposed if q.text.strip()}.values())
    required = []
    for section in get_args(PlanSection):
        candidates = [q for q in [*unique, *DEFAULT_PLAN] if q.section == section]
        required.append(candidates[0])
    extra = [q for q in unique if q not in required][: MAX_QUESTIONS - len(required)]
    return [*required, *extra]


def _company(state: ResearchState) -> str:
    market = state.get("market_data", {})
    fields = {"Ticker": state["ticker"]} | {
        label: market.get(key)
        for label, key in (("Name", "name"), ("Sector", "sector"), ("Industry", "industry"))
    }
    return "\n".join(f"{label}: {value}" for label, value in fields.items() if value)


def make_planner_node(llm: StructuredLLM):
    async def planner(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        usage = state.get("usage", [])
        try:
            result = await llm.generate(ResearchPlan, load_prompt("planner"), _company(state))
        except LLMError as e:
            proposed = []
            errors = [*errors, f"planner unavailable, using the default questions: {e}"]
            spent = e.usage
        else:
            proposed = [Query(text=q.question, section=q.section) for q in result.output.questions]
            spent = result.usage
        if spent:
            usage = [*usage, {"node": "planner", **asdict(spent)}]
        return {
            "plan": [q.model_dump() for q in complete_plan(proposed)],
            "revision_count": 0,
            "errors": errors,
            "usage": usage,
        }

    return planner
