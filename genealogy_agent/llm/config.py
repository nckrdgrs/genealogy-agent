"""LLM configuration — model + endpoint (GEN-090).

Precedence, highest first:
  1. An ``LLMConfig`` passed explicitly (code / tests).
  2. Environment variables (see ``_ENV_VARS``), loaded from the
     process environment and from a ``.env`` file in the project
     directory (real environment beats the ``.env`` file).
     Copy ``.env.example`` to ``.env`` and fill in your values.
  3. ``DEFAULT_LLM_CONFIG`` below, in code.

The model is NOT in config.yaml. Do not hard-code an API key here:
the key comes from the environment (see ``api_key_env_var``) at
runtime, and is never logged.

Defaults are deliberately a placeholder: ``model="change-me"`` and the
local Ollama-compatible base URL. The owner picks a real model before
running research (SPEC §20 Q2). ``genealogy llm-smoke`` refuses to call
an endpoint while the model is still the placeholder.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

__all__ = ["DEFAULT_LLM_CONFIG", "LLMConfig", "get_llm_config", "load_llm_env"]


def load_llm_env(dotenv_path: str | Path | None = None) -> None:
    """Load ``.env`` values into the environment (never overriding it).

    With no path, searches upward from the working directory, so a
    ``.env`` at the project root is found when the CLI runs from
    anywhere inside the project.
    """
    load_dotenv(dotenv_path=dotenv_path)


load_llm_env()


@dataclass(frozen=True)
class LLMConfig:
    """Model + endpoint settings. Edit the defaults in code, not in env."""

    provider: str = "ollama"
    base_url: str = "http://localhost:11434/v1"
    model: str = "change-me"
    temperature: float = 0.2
    max_tokens: int = 1024
    timeout_seconds: float = 60.0
    max_retries: int = 2
    # Name of the env var holding the API key for remote endpoints.
    # Local endpoints (Ollama / LM Studio) need no key.
    api_key_env_var: str = "GENEALOGY_LLM_API_KEY"

    @property
    def api_key(self) -> str:
        """API key from the environment only. Empty for local endpoints."""
        return os.environ.get(self.api_key_env_var, "")

    @property
    def is_placeholder_model(self) -> bool:
        return self.model.strip().lower() in {"", "change-me", "placeholder"}


# ---------------------------------------------------------------------------
# CHANGE ME: pick your model + endpoint here, then run `genealogy llm-smoke`.
# Examples (uncomment one, or write your own):
#   LLMConfig(provider="ollama", base_url="http://localhost:11434/v1",
#             model="llama3.1:8b")
#   LLMConfig(provider="lm_studio", base_url="http://localhost:1234/v1",
#             model="local-model")
#   LLMConfig(provider="openai_compatible",
#             base_url="https://api.example.com/v1", model="remote-model")
# ---------------------------------------------------------------------------
DEFAULT_LLM_CONFIG = LLMConfig()

# Environment variables that override the code defaults above.
# String settings are used as-is; numeric settings must parse, and a
# bad value fails fast with the variable named (rather than silently
# falling back to a different model or limit).
_ENV_VARS: dict[str, str] = {
    "GENEALOGY_LLM_PROVIDER": "provider",
    "GENEALOGY_LLM_BASE_URL": "base_url",
    "GENEALOGY_LLM_MODEL": "model",
}
_ENV_NUMERIC_VARS: dict[str, tuple[str, type[float] | type[int]]] = {
    "GENEALOGY_LLM_TEMPERATURE": ("temperature", float),
    "GENEALOGY_LLM_MAX_TOKENS": ("max_tokens", int),
    "GENEALOGY_LLM_TIMEOUT_SECONDS": ("timeout_seconds", float),
    "GENEALOGY_LLM_MAX_RETRIES": ("max_retries", int),
}


def _env_overrides() -> dict[str, Any]:
    """Read the LLM environment variables, if any are set."""
    overrides: dict[str, Any] = {}
    for var, field in _ENV_VARS.items():
        value = os.environ.get(var)
        if value is not None and value != "":
            overrides[field] = value
    for var, (field, cast) in _ENV_NUMERIC_VARS.items():
        value = os.environ.get(var)
        if value is not None and value != "":
            try:
                overrides[field] = cast(value)
            except ValueError as exc:
                raise ValueError(
                    f"{var} must be a {cast.__name__}, got {value!r}"
                ) from exc
    return overrides


def get_llm_config() -> LLMConfig:
    """Return the configured LLM settings (the single source of truth).

    ``DEFAULT_LLM_CONFIG``, with any ``GENEALOGY_LLM_*`` environment
    variables applied on top. With no such variables set, the code
    default is returned unchanged.
    """
    overrides = _env_overrides()
    if not overrides:
        return DEFAULT_LLM_CONFIG
    return replace(DEFAULT_LLM_CONFIG, **overrides)
