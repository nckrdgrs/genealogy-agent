"""Sprint 10: terminal narration everywhere (GEN-172) and the
parked/blocked task view with recorded reasons (GEN-173).

Narration goes to stderr via logging.console_level / -v / -q;
stdout stays clean for --json. No live network or model.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.config import AppConfig
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.planner import plan_tasks
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    HypothesisCreate,
    PersonCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui.app import create_app

runner = CliRunner()


def _write_config(tmp_path: Path, console_level: str = "INFO") -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "sources:\n"
        "  local_files: {enabled: false}\n"
        "  wikitree: {enabled: false}\n"
        "  public_archives: {enabled: false}\n"
        "  mock: {enabled: true}\n"
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n"
        "logging:\n"
        f"  console_level: {console_level}\n",
        encoding="utf-8",
    )
    return config


@pytest.fixture()
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """One deceased person with no birth claim (a gap), plus config."""
    monkeypatch.chdir(tmp_path)
    config = _write_config(tmp_path)
    store = TreeStore(tmp_path / "data", auto_sync=False)
    person = store.create_person(
        PersonCreate(
            given_names="Ada", surname="Hawthorne",
            sex="F", status="deceased",
        )
    )
    death = store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="death",
            date_raw="1901", place_raw="Millbrook",
            status="approved", confidence=90,
        )
    )
    # Cited approved claim = approved evidence (distance 0), so
    # Ada's missing-birth task plans instead of parking.
    source = store.add_source(SourceCreate(title="Millbrook register"))
    store.add_citation(
        CitationCreate(claim_id=death.id, source_id=source.id)
    )
    return tmp_path, config, store, person


def _invoke(config: Path, *args: str):
    return runner.invoke(app, ["--config", str(config), *args])


# -- GEN-172 narration levels -----------------------------------------------


def test_scan_gaps_narrates_at_info(tree) -> None:
    _tmp, config, _store, _person = tree
    result = _invoke(config, "scan-gaps")
    assert result.exit_code == 0, result.output
    # Narration on stderr, result line on stdout.
    assert "scan-gaps: starting gap scan" in result.stderr
    assert "examining 1 person(s)" in result.stderr
    assert "gaps by type" in result.stderr
    assert "missing_event" in result.stderr
    assert "scan-gaps: done" in result.stderr
    assert "tasks created" in result.stdout
    assert "scan-gaps:" not in result.stdout
    # Per-person detail is DEBUG-only.
    assert "examining person" not in result.stderr


def test_scan_gaps_debug_per_person(tree) -> None:
    _tmp, config, _store, person = tree
    result = runner.invoke(
        app, ["--config", str(config), "-v", "scan-gaps"]
    )
    assert result.exit_code == 0, result.output
    assert "DEBUG" in result.stderr
    assert f"examining person {person.id}" in result.stderr
    assert "gap missing_event" in result.stderr


def test_scan_gaps_quiet_suppresses_info(tree) -> None:
    _tmp, config, _store, _person = tree
    result = runner.invoke(
        app, ["--config", str(config), "-q", "scan-gaps"]
    )
    assert result.exit_code == 0, result.output
    assert "scan-gaps:" not in result.stderr
    # Final result line still on stdout.
    assert "tasks created" in result.stdout


def test_console_level_warning_in_config(tree) -> None:
    tmp_path, _config, _store, _person = tree
    config = _write_config(tmp_path, console_level="WARNING")
    result = _invoke(config, "scan-gaps")
    assert result.exit_code == 0, result.output
    assert "scan-gaps:" not in result.stderr


def test_queue_json_stdout_pure_with_narration(tree) -> None:
    _tmp, config, _store, _person = tree
    _invoke(config, "scan-gaps")
    result = _invoke(config, "queue", "--json")
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)  # pure JSON
    assert rows and rows[0]["type"] == "missing_event"
    assert "queue: listing" in result.stderr
    assert "queue:" not in result.stdout


def test_representative_commands_narrate(tree) -> None:
    tmp_path, config, _store, person = tree
    _invoke(config, "scan-gaps")
    cases = [
        (("plan",), "plan:"),
        (("duplicates",), "duplicates:"),
        (("person", person.id), "person:"),
        (("search", "Ada"), "search:"),
        (("claims",), "claims:"),
        (("unsourced",), "unsourced:"),
        (("conflicts",), "conflicts:"),
        (("review",), "review:"),
        (("status",), "status: reading"),
        (("export", "--out", str(tmp_path / "out.ged")), "export:"),
        (("report", "--out", str(tmp_path / "r.md")), "report:"),
        (("backup",), "backup:"),
        (("daemon", "status"), "daemon:"),
        (("queue", "--parked"), "queue:"),
    ]
    for args, marker in cases:
        result = _invoke(config, *args)
        assert result.exit_code == 0, (args, result.output)
        assert marker in result.stderr, (args, result.stderr)
        assert marker not in result.stdout, (args, result.stdout)


def test_run_once_narrates_sprint(tree) -> None:
    tmp_path, config, _store, person = tree
    # Root the tree at Ada so her gap task plans in range.
    config.write_text(
        config.read_text(encoding="utf-8")
        + f"tree:\n  root_person_id: {person.id}\n",
        encoding="utf-8",
    )
    result = _invoke(config, "run-once", "--max-tasks", "1", "--json")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["tasks_attempted"] == 1
    assert "sprint starting" in result.stderr
    assert "scan-gaps:" in result.stderr
    assert "sprint: working task" in result.stderr
    assert "sprint done" in result.stderr


# -- GEN-173 parked/blocked view --------------------------------------------


def _park_and_block(store: TreeStore, person_id: str):
    parked = queue_module.create_task(
        store, "missing_event", person_id=person_id,
        due_note="missing birth",
    )
    store.add_hypothesis(
        HypothesisCreate(
            task_id=parked.id,
            statement="Ada Hawthorne was born in Millbrook",
        )
    )
    retry = datetime.now(UTC) + timedelta(days=30)
    store.set_task_status(
        parked.id, "parked", reason="search bound reached (5)",
        next_retry_at=retry,
    )
    store.update_research_task(parked.id, attempts=2)
    blocked = queue_module.create_task(
        store, "unsourced_fact", person_id=person_id,
        due_note="unsourced death claim",
    )
    queue_module.set_task_status(
        store, blocked.id, "blocked",
        reason="possibly living; include_living is false",
    )
    return parked, blocked, retry


def test_reason_recorded_and_cleared(tree) -> None:
    _tmp, _config, store, person = tree
    parked, blocked, retry = _park_and_block(store, person.id)
    fresh = store.get_research_task(parked.id)
    assert fresh is not None
    assert fresh.status_reason == "search bound reached (5)"
    assert fresh.status_since is not None
    assert fresh.next_retry_at is not None
    assert fresh.next_retry_at.date() == retry.date()
    fresh_blocked = store.get_research_task(blocked.id)
    assert fresh_blocked is not None
    assert "include_living" in fresh_blocked.status_reason
    # Re-opening clears the recorded reason.
    store.set_task_status(parked.id, "open")
    reopened = store.get_research_task(parked.id)
    assert reopened is not None
    assert reopened.status_reason == ""
    assert reopened.status_since is None
    assert reopened.next_retry_at is None


def test_queue_parked_blocked_views(tree) -> None:
    _tmp, config, store, person = tree
    parked, blocked, _retry = _park_and_block(store, person.id)

    result = _invoke(config, "queue", "--parked")
    assert result.exit_code == 0, result.output
    assert parked.id in result.stdout
    assert "search bound reached (5)" in result.stdout
    assert "Ada Hawthorne" in result.stdout
    assert "attempts: 2" in result.stdout
    assert "next retry:" in result.stdout
    assert "born in Millbrook" in result.stdout  # hypothesis
    assert blocked.id not in result.stdout

    result = _invoke(config, "queue", "--blocked")
    assert blocked.id in result.stdout
    assert "include_living is false" in result.stdout
    assert parked.id not in result.stdout

    # --status parked shows the same detail; both flags list both.
    result = _invoke(config, "queue", "--status", "parked")
    assert "search bound reached (5)" in result.stdout
    result = _invoke(config, "queue", "--parked", "--blocked")
    assert parked.id in result.stdout and blocked.id in result.stdout


def test_queue_parked_json(tree) -> None:
    _tmp, config, store, person = tree
    parked, _blocked, retry = _park_and_block(store, person.id)
    result = _invoke(config, "queue", "--parked", "--json")
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == parked.id
    assert row["status"] == "parked"
    assert row["reason"] == "search bound reached (5)"
    assert row["since"]
    assert row["attempts"] == 2
    assert row["next_retry_at"].startswith(retry.date().isoformat())
    assert "born in Millbrook" in row["hypothesis"]
    assert "queue:" in result.stderr  # narration kept off stdout


def test_legacy_due_note_reason_fallback(tree) -> None:
    """Rows parked before migration 007: reason parsed from note."""
    _tmp, config, store, person = tree
    task = queue_module.create_task(
        store, "missing_event", person_id=person.id,
        due_note="missing birth [parked: distance 9 > limit 3]",
    )
    store.set_task_status(task.id, "parked")  # no reason recorded
    result = _invoke(config, "queue", "--parked")
    assert "distance 9 > limit 3" in result.stdout


def test_status_counts_parked_blocked(tree) -> None:
    _tmp, config, store, person = tree
    _park_and_block(store, person.id)
    result = _invoke(config, "status", "--json")
    payload = json.loads(result.stdout)
    assert payload["parked_tasks"] == 1
    assert payload["blocked_tasks"] == 1
    assert payload["tree_stats"]["parked_tasks"] == 1
    human = _invoke(config, "status")
    assert "Parked tasks: 1" in human.stdout
    assert "Blocked tasks: 1" in human.stdout


def test_planner_records_park_reason(tree) -> None:
    _tmp, _config, store, person = tree
    task = queue_module.create_task(
        store, "missing_event", person_id=person.id,
        due_note="missing birth",
    )
    # No approved evidence reachable from Ada? Her death claim is
    # approved, so force parking via a zero distance limit config
    # is not enough (distance 0). Use a second, unconnected person.
    stranger = store.create_person(
        PersonCreate(given_names="No", surname="Evidence", status="deceased")
    )
    far = queue_module.create_task(
        store, "missing_event", person_id=stranger.id,
        due_note="missing birth",
    )
    plan_tasks(store, [task, far], AppConfig())
    fresh = store.get_research_task(far.id)
    assert fresh is not None
    assert fresh.status == "parked"
    assert "no approved evidence" in fresh.status_reason
    assert fresh.status_since is not None


def test_webui_queue_shows_parked_blocked(tree) -> None:
    tmp_path, _config, store, person = tree
    _park_and_block(store, person.id)
    client = TestClient(create_app(tmp_path / "data"))
    page = client.get("/queue")
    assert page.status_code == 200
    assert "Parked / blocked research tasks" in page.text
    assert "search bound reached (5)" in page.text
    assert "include_living is false" in page.text


def test_migration_007_on_old_db(tmp_path: Path) -> None:
    """An old DB without the new columns gains them additively."""
    import sqlite3

    data = tmp_path / "data"
    store = TreeStore(data, auto_sync=False)
    person = store.create_person(
        PersonCreate(given_names="Old", surname="Db", status="deceased")
    )
    task = queue_module.create_task(
        store, "missing_event", person_id=person.id, due_note="missing birth"
    )
    # Simulate a pre-007 database.
    db = data / "tree.db"
    conn = sqlite3.connect(db)
    for column in ("status_reason", "status_since", "next_retry_at"):
        conn.execute(
            f"ALTER TABLE research_tasks DROP COLUMN {column}"
        )
    conn.execute("DELETE FROM schema_migrations WHERE id = '007'")
    conn.commit()
    conn.close()
    reopened = TreeStore(data, auto_sync=False)
    fresh = reopened.get_research_task(task.id)
    assert fresh is not None
    assert fresh.status_reason == ""
    reopened.set_task_status(task.id, "parked", reason="bound reached")
    again = reopened.get_research_task(task.id)
    assert again is not None and again.status_reason == "bound reached"
