"""CLI tests (Sprint 4a): scan-gaps, plan, queue --status, run-once."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree.fixture import build_golden_fixture

runner = CliRunner()


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "tree:\n  generations_target: 4\n"
        # Sprint 5a: run-once uses registry adapters; tests must
        # never hit the network, so only the mock is enabled here.
        "sources:\n"
        "  local_files: {enabled: false}\n"
        "  wikitree: {enabled: false}\n"
        "  public_archives: {enabled: false}\n"
        "  mock: {enabled: true}\n"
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


@pytest.fixture()
def seeded(isolated: Path):
    """A tree built from the golden fixture (synthetic, no real data).

    The fixture itself is complete, so one extra person with no
    birth claim is added — otherwise the gap scan finds nothing
    to work on.
    """
    from genealogy_agent.tree.schemas import (
        FamilyCreate,
        PersonCreate,
        PersonFamilyCreate,
    )
    from genealogy_agent.tree.store import TreeStore

    config = _write_config(isolated)
    store = TreeStore(isolated / "data", auto_sync=False)
    built = build_golden_fixture(store)
    # Zed has no birth claim (a gap to work on) but is Elias's child,
    # so he is one step from the fixture's approved evidence and his
    # tasks plan in range instead of parking.
    zed = store.create_person(
        PersonCreate(
            given_names="Zed", surname="Hawthorne", sex="M", status="deceased"
        )
    )
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=zed.id, family_id=family.id, role="child")
    )
    store.add_person_to_family(
        PersonFamilyCreate(
            person_id=built.root_person_id, family_id=family.id, role="spouse"
        )
    )
    return config, store


def test_scan_gaps_command(seeded) -> None:
    config, _ = seeded
    result = runner.invoke(app, ["--config", str(config), "scan-gaps"])
    assert result.exit_code == 0, result.output
    assert "tasks created" in result.output
    # Idempotent: a second scan creates nothing new.
    again = runner.invoke(app, ["--config", str(config), "scan-gaps"])
    assert again.exit_code == 0, again.output
    assert "0 tasks created" in again.output


def test_plan_command(seeded) -> None:
    config, _ = seeded
    runner.invoke(app, ["--config", str(config), "scan-gaps"])
    # The gap scan now also opens duplicate_review tasks (GEN-070),
    # so the default limit of 10 hides Zed's task: show them all.
    result = runner.invoke(app, ["--config", str(config), "plan", "--limit", "30"])
    assert result.exit_code == 0, result.output
    assert "Planner (priority)" in result.output
    # Rich wraps the long line, so check the pieces, not the phrase.
    assert "distance 1" in result.output
    assert "decayed" in result.output and "55.2" in result.output
    # The duplicate candidates are in the plan, with their type visible
    # (parentheses: Rich eats square brackets as markup).
    assert "(duplicate_review)" in result.output


def test_queue_status_filter(seeded) -> None:
    config, _ = seeded
    runner.invoke(app, ["--config", str(config), "scan-gaps"])
    result = runner.invoke(app, ["--config", str(config), "queue"])
    assert result.exit_code == 0, result.output
    assert "missing birth" in result.output or "missing death" in result.output
    parked = runner.invoke(
        app, ["--config", str(config), "queue", "--status", "parked"]
    )
    assert parked.exit_code == 0, parked.output
    bad = runner.invoke(app, ["--config", str(config), "queue", "--status", "nope"])
    assert bad.exit_code == 2


def test_run_once_command(seeded) -> None:
    config, _ = seeded
    result = runner.invoke(
        app, ["--config", str(config), "run-once", "--max-tasks", "1"]
    )
    assert result.exit_code == 0, result.output
    assert "attempted 1" in result.output
    assert "proposals" in result.output


def test_plan_with_invalid_strategy(isolated: Path) -> None:
    config = isolated / "config.yaml"
    config.write_text(
        "research:\n  strategy: sideways\n"
        "paths:\n"
        f"  data_dir: {isolated / 'data'}\n"
        f"  logs_dir: {isolated / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["--config", str(config), "plan"])
    assert result.exit_code == 2
    assert "Configuration error" in result.output
