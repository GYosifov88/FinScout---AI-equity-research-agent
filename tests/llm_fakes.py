"""Offline stand-ins for the OpenAI calls."""

from collections.abc import Callable

from pydantic import BaseModel

from app.llm.schemas import Claim, Critique, ResearchPlan, ResearchQuestion, Thesis
from app.llm.structured import LLMError, Result, Usage

PLAN = ResearchPlan(
    questions=[
        ResearchQuestion(question="products and services sold", section="business"),
        ResearchQuestion(question="drivers of revenue and gross margin", section="mdna"),
        ResearchQuestion(question="liquidity and capital resources", section="mdna"),
        ResearchQuestion(question="significant risks to the business", section="risk_factors"),
    ]
)


class FakeLLM:
    """Answers with `output`, or with `output(user_prompt)`; raises when it is an error."""

    def __init__(self, output: BaseModel | Callable[[str], BaseModel] | LLMError):
        self.output = output
        self.calls: list[tuple[str, str]] = []  # (system, user)

    async def generate(self, schema, system, user):
        self.calls.append((system, user))
        if isinstance(self.output, LLMError):
            raise self.output
        output = self.output(user) if callable(self.output) else self.output
        assert isinstance(output, schema)
        return Result(output, Usage("fake-model", 100, 20))


def planner_llm() -> FakeLLM:
    return FakeLLM(PLAN)


def thesis(**overrides) -> Thesis:
    """Cites the first figure and the first passage, which every full run has."""
    figure = Claim(text="Revenue was {F1}.", evidence=["F1"])
    passage = Claim(text="The filing describes the business.", evidence=["P1"])
    sections = {
        "headline": figure,
        "business": [passage],
        "trend": [figure],
        "bull": [],
        "bear": [],
        "risks": [passage],
        "valuation": [],
    }
    return Thesis(**{**sections, **overrides})


def analyst_llm(**overrides) -> FakeLLM:
    return FakeLLM(thesis(**overrides))


def critique(confidence=0.8, **findings) -> Critique:
    empty = {"claim_issues": [], "coverage_gaps": [], "data_requests": []}
    return Critique(**{**empty, **findings}, confidence=confidence)


def critic_llm(*reviews: Critique) -> FakeLLM:
    """Gives each review in turn and then repeats the last; with none, every draft passes."""
    queue = list(reviews) or [critique()]
    return FakeLLM(lambda _: queue.pop(0) if len(queue) > 1 else queue[0])
