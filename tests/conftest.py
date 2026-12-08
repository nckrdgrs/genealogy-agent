"""Shared test fixtures. No real family data, no real credentials."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

_LLM_ENV_VARS = (
    "GENEALOGY_LLM_PROVIDER",
    "GENEALOGY_LLM_BASE_URL",
    "GENEALOGY_LLM_MODEL",
    "GENEALOGY_LLM_TEMPERATURE",
    "GENEALOGY_LLM_MAX_TOKENS",
    "GENEALOGY_LLM_TIMEOUT_SECONDS",
    "GENEALOGY_LLM_MAX_RETRIES",
    "GENEALOGY_WIKITREE_APP_ID",
)


@pytest.fixture(autouse=True)
def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests must not inherit LLM settings from the ambient environment."""
    for var in _LLM_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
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
