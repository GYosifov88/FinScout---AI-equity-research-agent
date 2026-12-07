"""Offline stand-ins for the OpenAI calls."""

from collections.abc import Callable

from pydantic import BaseModel

from app.llm.schemas import ResearchPlan, ResearchQuestion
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
