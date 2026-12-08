"""Logging tests (GEN-003, console verbosity GEN-164/165).

Run IDs, rotation, per-run dirs, no secrets — plus the terminal
console handler: present/absent per level, filtering, redaction,
no duplicate handlers, level changes, config validation, and the
CLI -v/-q overrides with stdout kept clean.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent import cli as cli_module
from genealogy_agent.cli import app
from genealogy_agent.config import ConfigError, load_config
from genealogy_agent.logging_setup import (
    console_level_value,
    get_run_id,
    new_run_id,
    set_run_id,
    setup_logging,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def _reset_console_override() -> Iterator[None]:
    yield
    cli_module._CONSOLE_LEVEL_OVERRIDE = None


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


# -- GEN-164: console handler ----------------------------------------------


def _console_handlers() -> list[logging.Handler]:
    logger = logging.getLogger("genealogy_agent")
    return [
        h for h in logger.handlers if getattr(h, "_genealogy_console", False)
    ]


@pytest.mark.parametrize(
    ("level_name", "level_value"),
    [
        ("DEBUG", logging.DEBUG),
        ("INFO", logging.INFO),
        ("WARNING", logging.WARNING),
        ("ERROR", logging.ERROR),
        ("CRITICAL", logging.CRITICAL),
        ("debug", logging.DEBUG),  # case-insensitive
    ],
)
def test_console_handler_present_per_level(
    tmp_path: Path, level_name: str, level_value: int
) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level=level_name)
    handlers = _console_handlers()
    assert len(handlers) == 1
    assert handlers[0].level == level_value
    # Same run-id + secret-redaction filters as the file handlers.
    filter_names = {type(f).__name__ for f in handlers[0].filters}
    assert filter_names == {"_RunIdFilter", "_SecretRedactingFilter"}


@pytest.mark.parametrize("level_name", ["OFF", "off", None])
def test_console_handler_absent_when_off(
    tmp_path: Path, level_name: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level=level_name)
    assert _console_handlers() == []
    logging.getLogger("genealogy_agent").warning("file only please")
    captured = capsys.readouterr()
    assert "file only please" not in captured.err
    assert "file only please" not in captured.out
    # File logging still happened.
    text = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    assert "file only please" in text


def test_console_level_actually_filters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level="WARNING")
    logger = logging.getLogger("genealogy_agent")
    logger.info("info line")
    logger.warning("warning line")
    logger.error("error line")
    captured = capsys.readouterr()
    assert "info line" not in captured.err
    assert "warning line" in captured.err
    assert "error line" in captured.err
    assert captured.out == ""  # logs never touch stdout
    # The file still got the INFO line (file level unchanged).
    text = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    assert "info line" in text


def test_console_debug_does_not_leak_into_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level="DEBUG")
    logger = logging.getLogger("genealogy_agent")
    logger.debug("debug detail")
    logger.info("info line")
    captured = capsys.readouterr()
    assert "debug detail" in captured.err
    text = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    assert "debug detail" not in text  # file level stays INFO
    assert "info line" in text


def test_console_redacts_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GENEALOGY_LLM_API_KEY", "sk-test-secret-456")
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level="INFO")
    logging.getLogger("genealogy_agent").info(
        "calling with api_key=sk-test-secret-456"
    )
    captured = capsys.readouterr()
    assert "sk-test-secret-456" not in captured.err
    assert "***" in captured.err


def test_file_handlers_unchanged_by_console_level(tmp_path: Path) -> None:
    _fresh_logger()
    _logger, _run_id, run_dir = setup_logging(
        tmp_path / "logs", run_id="fmt-run", console_level="DEBUG"
    )
    logging.getLogger("genealogy_agent").info("format check")
    agent_log = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    run_log = (run_dir / "run.log").read_text(encoding="utf-8")
    # Same file format as before GEN-164, in both files.
    pattern = (
        r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} "
        r"run_id=fmt-run genealogy_agent INFO format check$"
    )
    assert re.search(pattern, agent_log, flags=re.MULTILINE)
    assert re.search(pattern, run_log, flags=re.MULTILINE)
    logger = logging.getLogger("genealogy_agent")
    file_handlers = [
        h for h in logger.handlers if isinstance(h, logging.FileHandler)
    ]
    assert file_handlers
    assert all(h.level == logging.INFO for h in file_handlers)


def test_repeat_setup_no_duplicate_console_handler_and_level_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fresh_logger()
    setup_logging(tmp_path / "logs", console_level="INFO")
    setup_logging(tmp_path / "logs", console_level="INFO")
    assert len(_console_handlers()) == 1
    # A level change between calls takes effect on the same handler.
    setup_logging(tmp_path / "logs", console_level="WARNING")
    handlers = _console_handlers()
    assert len(handlers) == 1
    assert handlers[0].level == logging.WARNING
    logging.getLogger("genealogy_agent").info("suppressed now")
    assert "suppressed now" not in capsys.readouterr().err
    # OFF removes it; a later level re-adds exactly one.
    setup_logging(tmp_path / "logs", console_level="OFF")
    assert _console_handlers() == []
    setup_logging(tmp_path / "logs", console_level="ERROR")
    handlers = _console_handlers()
    assert len(handlers) == 1
    assert handlers[0].level == logging.ERROR


def test_invalid_console_level_fails_fast(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "logging:\n  console_level: LOUD\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="console_level"):
        load_config(config)
    _fresh_logger()
    with pytest.raises(ValueError, match="console_level"):
        setup_logging(tmp_path / "logs", console_level="LOUD")


def test_console_level_config_case_insensitive(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "logging:\n  console_level: debug\n", encoding="utf-8"
    )
    loaded, _ = load_config(config)
    assert loaded.logging.console_level == "DEBUG"
    config.write_text(
        "logging:\n  console_level: ' off '\n", encoding="utf-8"
    )
    loaded, _ = load_config(config)
    assert loaded.logging.console_level == "OFF"
    # Unquoted OFF is YAML boolean False; accepted as OFF too.
    config.write_text(
        "logging:\n  console_level: OFF\n", encoding="utf-8"
    )
    loaded, _ = load_config(config)
    assert loaded.logging.console_level == "OFF"
    assert console_level_value("OFF") is None
    assert console_level_value("warning") == logging.WARNING


# -- GEN-165: CLI wiring + -v/-q overrides -----------------------------------


def _write_cli_config(tmp_path: Path, console_level: str | None = None) -> Path:
    config = tmp_path / "config.yaml"
    text = (
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n"
    )
    if console_level is not None:
        text += f"logging:\n  console_level: {console_level}\n"
    config.write_text(text, encoding="utf-8")
    return config


def test_status_json_stdout_unpolluted_logs_on_stderr(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path)
    result = runner.invoke(app, ["--config", str(config), "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)  # stdout is pure JSON
    assert payload["console_log_level"] == "INFO"
    assert "status checked" not in result.stdout
    assert "status checked" in result.stderr


def test_status_honours_config_off(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path, console_level="OFF")
    result = runner.invoke(app, ["--config", str(config), "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["console_log_level"] == "OFF"
    assert "status checked" not in result.stderr


def test_quiet_flag_overrides_config(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path, console_level="INFO")
    result = runner.invoke(
        app, ["--config", str(config), "-q", "status", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["console_log_level"] == "WARNING"
    assert "status checked" not in result.stderr  # INFO suppressed


def test_verbose_flag_overrides_config_off(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path, console_level="OFF")
    result = runner.invoke(
        app, ["--config", str(config), "--verbose", "status", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["console_log_level"] == "DEBUG"
    assert "status checked" in result.stderr


def test_verbose_and_quiet_together_rejected(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path)
    result = runner.invoke(
        app, ["--config", str(config), "-v", "-q", "status"]
    )
    assert result.exit_code == 2
    assert "only one of" in result.output


def test_status_shows_console_log_level(tmp_path: Path) -> None:
    config = _write_cli_config(tmp_path, console_level="WARNING")
    result = runner.invoke(app, ["--config", str(config), "status"])
    assert result.exit_code == 0, result.output
    assert "Console log level: WARNING" in result.stdout
