"""CLI tests (GEN-004): status, --help, --json, with no tree yet."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.llm import config as llm_config
from genealogy_agent.llm.config import LLMConfig

runner = CliRunner()


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "tree:\n  generations_target: 4\n"
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    return config


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run the CLI with cwd + HOME-independent config in a temp dir."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_status_reports_no_tree_yet(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "status"])
    assert result.exit_code == 0, result.output
    assert "no tree seeded yet" in result.output
    assert "Generations target: 4" in result.output


def test_status_json(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["status"] == "ok"
    assert payload["tree_seeded"] is False
    assert payload["generations_target"] == 4
    assert payload["research_strategy"] == "priority"
    assert payload["auto_add_enabled"] is False
    assert payload["run_id"]


def test_bare_json_flag_runs_status(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["tree_seeded"] is False


def test_help(isolated: Path) -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "status" in result.output
    assert "llm-smoke" in result.output


def test_status_help(isolated: Path) -> None:
    result = runner.invoke(app, ["status", "--help"])
    assert result.exit_code == 0
    assert "--json" in result.output


def test_bad_config_exits_with_error(isolated: Path) -> None:
    bad = isolated / "bad.yaml"
    bad.write_text("research:\n  strategy: sideways\n", encoding="utf-8")
    result = runner.invoke(app, ["--config", str(bad), "status"])
    assert result.exit_code == 2
    assert "Configuration error" in result.output


def test_status_creates_run_log(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "status"])
    assert result.exit_code == 0, result.output
    assert (isolated / "logs" / "agent.log").is_file()
    run_dirs = list((isolated / "logs" / "runs").iterdir())
    assert len(run_dirs) == 1
    assert (run_dirs[0] / "run.log").is_file()


def test_llm_smoke_refuses_placeholder_model(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pin the placeholder explicitly: the owner's real model in
    # llm/config.py must not change what this test asserts.
    monkeypatch.setattr(llm_config, "DEFAULT_LLM_CONFIG", LLMConfig())
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "llm-smoke"])
    assert result.exit_code == 1
    assert "placeholder" in result.output
