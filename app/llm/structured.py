"""One structured-output call, behind an interface the graph can be tested without OpenAI."""

import logging
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from app.errors import public_reason
from app.llm.models import Role, get_model, model_name

log = logging.getLogger(__name__)


class LLMError(Exception):
    """The model gave no usable answer."""

    def __init__(self, message: str, usage: "Usage | None" = None):
        super().__init__(message)
        self.usage = usage  # a rejected answer is still billed


@dataclass(frozen=True)
class Usage:
    model: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Result[T: BaseModel]:
    output: T
    usage: Usage


class StructuredLLM(Protocol):
    async def generate[T: BaseModel](
        self, schema: type[T], system: str, user: str
    ) -> Result[T]: ...


class OpenAIStructuredLLM:
    def __init__(self, role: Role, max_tokens: int, timeout_s: float):
        self._role = role
        self._max_tokens = max_tokens  # includes reasoning tokens
        self._timeout_s = timeout_s

    async def generate[T: BaseModel](self, schema: type[T], system: str, user: str) -> Result[T]:
        name = model_name(self._role)
        try:
            # Built per call: without an API key the constructor raises.
            model = get_model(
                self._role, max_tokens=self._max_tokens, timeout=self._timeout_s, max_retries=2
            ).with_structured_output(schema, method="json_schema", strict=True, include_raw=True)
            response = await model.ainvoke([("system", system), ("human", user)])
        except Exception as e:  # auth, rate limit, timeout, refusal, truncated output
            reason = public_reason(e, log, f"{name} call failed")
            raise LLMError(f"{name}: model call failed ({reason})") from e
        tokens = response["raw"].usage_metadata or {}
        usage = Usage(name, tokens.get("input_tokens", 0), tokens.get("output_tokens", 0))
        if response["parsed"] is None:
            error = response.get("parsing_error")
            reason = public_reason(error, log, f"{name} output") if error else "no output"
            raise LLMError(f"{name}: unusable output ({reason})", usage)
        return Result(response["parsed"], usage)
