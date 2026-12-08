"""LLM client (GEN-090, SPEC §9.3).

One module owns all LLM access. No other module imports an LLM SDK or
uses httpx to talk to an LLM.

- ``LLMClient`` — Protocol: ``complete()``, ``complete_json()``, and
  ``complete_with_tools()`` (Sprint 7b tool-calling/hybrid).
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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx

from genealogy_agent.llm.config import LLMConfig, get_llm_config

__all__ = [
    "FakeLLMClient",
    "LLMClient",
    "LLMError",
    "LLMToolCall",
    "ToolChatResponse",
    "OpenAICompatibleClient",
    "build_llm_client",
    "llm_model_name",
]

logger = logging.getLogger("genealogy_agent.llm")

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class LLMError(Exception):
    """Raised when an LLM call fails after retries, or returns bad output."""


@dataclass(frozen=True)
class LLMToolCall:
    """One tool call the model asked for (Sprint 7b).

    ``arguments`` is the parsed JSON object, or ``None`` when the
    model sent malformed/non-object arguments — ``error`` then says
    why, so the loop can report it back to the model instead of
    crashing or guessing.
    """

    id: str
    name: str
    arguments: dict[str, Any] | None
    raw_arguments: str = ""
    error: str = ""


@dataclass(frozen=True)
class ToolChatResponse:
    """One assistant turn in a tool-calling conversation."""

    content: str = ""
    tool_calls: tuple[LLMToolCall, ...] = ()


@runtime_checkable
class LLMClient(Protocol):
    def complete(
        self, prompt: str, *, system: str | None = None, json_mode: bool = False
    ) -> str: ...

    def complete_json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        system: str | None = None,
    ) -> ToolChatResponse: ...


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


    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        system: str | None = None,
    ) -> ToolChatResponse:
        """One tool-calling turn (OpenAI ``tools`` / ``tool_calls``).

        ``tools`` is the OpenAI function-schema list; ``messages``
        is the conversation so far (user/assistant/tool roles).
        Malformed tool-call arguments are returned as an
        ``LLMToolCall`` with ``arguments=None`` and an ``error``,
        never raised and never guessed.
        """
        wire: list[dict[str, Any]] = []
        if system:
            wire.append({"role": "system", "content": system})
        wire.extend(messages)
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": wire,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "tools": tools,
            "tool_choice": "auto",
        }
        data = self._post(payload)
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM response has no choices[0].message") from exc
        if not isinstance(message, dict):
            raise LLMError("LLM response message was not an object")
        content = message.get("content")
        calls: list[LLMToolCall] = []
        raw_calls = message.get("tool_calls") or []
        if isinstance(raw_calls, list):
            for index, raw in enumerate(raw_calls):
                calls.append(self._parse_tool_call(raw, index))
        return ToolChatResponse(
            content=content if isinstance(content, str) else "",
            tool_calls=tuple(calls),
        )

    @staticmethod
    def _parse_tool_call(raw: Any, index: int) -> LLMToolCall:
        call_id = f"call_{index}"
        name = ""
        raw_args = ""
        if isinstance(raw, dict):
            if isinstance(raw.get("id"), str) and raw["id"]:
                call_id = raw["id"]
            function = raw.get("function")
            if isinstance(function, dict):
                if isinstance(function.get("name"), str):
                    name = function["name"]
                args = function.get("arguments")
                if isinstance(args, str):
                    raw_args = args
                elif isinstance(args, dict):
                    return LLMToolCall(
                        id=call_id, name=name, arguments=dict(args),
                        raw_arguments=json.dumps(args),
                    )
        if not name:
            return LLMToolCall(
                id=call_id, name=name, arguments=None,
                raw_arguments=raw_args,
                error="tool call has no function name",
            )
        if not raw_args.strip():
            return LLMToolCall(id=call_id, name=name, arguments={})
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            return LLMToolCall(
                id=call_id, name=name, arguments=None,
                raw_arguments=raw_args,
                error=f"tool arguments are not valid JSON: {exc}",
            )
        if not isinstance(parsed, dict):
            return LLMToolCall(
                id=call_id, name=name, arguments=None,
                raw_arguments=raw_args,
                error="tool arguments must be a JSON object",
            )
        return LLMToolCall(
            id=call_id, name=name, arguments=parsed,
            raw_arguments=raw_args,
        )


class FakeLLMClient:
    """Deterministic fake for tests. No network, no real LLM."""

    def __init__(
        self,
        text: str = "fake response",
        json_response: dict[str, Any] | None = None,
        *,
        model: str = "fake",
        tool_responses: list[ToolChatResponse | Exception] | None = None,
        tool_handler: Callable[
            [list[dict[str, Any]], list[dict[str, Any]]], ToolChatResponse
        ] | None = None,
        json_handler: Callable[[str], dict[str, Any]] | None = None,
    ):
        self.text = text
        self.json_response = json_response if json_response is not None else {"ok": True}
        self.calls: list[dict[str, Any]] = []
        # Recorded with judged findings (GEN-160), like a real model.
        self.model = model
        # Scripted tool-calling turns (Sprint 7b): a queue, or a
        # handler that decides from the conversation so far (the
        # D7 harness fake agent). Handler wins when both are set.
        self.tool_responses = list(tool_responses or [])
        self.tool_handler = tool_handler
        self.json_handler = json_handler

    def complete(
        self, prompt: str, *, system: str | None = None, json_mode: bool = False
    ) -> str:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": json_mode})
        return self.text

    def complete_json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls.append({"prompt": prompt, "system": system, "json_mode": True})
        if self.json_handler is not None:
            return dict(self.json_handler(prompt))
        return dict(self.json_response)

    def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        system: str | None = None,
    ) -> ToolChatResponse:
        self.calls.append({
            "prompt": "", "system": system, "json_mode": False,
            "messages": messages, "tools": tools,
        })
        if self.tool_handler is not None:
            return self.tool_handler(messages, tools)
        if self.tool_responses:
            response = self.tool_responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return ToolChatResponse(content=self.text)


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
