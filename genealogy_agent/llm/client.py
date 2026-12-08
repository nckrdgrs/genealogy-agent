"""LLM client (GEN-090, SPEC §9.3).

One module owns all LLM access. No other module imports an LLM SDK or
uses httpx to talk to an LLM.

- ``LLMClient`` — Protocol: ``complete()`` and ``complete_json()``.
- ``OpenAICompatibleClient`` — httpx adapter for any OpenAI-compatible
  ``/v1/chat/completions`` endpoint (Ollama, LM Studio, llama.cpp,
  or a remote OpenAI-compatible service). Retries 429/5xx with
  back-off; invalid JSON is retried once, then logged as a failure —
  never guessed.
- ``FakeLLMClient`` — deterministic stand-in for tests (no network,
  no real LLM, no credentials).

Logging: only the model, latency, and token usage (if reported) are
logged. Prompt text, response text, and API keys are never logged.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Protocol, runtime_checkable

import httpx

from genealogy_agent.llm.config import LLMConfig, get_llm_config

__all__ = [
    "FakeLLMClient",
    "LLMClient",
    "LLMError",
    "OpenAICompatibleClient",
    "build_llm_client",
    "llm_model_name",
]

logger = logging.getLogger("genealogy_agent.llm")

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class LLMError(Exception):
    """Raised when an LLM call fails after retries, or returns bad output."""


@runtime_checkable
class LLMClient(Protocol):
    def complete(
        self, prompt: str, *, system: str | None = None, json_mode: bool = False
    ) -> str: ...

    def complete_json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...


class OpenAICompatibleClient:
    """httpx client for OpenAI-compatible chat-completions endpoints."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config or get_llm_config()
        if http_client is not None:
            self._client = http_client
            self._owns_client = False
        else:
            # trust_env=False is deliberate: the endpoint is explicitly
            # configured in code, so ambient proxy variables must neither
            # reroute LLM traffic nor break client construction (some
            # environments export proxy vars httpx cannot parse). Local
            # endpoints stay local. Proxy support, if ever needed for a
            # remote endpoint, belongs as an explicit LLMConfig field.
            self._client = httpx.Client(
                base_url=self.config.base_url,
                timeout=self.config.timeout_seconds,
                transport=transport,
                trust_env=False,
            )
            self._owns_client = True

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OpenAICompatibleClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST chat/completions with retries on 429/5xx. Returns parsed JSON."""
        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            started = time.monotonic()
            try:
                response = self._client.post(
                    "/chat/completions", json=payload, headers=self._headers()
                )
            except httpx.HTTPError as exc:
                last_error = LLMError(f"LLM request failed: {exc}")
                if attempt < self.config.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise last_error from exc
            latency_ms = int((time.monotonic() - started) * 1000)
            if response.status_code in _RETRYABLE_STATUS and attempt < self.config.max_retries:
                time.sleep(0.5 * (2**attempt))
                continue
            if response.status_code >= 400:
                raise LLMError(
                    f"LLM endpoint returned HTTP {response.status_code}: "
                    f"{response.text[:200]}"
                )
            try:
                data = response.json()
            except ValueError as exc:
                raise LLMError("LLM endpoint returned a non-JSON response") from exc
            usage = data.get("usage") if isinstance(data, dict) else None
            logger.info(
                "llm call model=%s latency_ms=%s usage=%s",
                self.config.model,
                latency_ms,
                usage if isinstance(usage, dict) else None,
            )
            if not isinstance(data, dict):
                raise LLMError("LLM endpoint returned an unexpected JSON shape")
            return data
        raise last_error or LLMError("LLM request failed")

    @staticmethod
    def _extract_text(data: dict[str, Any]) -> str:
        try:
            choices = data["choices"]
            content = choices[0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM response has no choices[0].message.content") from exc
        if not isinstance(content, str):
            raise LLMError("LLM response content was not text")
        return content

    def complete(
        self, prompt: str, *, system: str | None = None, json_mode: bool = False
    ) -> str:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        return self._extract_text(self._post(payload))

    def complete_json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Structured output: JSON validated as a dict; one retry, then fail.

        ``schema`` is accepted for forward compatibility (Sprint 7 prompt
        contracts) and is not sent to the endpoint in Sprint 0.
        """
        last_error: Exception | None = None
        for _ in range(2):
            text = self.complete(prompt, system=system, json_mode=True)
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                last_error = LLMError(f"LLM returned invalid JSON: {exc}")
                continue
            if not isinstance(parsed, dict):
                last_error = LLMError("LLM returned JSON that is not an object")
                continue
            return parsed
        raise last_error or LLMError("LLM returned invalid JSON")


class FakeLLMClient:
    """Deterministic fake for tests. No network, no real LLM."""

    def __init__(
        self,
        text: str = "fake response",
        json_response: dict[str, Any] | None = None,
        *,
        model: str = "fake",
    ):
        self.text = text
        self.json_response = json_response if json_response is not None else {"ok": True}
        self.calls: list[dict[str, Any]] = []
        # Recorded with judged findings (GEN-160), like a real model.
        self.model = model

    def complete(
        self, prompt: str, *, system: str | None = None, json_mode: bool = False
    ) -> str:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": json_mode})
        return self.text

    def complete_json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": True})
        return dict(self.json_response)


def llm_model_name(client: LLMClient) -> str:
    """The model a client will call, for recording with findings.

    Real clients carry it on their config; the fake carries a
    ``model`` attribute. Unknown clients record as ``"unknown"``
    rather than guessing (GEN-160).
    """
    model = getattr(client, "model", None)
    if isinstance(model, str) and model:
        return model
    config = getattr(client, "config", None)
    config_model = getattr(config, "model", None)
    if isinstance(config_model, str) and config_model:
        return config_model
    return "unknown"


def build_llm_client(
    config: LLMConfig | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> OpenAICompatibleClient:
    """Build the real client from the code-configured settings."""
    return OpenAICompatibleClient(config or get_llm_config(), transport=transport)
