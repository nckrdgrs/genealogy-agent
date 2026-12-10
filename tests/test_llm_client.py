"""LLM client tests (GEN-090): mock HTTP only — no network, no real LLM."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from genealogy_agent.llm import config as llm_config
from genealogy_agent.llm.client import (
    FakeLLMClient,
    LLMError,
    OpenAICompatibleClient,
    build_llm_client,
)
from genealogy_agent.llm.config import LLMConfig


def _chat_response(content: str, usage: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": usage or {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }


Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, **overrides: Any) -> OpenAICompatibleClient:
    config = LLMConfig(
        provider="ollama",
        base_url="http://localhost:11434/v1",
        model="test-model",
        **overrides,
    )
    return OpenAICompatibleClient(config, transport=httpx.MockTransport(handler))


def test_complete_returns_text() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json=_chat_response("hello there"))

    client = _client(handler)
    assert client.complete("Say hello") == "hello there"
    assert seen["url"] == "http://localhost:11434/v1/chat/completions"
    assert seen["body"]["model"] == "test-model"
    assert seen["body"]["messages"][-1] == {"role": "user", "content": "Say hello"}
    assert seen["auth"] is None  # no key set: no Authorization header sent
    client.close()


def test_complete_sends_system_prompt_and_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_API_KEY", "sk-test-key")
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_response("ok"))

    client = _client(handler)
    assert client.complete("hi", system="You are helpful.") == "ok"
    assert seen["auth"] == "Bearer sk-test-key"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "You are helpful."}
    client.close()


def test_complete_json_parses_object() -> None:
    client = _client(lambda r: httpx.Response(200, json=_chat_response('{"birth_year": 1842}')))
    assert client.complete_json("extract") == {"birth_year": 1842}
    client.close()


def test_complete_json_retries_invalid_then_fails() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_chat_response("not json at all"))

    client = _client(handler)
    with pytest.raises(LLMError, match="invalid JSON"):
        client.complete_json("extract")
    assert calls["n"] == 2  # one retry, then fail — never guess
    client.close()


def test_complete_json_rejects_non_object() -> None:
    client = _client(lambda r: httpx.Response(200, json=_chat_response("[1, 2, 3]")))
    with pytest.raises(LLMError, match="not an object"):
        client.complete_json("extract")
    client.close()


def test_retry_on_429_then_success() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json=_chat_response("second try"))

    client = _client(handler)
    assert client.complete("hi") == "second try"
    assert calls["n"] == 2
    client.close()


def test_server_error_after_retries() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, text="boom")

    client = _client(handler, max_retries=1)
    with pytest.raises(LLMError, match="HTTP 500"):
        client.complete("hi")
    assert calls["n"] == 2
    client.close()


def test_connection_error_raises_llm_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler, max_retries=0)
    with pytest.raises(LLMError, match="LLM request failed"):
        client.complete("hi")
    client.close()


def test_missing_choices_raises_llm_error() -> None:
    client = _client(lambda r: httpx.Response(200, json={"choices": []}))
    with pytest.raises(LLMError, match="no choices"):
        client.complete("hi")
    client.close()


def test_fake_client() -> None:
    fake = FakeLLMClient(text="canned", json_response={"a": 1})
    assert fake.complete("anything") == "canned"
    assert fake.complete_json("anything") == {"a": 1}
    assert len(fake.calls) == 2


def test_build_client_uses_code_config(monkeypatch: pytest.MonkeyPatch) -> None:
    # The client must follow whatever DEFAULT_LLM_CONFIG is set to —
    # the test pins a known config instead of assuming the placeholder
    # is still in place (the owner may have set a real model).
    sentinel = LLMConfig(model="test-model", base_url="http://localhost:11434/v1")
    monkeypatch.setattr(llm_config, "DEFAULT_LLM_CONFIG", sentinel)
    # conftest pins GENEALOGY_LLM_* for hermeticity; env would
    # override the sentinel, so unpin for this identity check.
    for var in (
        "GENEALOGY_LLM_PROVIDER",
        "GENEALOGY_LLM_BASE_URL",
        "GENEALOGY_LLM_MODEL",
        "GENEALOGY_LLM_TEMPERATURE",
        "GENEALOGY_LLM_MAX_TOKENS",
        "GENEALOGY_LLM_TIMEOUT_SECONDS",
        "GENEALOGY_LLM_MAX_RETRIES",
    ):
        monkeypatch.delenv(var, raising=False)
    client = build_llm_client()
    assert client.config is sentinel
    client.close()


def test_client_construction_ignores_proxy_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ambient proxy vars must not break or reroute the LLM client."""
    monkeypatch.setenv("ALL_PROXY", "http://not-a-real-proxy:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://not-a-real-proxy:3128")
    monkeypatch.setenv("http_proxy", "http://not-a-real-proxy:3128")
    client = build_llm_client()
    assert client.config.base_url == "http://localhost:11434/v1"
    client.close()


def test_no_module_outside_llm_client_talks_to_an_llm() -> None:
    """Guardrail: httpx only in the two HTTP seams.

    llm/client.py talks to the LLM; research/http_adapter.py
    (Sprint 5a) talks to source providers. Nothing else may
    import httpx, so no module can quietly make network calls.
    """
    repo = Path(__file__).resolve().parent.parent / "genealogy_agent"
    allowed = {("llm", "client.py"), ("research", "http_adapter.py")}
    offenders = []
    for path in repo.rglob("*.py"):
        if (path.parent.name, path.name) in allowed:
            continue
        text = path.read_text(encoding="utf-8")
        if "import httpx" in text or "from httpx" in text:
            offenders.append(str(path.relative_to(repo)))
    assert offenders == []
