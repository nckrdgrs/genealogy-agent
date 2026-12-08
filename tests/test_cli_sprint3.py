"""CLI tests (Sprint 3): review, person, queue, log, conflicts, webui."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.schemas import ClaimCreate, PersonCreate
from genealogy_agent.tree.store import TreeStore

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
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _seed_person(data_dir: Path) -> str:
    store = TreeStore(data_dir)
    return store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    ).id


def test_review_list_and_approve(isolated: Path) -> None:
    config = _write_config(isolated)
    store = TreeStore(isolated / "data")
    person_id = _seed_person(isolated / "data")
    proposal = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1842", "confidence": 80,
            },
        },
    )
    result = runner.invoke(app, ["--config", str(config), "review"])
    assert result.exit_code == 0, result.output
    assert proposal.id in result.output
    result = runner.invoke(
        app,
        ["--config", str(config), "review", "approve", proposal.id,
         "--note", "matches the register"],
    )
    assert result.exit_code == 0, result.output
    assert "approved" in result.output
    assert store.get_proposal(proposal.id).status == "approved"
    assert len(store.list_claims(subject_id=person_id)) == 1


def test_review_reject_and_defer(isolated: Path) -> None:
    config = _write_config(isolated)
    store = TreeStore(isolated / "data")
    person_id = _seed_person(isolated / "data")
    proposal = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1842", "confidence": 80,
            },
        },
    )
    result = runner.invoke(
        app,
        ["--config", str(config), "review", "reject", proposal.id,
         "--note", "wrong person"],
    )
    assert result.exit_code == 0, result.output
    assert store.get_proposal(proposal.id).status == "rejected"
    # --note is required: Typer reports the missing option.
    proposal2 = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1843", "confidence": 80,
            },
        },
    )
    result = runner.invoke(
        app, ["--config", str(config), "review", "approve", proposal2.id]
    )
    assert result.exit_code != 0
    assert store.get_proposal(proposal2.id).status == "pending"


def test_review_edit_applies_edits(isolated: Path) -> None:
    config = _write_config(isolated)
    store = TreeStore(isolated / "data")
    person_id = _seed_person(isolated / "data")
    proposal = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1842", "confidence": 80,
            },
        },
    )
    result = runner.invoke(
        app,
        ["--config", str(config), "review", "edit", proposal.id,
         "--note", "year was misread",
         "--edits", json.dumps({"date_raw": "1843"})],
    )
    assert result.exit_code == 0, result.output
    claims = store.list_claims(subject_id=person_id, claim_type="birth")
    assert claims[0].date_raw == "1843"


def test_person_queue_and_log_commands(isolated: Path) -> None:
    config = _write_config(isolated)
    store = TreeStore(isolated / "data")
    result_fixture = build_golden_fixture(store)
    root_id = result_fixture.root_person_id
    result = runner.invoke(app, ["--config", str(config), "person", root_id])
    assert result.exit_code == 0, result.output
    assert "Elias Hawthorne" in result.output
    assert "birth" in result.output
    result = runner.invoke(app, ["--config", str(config), "queue"])
    assert result.exit_code == 0, result.output
    assert "No open research tasks" in result.output
    result = runner.invoke(app, ["--config", str(config), "log", "--person", root_id])
    assert result.exit_code == 0, result.output
    assert "Research log" in result.output
    result = runner.invoke(app, ["--config", str(config), "person", "missing"])
    assert result.exit_code == 1


def test_undo_audit_command(isolated: Path) -> None:
    config = _write_config(isolated)
    store = TreeStore(isolated / "data")
    person_id = _seed_person(isolated / "data")
    claim = store.add_claim(
        ClaimCreate(
            subject_id=person_id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    entry = next(
        row for row in store.list_audit(limit=1000)
        if row.action == "add_claim" and row.entity_id == claim.id
    )
    result = runner.invoke(
        app, ["--config", str(config), "undo-audit", entry.id]
    )
    assert result.exit_code == 0, result.output
    assert store.get_claim(claim.id) is None
    result = runner.invoke(app, ["--config", str(config), "undo-audit", "missing"])
    assert result.exit_code == 1


def test_webui_refuses_non_loopback_host(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(
        app, ["--config", str(config), "webui", "--host", "0.0.0.0", "--port", "8123"]
    )
    assert result.exit_code == 2
    assert "127.0.0.1" in result.output
