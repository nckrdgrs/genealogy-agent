"""Logging tests (GEN-003): run IDs, rotation, per-run dirs, no secrets."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from genealogy_agent.logging_setup import (
    get_run_id,
    new_run_id,
    set_run_id,
    setup_logging,
)


def _fresh_logger(name: str = "genealogy_agent") -> logging.Logger:
    logger = logging.getLogger(name)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    return logger


def test_run_id_in_log_lines(tmp_path: Path) -> None:
    _fresh_logger()
    _logger, run_id, run_dir = setup_logging(tmp_path / "logs", run_id="test-run-123")
    assert run_id == "test-run-123"
    assert get_run_id() == "test-run-123"
    logging.getLogger("genealogy_agent").info("hello world")
    agent_log = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    run_log = (run_dir / "run.log").read_text(encoding="utf-8")
    assert "run_id=test-run-123" in agent_log
    assert "hello world" in agent_log
    assert "run_id=test-run-123" in run_log
    assert (tmp_path / "logs" / "runs" / "test-run-123").is_dir()


def test_new_run_id_is_unique() -> None:
    assert new_run_id() != new_run_id()
    assert len(new_run_id()) == 32  # uuid4 hex


def test_rotating_handler_configured(tmp_path: Path) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs")
    logger = logging.getLogger("genealogy_agent")
    rotating: list[logging.handlers.RotatingFileHandler] = [
        h
        for h in logger.handlers
        if isinstance(h, logging.handlers.RotatingFileHandler)
    ]
    assert len(rotating) == 1
    assert rotating[0].maxBytes == 1_048_576
    assert rotating[0].backupCount == 5


def test_api_key_is_redacted_from_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_API_KEY", "sk-test-secret-123")
    _fresh_logger()
    setup_logging(tmp_path / "logs", run_id="redact-run")
    logger = logging.getLogger("genealogy_agent")
    logger.info("calling with api_key=sk-test-secret-123 and more")
    logger.info("Authorization: Bearer sk-test-secret-123")
    text = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    assert "sk-test-secret-123" not in text
    assert "***" in text


def test_set_run_id_changes_context() -> None:
    set_run_id("abc")
    assert get_run_id() == "abc"
    set_run_id("def")
    assert get_run_id() == "def"
