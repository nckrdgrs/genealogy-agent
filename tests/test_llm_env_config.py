"""LLM env-var config tests: GENEALOGY_LLM_* overrides code defaults.

No network, no real LLM. Env vars are set with monkeypatch, so nothing
leaks into the ambient environment.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy_agent.llm import config as llm_config
from genealogy_agent.llm.config import LLMConfig, get_llm_config, load_llm_env


def _unpin_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove conftest's hermetic pins to test true-unset behaviour."""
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


def test_no_env_vars_returns_code_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _unpin_llm_env(monkeypatch)
    assert get_llm_config() is llm_config.DEFAULT_LLM_CONFIG


def test_env_vars_override_model_and_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_PROVIDER", "lm_studio")
    monkeypatch.setenv("GENEALOGY_LLM_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("GENEALOGY_LLM_MODEL", "local-model")
    config = get_llm_config()
    assert config.provider == "lm_studio"
    assert config.base_url == "http://localhost:1234/v1"
    assert config.model == "local-model"
    assert not config.is_placeholder_model
    # Untouched fields keep the code default.
    assert config.temperature == llm_config.DEFAULT_LLM_CONFIG.temperature


def test_env_vars_override_numerics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_TEMPERATURE", "0.7")
    monkeypatch.setenv("GENEALOGY_LLM_MAX_TOKENS", "512")
    monkeypatch.setenv("GENEALOGY_LLM_TIMEOUT_SECONDS", "30.5")
    monkeypatch.setenv("GENEALOGY_LLM_MAX_RETRIES", "5")
    config = get_llm_config()
    assert config.temperature == 0.7
    assert config.max_tokens == 512
    assert config.timeout_seconds == 30.5
    assert config.max_retries == 5


def test_empty_env_var_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    _unpin_llm_env(monkeypatch)
    monkeypatch.setenv("GENEALOGY_LLM_MODEL", "")
    assert get_llm_config() is llm_config.DEFAULT_LLM_CONFIG


def test_bad_numeric_env_var_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_MAX_TOKENS", "lots")
    with pytest.raises(ValueError, match="GENEALOGY_LLM_MAX_TOKENS"):
        get_llm_config()


def test_env_overrides_pinned_code_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Env vars apply on top of whatever the code default is set to."""
    sentinel = LLMConfig(model="code-model", base_url="http://localhost:11434/v1")
    monkeypatch.setattr(llm_config, "DEFAULT_LLM_CONFIG", sentinel)
    monkeypatch.setenv("GENEALOGY_LLM_MODEL", "env-model")
    config = get_llm_config()
    assert config.model == "env-model"
    assert config.base_url == sentinel.base_url


def test_dotenv_file_is_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("GENEALOGY_LLM_MODEL=dotenv-model\n", encoding="utf-8")
    monkeypatch.delenv("GENEALOGY_LLM_MODEL", raising=False)
    load_llm_env(dotenv_path=dotenv)
    try:
        assert get_llm_config().model == "dotenv-model"
    finally:
        monkeypatch.delenv("GENEALOGY_LLM_MODEL", raising=False)
