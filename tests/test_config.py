"""Config loader tests (GEN-002): good, bad, and missing keys."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from genealogy_agent.config import ConfigError, default_config, load_config


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_example_config_loads_with_spec_defaults(example_config_text: str, tmp_path: Path) -> None:
    path = _write(tmp_path, example_config_text)
    config, used = load_config(path)
    assert used == path
    assert config.tree.generations_target == 4
    assert config.research.strategy == "priority"
    assert config.research.auto_add_enabled is False
    assert config.research.auto_add_threshold == 85
    assert config.research.propose_threshold == 60
    assert config.research.max_steps_from_approved_evidence == 3
    assert config.research.evidence_decay_per_step == 0.85
    assert config.scoring.method == "weighted"
    assert config.duplicates.method == "both"
    assert config.execution.mode == "daemon"
    assert config.llm.architecture == "hybrid"
    # Sources are dict-backed for N providers (GEN-084).
    assert config.sources.get("familysearch").enabled is False
    assert config.sources.get("local_files").enabled is True
    assert config.sources.get("wikitree").enabled is True
    # Terminal verbosity (GEN-164) defaults to INFO.
    assert config.logging.console_level == "INFO"


def test_empty_config_uses_defaults(tmp_path: Path) -> None:
    path = _write(tmp_path, "")
    config, _ = load_config(path)
    assert config == default_config()


def test_missing_file_uses_defaults_when_no_path_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Simulate a install with no config.yaml anywhere discoverable.
    monkeypatch.setattr("genealogy_agent.config.find_config_file", lambda: None)
    config, used = load_config()
    assert used is None
    assert config == default_config()


def test_explicit_missing_path_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "does-not-exist.yaml")


def test_unknown_key_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "research:\n  strategy: priority\n  bogus_key: 1\n")
    with pytest.raises(ConfigError, match="bogus_key"):
        load_config(path)


def test_unknown_top_level_key_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "reserch:\n  strategy: priority\n")
    with pytest.raises(ConfigError, match="reserch"):
        load_config(path)


def test_bad_strategy_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "research:\n  strategy: sideways\n")
    with pytest.raises(ConfigError, match="strategy"):
        load_config(path)


def test_bad_scoring_method_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "scoring:\n  method: vibes\n")
    with pytest.raises(ConfigError, match="method"):
        load_config(path)


def test_out_of_range_threshold_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "research:\n  auto_add_threshold: 101\n")
    with pytest.raises(ConfigError, match="auto_add_threshold"):
        load_config(path)


def test_decay_out_of_range_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "research:\n  evidence_decay_per_step: 1.5\n")
    with pytest.raises(ConfigError, match="evidence_decay_per_step"):
        load_config(path)


def test_bad_quiet_hours_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, 'research:\n  quiet_hours: "night time"\n')
    with pytest.raises(ConfigError, match="quiet_hours"):
        load_config(path)


def test_propose_above_auto_add_fails_fast(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "research:\n  propose_threshold: 90\n  auto_add_threshold: 85\n",
    )
    with pytest.raises(ConfigError, match="propose_threshold"):
        load_config(path)


def test_invalid_yaml_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "research: [unclosed\n")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_config(path)


def test_non_mapping_yaml_fails_fast(tmp_path: Path) -> None:
    path = _write(tmp_path, "- just\n- a\n- list\n")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(path)


def test_partial_config_merges_with_defaults(tmp_path: Path) -> None:
    path = _write(tmp_path, "research:\n  strategy: bfs\n")
    config, _ = load_config(path)
    assert config.research.strategy == "bfs"
    assert config.research.max_searches_per_task == 5  # default kept
    assert config.tree.generations_target == 4


def test_example_yaml_is_valid_yaml(example_config_text: str) -> None:
    data = yaml.safe_load(example_config_text)
    assert isinstance(data, dict)
    assert set(data) == {
        "tree",
        "research",
        "scoring",
        "duplicates",
        "execution",
        "llm",
        "webui",
        "sources",
        "privacy",
        "logging",
        "paths",
    }
