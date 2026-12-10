"""Errors from a model call reach clients, so they say what failed, not what the library said."""

from types import SimpleNamespace

import pytest

from app.llm import structured
from app.llm.schemas import Thesis
from app.llm.structured import LLMError, OpenAIStructuredLLM

SECRET = r"Incorrect API key provided: sk-proj-abc123 at C:\Users\someone\FinScout\.env"


class FakeModel:
    def __init__(self, answer):
        self.answer = answer

    def with_structured_output(self, *args, **kwargs):
        return self

    async def ainvoke(self, messages):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def broken_llm(monkeypatch, answer=None) -> OpenAIStructuredLLM:
    answer = PermissionError(SECRET) if answer is None else answer
    monkeypatch.setattr(structured, "get_model", lambda *args, **kwargs: FakeModel(answer))
    return OpenAIStructuredLLM("cheap", max_tokens=100, timeout_s=1)


async def test_a_failed_call_is_named_by_type_only(monkeypatch, caplog):
    with pytest.raises(LLMError) as raised:
        await broken_llm(monkeypatch).generate(Thesis, "system", "user")

    assert str(raised.value).endswith(": model call failed (PermissionError)")
    assert "sk-proj" not in str(raised.value)
    assert SECRET in caplog.text  # the details stay in the log


@pytest.mark.parametrize(
    ("error", "reason"), [(ValueError(SECRET), "ValueError"), (None, "no output")]
)
async def test_unusable_output_is_named_by_type_only(monkeypatch, error, reason):
    raw = SimpleNamespace(usage_metadata={"input_tokens": 7, "output_tokens": 3})
    answer = {"raw": raw, "parsed": None, "parsing_error": error}

    with pytest.raises(LLMError) as raised:
        await broken_llm(monkeypatch, answer).generate(Thesis, "system", "user")

    assert str(raised.value).endswith(f": unusable output ({reason})")
    assert raised.value.usage.output_tokens == 3  # a rejected answer is still billed
    assert "sk-proj" not in str(raised.value)
