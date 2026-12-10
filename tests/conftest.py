"""Shared test fixtures. No real family data, no real credentials."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# Pin LLM settings to the code defaults. Deleting the variables is
# not enough: the CLI reloads .env (override=False) on every
# invocation, which refills them from the owner's real .env and
# would point tests at his live model. Values already present in
# the environment win over .env, so pinning is hermetic. Tests
# that need specific values setenv over these.
_LLM_ENV_PINS = {
    "GENEALOGY_LLM_PROVIDER": "ollama",
    "GENEALOGY_LLM_BASE_URL": "http://localhost:11434/v1",
    "GENEALOGY_LLM_MODEL": "change-me",
    "GENEALOGY_LLM_TEMPERATURE": "0.2",
    "GENEALOGY_LLM_MAX_TOKENS": "1024",
    "GENEALOGY_LLM_TIMEOUT_SECONDS": "60",
    "GENEALOGY_LLM_MAX_RETRIES": "2",
}


@pytest.fixture(autouse=True)
def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests must not inherit LLM settings from env or .env."""
    for var, value in _LLM_ENV_PINS.items():
        monkeypatch.setenv(var, value)
    monkeypatch.delenv("GENEALOGY_WIKITREE_APP_ID", raising=False)
    yield


@pytest.fixture(autouse=True)
def _reset_genealogy_logger() -> Iterator[None]:
    """Each test gets a fresh `genealogy_agent` logger (no handler leakage)."""
    logger = logging.getLogger("genealogy_agent")
    yield
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

# Make the repo root importable when tests run from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture()
def example_config_text() -> str:
    return (Path(__file__).resolve().parent.parent / "config.example.yaml").read_text(
        encoding="utf-8"
    )


@pytest.fixture()
def tree_store(tmp_path: Path):
    """A TreeStore in a temp data dir (never the real data/ dir)."""
    from genealogy_agent.tree.store import TreeStore

    return TreeStore(tmp_path / "data")
