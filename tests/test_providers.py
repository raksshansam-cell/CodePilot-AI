"""Tests for Groq/Gemini provider handling, fallback, and response normalization."""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from backend.config import Settings
from backend.llm.provider import (
    LLMProviderError,
    LLMRouter,
    extract_json_payload,
    normalize_content,
)
from backend.schemas import ProviderName


class SampleSchema(BaseModel):
    answer: str
    score: int


class _FakeModel:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error

    def invoke(self, _messages: list[Any]) -> Any:
        if self._error:
            raise self._error
        return self._response


def test_normalize_content_handles_string_and_structured_blocks() -> None:
    assert normalize_content("hello") == "hello"
    assert normalize_content(AIMessage(content="world")) == "world"
    structured = [
        {"type": "text", "text": "part 1"},
        {"type": "text", "text": "part 2"},
    ]
    assert normalize_content(structured) == "part 1\npart 2"


def test_extract_json_payload_strips_markdown_fences() -> None:
    raw = 'Here is the result:\n```json\n{"answer": "ok", "score": 10}\n```'
    assert extract_json_payload(raw) == {"answer": "ok", "score": 10}


def test_provider_fallback_from_groq_to_gemini() -> None:
    settings = Settings(
        groq_api_key="fake-groq",
        gemini_api_key="fake-gemini",
        codepilot_groq_model="openai/gpt-oss-20b",
        codepilot_gemini_model="gemini-3.5-flash-lite",
    )

    def factory(provider: ProviderName, _model: str, _cfg: Settings) -> Any:
        if provider == ProviderName.GROQ:
            return _FakeModel(error=RuntimeError("Groq rate limit"))
        return _FakeModel(
            response=AIMessage(
                content=[{"type": "text", "text": json.dumps({"answer": "fallback", "score": 9})}]
            )
        )

    router = LLMRouter(settings, client_factory=factory)
    parsed, used_provider, used_model = router.invoke_structured(
        SampleSchema,
        "system",
        "user",
        preferred_provider=ProviderName.GROQ,
        enable_fallback=True,
    )
    assert parsed.answer == "fallback"
    assert parsed.score == 9
    assert used_provider == ProviderName.GEMINI
    assert used_model == "gemini-3.5-flash-lite"


def test_provider_fails_when_fallback_disabled() -> None:
    settings = Settings(groq_api_key="fake-groq", gemini_api_key="fake-gemini")

    def factory(_provider: ProviderName, _model: str, _cfg: Settings) -> Any:
        return _FakeModel(error=RuntimeError("Primary failed"))

    router = LLMRouter(settings, client_factory=factory)
    with pytest.raises(LLMProviderError):
        router.invoke_structured(
            SampleSchema,
            "system",
            "user",
            preferred_provider=ProviderName.GROQ,
            enable_fallback=False,
        )


def test_connectivity_verification() -> None:
    settings = Settings(groq_api_key="fake-groq", gemini_api_key="")

    def factory(_provider: ProviderName, _model: str, _cfg: Settings) -> Any:
        return _FakeModel(response=AIMessage(content="OK"))

    router = LLMRouter(settings, client_factory=factory)
    groq_status = router.verify_connectivity(ProviderName.GROQ)
    gemini_status = router.verify_connectivity(ProviderName.GEMINI)

    assert groq_status.configured is True
    assert groq_status.reachable is True
    assert gemini_status.configured is False
    assert gemini_status.reachable is False
