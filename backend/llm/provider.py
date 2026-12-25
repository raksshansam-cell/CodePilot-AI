"""Configurable Groq & Gemini LLM router with fallback, normalization, and health checks."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError

from backend.config import Settings
from backend.schemas import ProviderName, ProviderStatusItem

T = TypeVar("T", bound=BaseModel)


class LLMProviderError(RuntimeError):
    """Raised when all configured LLM providers fail or are unavailable."""


def normalize_content(content: Any) -> str:
    """Normalize string or structured content blocks from LLM responses into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if hasattr(content, "content"):
        return normalize_content(content.content)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if "text" in item and isinstance(item["text"], str):
                    parts.append(item["text"])
                elif "content" in item:
                    parts.append(normalize_content(item["content"]))
            elif hasattr(item, "text") and isinstance(item.text, str):
                parts.append(item.text)
        return "\n".join(p for p in parts if p)
    if isinstance(content, dict):
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
        return json.dumps(content)
    return str(content)


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output, stripping markdown fences if present."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object from LLM response.")
    return data


def _default_client_factory(
    provider: ProviderName, model: str, settings: Settings
) -> BaseChatModel:
    if provider == ProviderName.GROQ:
        if not settings.groq_api_key:
            raise LLMProviderError("GROQ_API_KEY is not configured.")
        return ChatGroq(
            model=model,
            api_key=settings.groq_api_key,
            temperature=0.1,
        )
    if provider == ProviderName.GEMINI:
        if not settings.gemini_api_key:
            raise LLMProviderError("GEMINI_API_KEY is not configured.")
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=settings.gemini_api_key,
            temperature=0.1,
        )
    raise LLMProviderError(f"Unsupported provider: {provider}")


class LLMRouter:
    """Routes structured and text LLM calls with configurable fallback."""

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[ProviderName, str, Settings], BaseChatModel] | None = None,
    ) -> None:
        self.settings = settings
        self.client_factory = client_factory or _default_client_factory

    def default_model_for(self, provider: ProviderName) -> str:
        if provider == ProviderName.GROQ:
            return self.settings.codepilot_groq_model
        return self.settings.codepilot_gemini_model

    def is_configured(self, provider: ProviderName) -> bool:
        if provider == ProviderName.GROQ:
            return bool(self.settings.groq_api_key.strip())
        return bool(self.settings.gemini_api_key.strip())

    def _provider_order(
        self,
        preferred: ProviderName,
        enable_fallback: bool,
    ) -> list[ProviderName]:
        order = [preferred]
        if enable_fallback:
            other = (
                ProviderName.GEMINI if preferred == ProviderName.GROQ else ProviderName.GROQ
            )
            order.append(other)
        return order

    def invoke_structured(
        self,
        schema: type[T],
        system_prompt: str,
        user_prompt: str,
        *,
        preferred_provider: ProviderName | str = ProviderName.GROQ,
        model_override: str | None = None,
        enable_fallback: bool = True,
    ) -> tuple[T, ProviderName, str]:
        """Invoke an LLM and parse a validated Pydantic output, falling back if enabled."""
        pref = (
            preferred_provider
            if isinstance(preferred_provider, ProviderName)
            else ProviderName(preferred_provider)
        )
        errors: list[str] = []

        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        augmented_system = (
            f"{system_prompt}\n\n"
            "Respond ONLY with a valid JSON object matching this JSON Schema:\n"
            f"{schema_json}"
        )

        for idx, provider in enumerate(self._provider_order(pref, enable_fallback)):
            model_name = (
                model_override
                if (idx == 0 and model_override)
                else self.default_model_for(provider)
            )
            try:
                client = self.client_factory(provider, model_name, self.settings)
                messages = [
                    SystemMessage(content=augmented_system),
                    HumanMessage(content=user_prompt),
                ]
                response = client.invoke(messages)
                text = normalize_content(response)
                payload = extract_json_payload(text)
                parsed = schema.model_validate(payload)
                return parsed, provider, model_name
            except (LLMProviderError, ValueError, json.JSONDecodeError, ValidationError, Exception) as exc:  # noqa: E501
                errors.append(f"{provider.value} ({model_name}): {exc}")

        raise LLMProviderError("All LLM providers failed: " + " | ".join(errors))

    def get_status_summary(self) -> list[ProviderStatusItem]:
        """Return configuration status without making external network calls."""
        return [
            ProviderStatusItem(
                provider=ProviderName.GROQ,
                model=self.settings.codepilot_groq_model,
                configured=self.is_configured(ProviderName.GROQ),
                reachable=None,
                message="API key configured"
                if self.is_configured(ProviderName.GROQ)
                else "GROQ_API_KEY not set",
            ),
            ProviderStatusItem(
                provider=ProviderName.GEMINI,
                model=self.settings.codepilot_gemini_model,
                configured=self.is_configured(ProviderName.GEMINI),
                reachable=None,
                message="API key configured"
                if self.is_configured(ProviderName.GEMINI)
                else "GEMINI_API_KEY not set",
            ),
        ]

    def verify_connectivity(self, provider: ProviderName) -> ProviderStatusItem:
        """Perform a lightweight live connectivity check against the selected provider."""
        model_name = self.default_model_for(provider)
        if not self.is_configured(provider):
            return ProviderStatusItem(
                provider=provider,
                model=model_name,
                configured=False,
                reachable=False,
                message=f"{provider.value.upper()} API key is not configured.",
            )
        start = time.monotonic()
        try:
            client = self.client_factory(provider, model_name, self.settings)
            resp = client.invoke([HumanMessage(content="Reply with OK")])
            text = normalize_content(resp).strip()
            latency = int((time.monotonic() - start) * 1000)
            return ProviderStatusItem(
                provider=provider,
                model=model_name,
                configured=True,
                reachable=True,
                latency_ms=latency,
                message=f"Connected ({text[:40] or 'OK'})",
            )
        except Exception as exc:
            latency = int((time.monotonic() - start) * 1000)
            return ProviderStatusItem(
                provider=provider,
                model=model_name,
                configured=True,
                reachable=False,
                latency_ms=latency,
                message=str(exc)[:200],
            )
