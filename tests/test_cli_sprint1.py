"""CLI tests (Sprint 1): backup, export, status with a tree (GEN-015/016)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree.schemas import ClaimCreate, PersonCreate
from genealogy_agent.tree.store import TreeStore

runner = CliRunner()


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        # Sprint 9: export tests assert guardrail mode.
        "privacy:\n  include_living: false\n"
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


def _seed_tree(data_dir: Path) -> None:
    store = TreeStore(data_dir)
    john = store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=85,
        )
    )
    young = store.create_person(PersonCreate(given_names="Baby", surname="Smith", sex="F"))
    store.add_claim(
        ClaimCreate(
            subject_id=young.id, claim_type="birth", date_raw="2020",
            status="approved", confidence=90,
        )
    )


def test_backup_copies_tree_and_evidence(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    result = runner.invoke(app, ["--config", str(config), "backup"])
    assert result.exit_code == 0, result.output
    backups = list((isolated / "data" / "backups").iterdir())
    assert len(backups) == 1
    dest = backups[0]
    assert (dest / "tree.db").is_file()
    assert (dest / "tree.json").is_file()
    assert (dest / "tree.ged").is_file()
    assert (dest / "evidence").is_dir()
    assert "Backup written to" in result.output
    # The backup is logged in the audit_log table (GEN-159: the
    # table is authoritative; logs/audit.jsonl is gone), and the
    # backup DB contains its own entry.
    assert not (isolated / "logs" / "audit.jsonl").exists()
    backup_store = TreeStore(dest, auto_sync=False)
    assert any(
        row.action == "backup" for row in backup_store.list_audit(limit=1000)
    )


def test_backup_with_explicit_out(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    out = isolated / "my-backup"
    result = runner.invoke(app, ["--config", str(config), "backup", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert (out / "tree.db").is_file()
    assert (out / "tree.json").is_file()


def test_backup_without_tree_fails(isolated: Path) -> None:
    config = _write_config(isolated)
    result = runner.invoke(app, ["--config", str(config), "backup"])
    assert result.exit_code == 1
    assert "No tree to back up" in result.output


def test_export_gedcom_excludes_living_when_include_living_false(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    out = isolated / "tree.ged"
    result = runner.invoke(
        app, ["--config", str(config), "export", "--format", "gedcom", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    text = out.read_text(encoding="utf-8")
    assert "John /Smith/" in text
    assert "Baby /Smith/" not in text


def test_export_gedcom_include_living(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    out = isolated / "tree.ged"
    result = runner.invoke(
        app,
        ["--config", str(config), "export", "--format", "gedcom",
         "--out", str(out), "--include-living"],
    )
    assert result.exit_code == 0, result.output
    text = out.read_text(encoding="utf-8")
    assert "Baby /Smith/" in text


def test_export_json_is_full_canonical_copy(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    out = isolated / "tree.json"
    # GEN-131 + Sprint 9: with include_living=false, unfiltered
    # JSON refuses without the flag.
    refused = runner.invoke(
        app, ["--config", str(config), "export", "--format", "json", "--out", str(out)]
    )
    assert refused.exit_code == 2
    assert not out.exists()
    result = runner.invoke(
        app, ["--config", str(config), "export", "--format", "json",
              "--include-living", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    canonical = json.loads(out.read_text(encoding="utf-8"))
    assert canonical["format_version"] == 1
    assert len(canonical["tables"]["persons"]) == 2
    assert len(canonical["tables"]["claims"]) == 2


def test_export_rejects_bad_format(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    result = runner.invoke(
        app,
        ["--config", str(config), "export", "--format", "xml",
         "--out", str(isolated / "tree.xml")],
    )
    assert result.exit_code == 2
    assert "Unknown format" in result.output


def test_status_with_tree(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    result = runner.invoke(app, ["--config", str(config), "status"])
    assert result.exit_code == 0, result.output
    assert "Persons: 2" in result.output
    assert "Claims: 2" in result.output
    assert "Sync: in_sync" in result.output


def test_status_json_with_tree(isolated: Path) -> None:
    config = _write_config(isolated)
    _seed_tree(isolated / "data")
    result = runner.invoke(app, ["--config", str(config), "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["tree_seeded"] is True
    assert payload["tree_stats"]["persons"] == 2
    assert payload["tree_stats"]["claims"] == 2
    assert payload["sync_status"] == "in_sync"
