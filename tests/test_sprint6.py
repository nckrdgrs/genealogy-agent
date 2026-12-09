"""Sprint 6: shared runner, daemon, reports, backup, CLI (GEN-100-104/120-122)."""

from __future__ import annotations

import json
import multiprocessing
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.config import AppConfig, ConfigError, load_config
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.research.cache import RateLimiter
from genealogy_agent.runner import (
    DaemonAlreadyRunning,
    DaemonLoop,
    SharedRunner,
    daemon_status,
    family_report_markdown,
    start_daemon,
    stop_daemon,
)
from genealogy_agent.runner.daemon import is_quiet_hours, seconds_until_quiet_end
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import create_app

cli = CliRunner()


def _tree(store: TreeStore) -> tuple[Any, Any]:
    root = store.create_person(PersonCreate(
        given_names="Elias", surname="Hawthorne", sex="M", status="deceased"))
    samuel = store.create_person(PersonCreate(
        given_names="Samuel", surname="Hawthorne", sex="M", status="deceased"))
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(PersonFamilyCreate(
        person_id=root.id, family_id=family.id, role="child"))
    store.add_person_to_family(PersonFamilyCreate(
        person_id=samuel.id, family_id=family.id, role="spouse"))
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    for claim_type, date_raw in (("birth", "1850"), ("death", "1920")):
        claim = store.add_claim(ClaimCreate(
            subject_id=root.id, claim_type=claim_type, date_raw=date_raw,
            place_raw="Millbrook", status="approved", confidence=90))
        store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    return root, samuel


def _config(root_id: str = "") -> AppConfig:
    config = AppConfig()
    # Sprint 8: shipped default is hybrid; these runner tests use
    # a JSON-only fake, so pin the legacy worker they were built on.
    config.llm.architecture = "test"
    config.tree.root_person_id = root_id
    config.research.rate_limit_seconds = 0.0
    return config


def _runner(store: TreeStore, config: AppConfig, logs: Path) -> SharedRunner:
    result = SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        claim=ClaimCandidate(claim_type="birth", date_raw="1880",
                             place_raw="Millbrook"))
    return SharedRunner(
        store, config, logs,
        adapters=[MockAdapter({"samuel hawthorne": [result]})],
        llm_client=FakeLLMClient(json_response={
            "supports": True, "contradicts": False, "reason": "matches"}),
        sleep=lambda s: None,
    )


# --- config (GEN-100/101) -------------------------------------------------

def test_execution_defaults_and_legacy_research_fallback(tmp_path: Path) -> None:
    config = AppConfig()
    assert config.execution.effective_interval_hours == 6.0
    assert config.execution.effective_max_tasks_per_sprint == 10
    assert config.execution.effective_max_sprint_minutes == 60
    assert config.execution.effective_quiet_hours == "22:00-06:00"
    legacy = tmp_path / "config.yaml"
    legacy.write_text(
        "research:\n  max_tasks_per_sprint: 3\n  sprint_minutes: 15\n"
        "  sprint_interval_hours: 2\n  quiet_hours: '23:00-05:00'\n")
    loaded, _ = load_config(legacy)
    assert loaded.execution.effective_max_tasks_per_sprint == 3
    assert loaded.execution.effective_interval_hours == 2.0
    assert loaded.execution.effective_quiet_hours == "23:00-05:00"
    # execution.* wins over legacy keys.
    both = tmp_path / "both.yaml"
    both.write_text(
        "research:\n  max_tasks_per_sprint: 3\n"
        "execution:\n  max_tasks_per_sprint: 7\n  quiet_hours: 'off'\n")
    loaded, _ = load_config(both)
    assert loaded.execution.effective_max_tasks_per_sprint == 7
    assert loaded.execution.effective_quiet_hours == ""


def test_execution_invalid_values_fail_fast(tmp_path: Path) -> None:
    for text in ("execution:\n  interval_hours: 0\n",
                 "execution:\n  max_tasks_per_sprint: 0\n",
                 "execution:\n  quiet_hours: 'night'\n"):
        path = tmp_path / "config.yaml"
        path.write_text(text)
        with pytest.raises(ConfigError):
            load_config(path)


# --- shared runner + report (GEN-100/104) ---------------------------------

def test_shared_runner_sprint_report_and_idempotency(
    tree_store: TreeStore, tmp_path: Path
) -> None:
    root, _samuel = _tree(tree_store)
    runner = _runner(tree_store, _config(root.id), tmp_path / "logs")
    first = runner.run_sprint(mode="manual", max_tasks=1)
    assert first.summary["tasks_attempted"] == 1
    assert first.summary["proposals"] == 1
    assert first.report_path.is_file()
    report = first.report_path.read_text(encoding="utf-8")
    for needle in ("# Run report", "Mode: manual", "Tasks attempted: 1",
                   "Proposals opened: 1", "Auto-adds: 0", "## Next tasks"):
        assert needle in report
    runs = tree_store.list_runs()
    assert runs[-1].run_id == first.run_id
    assert runs[-1].report_path == str(first.report_path)
    # Same sprint again: no duplicate proposals (idempotency, all modes).
    second = runner.run_sprint(mode="cron", max_tasks=1)
    assert second.report_path.is_file()
    assert len(tree_store.list_proposals(status="pending")) == 1


def test_runner_task_id_and_sprint_cap(
    tree_store: TreeStore, tmp_path: Path
) -> None:
    root, samuel = _tree(tree_store)
    from genealogy_agent.research import queue as queue_module
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id,
        due_note="missing birth")
    config = _config(root.id)
    config.execution.max_tasks_per_sprint = 1
    runner = _runner(tree_store, config, tmp_path / "logs")
    result = runner.run_sprint(mode="cron", task_id=task.id, max_tasks=50)
    assert result.summary["tasks_attempted"] == 1
    missing = runner.run_sprint(mode="cron", task_id="nope")
    assert missing.summary["errors"] == 1
    assert "no such research task" in missing.report_path.read_text()


# --- coalescing + crash reconciliation ------------------------------------

def test_canonical_write_coalescing(tree_store: TreeStore, monkeypatch) -> None:
    from genealogy_agent.tree import sync as sync_module
    writes: list[int] = []
    original = sync_module.write_canonical_files

    def counting(*args: Any, **kwargs: Any) -> Any:
        writes.append(1)
        return original(*args, **kwargs)

    _tree(tree_store)
    monkeypatch.setattr(sync_module, "write_canonical_files", counting)
    with tree_store.coalesce_canonical_writes():
        for i in range(5):
            tree_store.create_person(PersonCreate(
                given_names=f"P{i}", surname="Batch", status="deceased"))
        assert tree_store.canonical_dirty
        assert writes == []
    assert len(writes) == 1
    assert not tree_store.canonical_dirty
    canonical = json.loads(
        (tree_store.data_dir / "tree.json").read_text(encoding="utf-8"))
    names = {p["given_names"] for p in canonical["tables"]["persons"]}
    assert {"P0", "P4"} <= names


def test_coalesced_crash_reconciles_db_newer(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    _tree(store)
    # Simulate a crash mid-coalesce: mutations committed to SQLite,
    # canonical files never flushed (dirty flag lost with process).
    store._coalesce_depth = 1
    person = store.create_person(PersonCreate(
        given_names="Crash", surname="Survivor", status="deceased"))
    store._coalesce_depth = 0
    canonical = json.loads(
        (store.data_dir / "tree.json").read_text(encoding="utf-8"))
    assert person.id not in {
        p["id"] for p in canonical["tables"]["persons"]}
    # Next process/write: divergence resolves DB-newer, files catch up.
    fresh = TreeStore(tmp_path / "data")
    assert fresh.sync_status().status == "db_newer"
    fresh.create_person(PersonCreate(
        given_names="Next", surname="Write", status="deceased"))
    canonical = json.loads(
        (store.data_dir / "tree.json").read_text(encoding="utf-8"))
    assert person.id in {p["id"] for p in canonical["tables"]["persons"]}


# --- concurrency + shared rate limiter -------------------------------------

def _concurrent_writer(data_dir: str, prefix: str, count: int) -> None:
    store = TreeStore(data_dir)
    for i in range(count):
        store.create_person(PersonCreate(
            given_names=f"{prefix}{i}", surname="Concurrent",
            status="deceased"))


def test_concurrent_processes_write_safely(tmp_path: Path) -> None:
    data = tmp_path / "data"
    TreeStore(data)  # schema + canonical bootstrap
    ctx = multiprocessing.get_context("fork")
    procs = [
        ctx.Process(target=_concurrent_writer,
                    args=(str(data), prefix, 8))
        for prefix in ("Alpha", "Beta")
    ]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(timeout=60)
        assert proc.exitcode == 0
    store = TreeStore(data)
    names = {p.given_names for p in store.list_persons()}
    assert {f"Alpha{i}" for i in range(8)} <= names
    assert {f"Beta{i}" for i in range(8)} <= names
    store.write_files()
    canonical = json.loads((data / "tree.json").read_text(encoding="utf-8"))
    assert len(canonical["tables"]["persons"]) == 16


def test_concurrent_threads_one_store(tree_store: TreeStore) -> None:
    errors: list[BaseException] = []

    def write(prefix: str) -> None:
        try:
            for i in range(6):
                tree_store.create_person(PersonCreate(
                    given_names=f"{prefix}{i}", surname="Threads",
                    status="deceased"))
        except BaseException as exc:  # noqa: BLE001 - collected for assert
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(p,))
               for p in ("One", "Two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert errors == []
    assert len(tree_store.list_persons()) == 12


def test_shared_rate_limiter_across_stores(tmp_path: Path) -> None:
    data = tmp_path / "data"
    store_a, store_b = TreeStore(data), TreeStore(data)
    slept_a: list[float] = []
    slept_b: list[float] = []
    limiter_a = RateLimiter(2.0, sleep=slept_a.append, store=store_a,
                            wall_clock=lambda: 1000.0)
    limiter_b = RateLimiter(2.0, sleep=slept_b.append, store=store_b,
                            wall_clock=lambda: 1000.0)
    assert limiter_a.acquire("wikitree") == 0.0
    # Second process/runner at the same instant waits a full interval.
    assert limiter_b.acquire("wikitree") == 2.0
    assert slept_b == [2.0]
    # A different provider is unaffected.
    assert limiter_b.acquire("public_archives") == 0.0


# --- daemon (GEN-101) -------------------------------------------------------

def test_quiet_hours_math() -> None:
    assert is_quiet_hours(datetime(2026, 1, 1, 23, 30), "22:00-06:00")
    assert is_quiet_hours(datetime(2026, 1, 1, 5, 59), "22:00-06:00")
    assert not is_quiet_hours(datetime(2026, 1, 1, 12, 0), "22:00-06:00")
    assert not is_quiet_hours(datetime(2026, 1, 1, 23, 30), "off")
    wait = seconds_until_quiet_end(
        datetime(2026, 1, 1, 23, 0), "22:00-06:00")
    assert wait == 7 * 3600


def test_daemon_loop_sprints_then_stops(
    tree_store: TreeStore, tmp_path: Path
) -> None:
    root, _ = _tree(tree_store)
    config = _config(root.id)
    config.execution.interval_hours = 0.001
    config.execution.quiet_hours = "off"
    config.execution.daemon_poll_seconds = 0.05
    logs = tmp_path / "logs"
    loop = DaemonLoop(
        runner=_runner(tree_store, config, logs), config=config,
        logs_dir=logs, sleep=lambda s: None)
    results = loop.run(max_cycles=2)
    assert len(results) == 2
    assert all(r.report_path.is_file() for r in results)
    assert not daemon_status(logs).running
    assert not (logs / "daemon.pid").exists()


def test_daemon_loop_respects_quiet_hours(
    tree_store: TreeStore, tmp_path: Path
) -> None:
    root, _ = _tree(tree_store)
    config = _config(root.id)
    config.execution.quiet_hours = "22:00-06:00"
    logs = tmp_path / "logs"
    slept: list[float] = []
    loop = DaemonLoop(
        runner=_runner(tree_store, config, logs), config=config,
        logs_dir=logs,
        now=lambda: datetime(2026, 1, 1, 23, 0).astimezone(),
        sleep=slept.append)
    results = loop.run(max_cycles=1)
    assert results == []  # no sprint inside quiet hours
    assert sum(slept) == pytest.approx(7 * 3600)


def test_daemon_single_instance_lock(
    tree_store: TreeStore, tmp_path: Path
) -> None:
    root, _ = _tree(tree_store)
    config = _config(root.id)
    config.execution.quiet_hours = "off"
    logs = tmp_path / "logs"
    loop = DaemonLoop(
        runner=_runner(tree_store, config, logs), config=config,
        logs_dir=logs, sleep=lambda s: None)
    # Hold the lock as a first daemon would, then a second refuses.
    from genealogy_agent.runner.daemon import _DaemonLock
    logs.mkdir(parents=True, exist_ok=True)
    held = _DaemonLock(logs)
    held.acquire()
    try:
        with pytest.raises(DaemonAlreadyRunning):
            loop.run(max_cycles=1)
    finally:
        held.release()


def test_daemon_start_stop_status_with_fake_process(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(parents=True)
    state = {"alive": True}

    class FakeProcess:
        pid = 424242
        returncode = None

        def poll(self) -> None:
            # Child publishes its pidfile like the real daemon.
            (logs / "daemon.pid").write_text(json.dumps(
                {"pid": self.pid, "started_at": "2026-01-01T00:00:00+00:00"}))
            return None

    status = start_daemon(
        logs_dir=logs, config_path=None,
        popen=lambda *a, **k: FakeProcess(),
        alive=lambda pid: state["alive"], sleep=lambda s: None)
    assert status.running and status.pid == 424242
    with pytest.raises(DaemonAlreadyRunning):
        start_daemon(logs_dir=logs, config_path=None,
                     popen=lambda *a, **k: FakeProcess(),
                     alive=lambda pid: True, sleep=lambda s: None)

    def fake_kill(pid: int, sig: int) -> None:
        state["alive"] = False

    # Stop-file is ignored by the fake, so stop escalates to kill.
    stopped = stop_daemon(
        logs, alive=lambda pid: state["alive"],
        timeout_seconds=0.01, sleep=lambda s: None, kill=fake_kill)
    assert not stopped.running
    assert not (logs / "daemon.pid").exists()


def test_daemon_status_stale_pidfile(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(parents=True)
    (logs / "daemon.pid").write_text(json.dumps({"pid": 999999}))
    status = daemon_status(logs, alive=lambda pid: False)
    assert not status.running and status.stale


# --- family report (GEN-120) ------------------------------------------------

def test_family_report_privacy(tree_store: TreeStore) -> None:
    _tree(tree_store)
    living = tree_store.create_person(PersonCreate(
        given_names="Living", surname="Person", status="living"))
    report = family_report_markdown(tree_store)
    assert "Elias Hawthorne" in report
    assert "Parish register" in report  # source list
    assert "## Research log" in report
    assert "Living Person" not in report
    included = family_report_markdown(tree_store, include_living=True)
    assert "Living Person" in included
    assert living.id in included


# --- CLI (GEN-102/103/120/121/122) -------------------------------------------

def _cli_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "sources:\n"
        "  local_files: {enabled: false}\n"
        "  wikitree: {enabled: false}\n"
        "  public_archives: {enabled: false}\n"
        "  mock: {enabled: true}\n"
        "research:\n  rate_limit_seconds: 0.0\n"
        "execution:\n  quiet_hours: 'off'\n"
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  evidence_dir: {tmp_path / 'data' / 'evidence'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8")
    return config


@pytest.fixture()
def cli_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    config = _cli_config(tmp_path)
    store = TreeStore(tmp_path / "data", auto_sync=False)
    root, samuel = _tree(store)
    store.write_files()
    return config, store, root, samuel


def test_cli_run_once_manual_and_report(cli_tree, tmp_path: Path) -> None:
    config, _store, _root, _samuel = cli_tree
    result = cli.invoke(app, ["--config", str(config), "run-once",
                              "--max-tasks", "1", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["mode"] == "cron"
    assert Path(payload["report_path"]).is_file()
    manual = cli.invoke(app, ["--config", str(config), "manual",
                              "--max-tasks", "1"])
    assert manual.exit_code == 0, manual.output
    assert "manual" in manual.output and "Report:" in manual.output
    report = cli.invoke(app, ["--config", str(config), "report",
                              "--out", str(tmp_path / "family.md")])
    assert report.exit_code == 0, report.output
    assert "Elias Hawthorne" in (tmp_path / "family.md").read_text()


def test_cli_queue_person_search_json(cli_tree) -> None:
    config, _store, root, _samuel = cli_tree
    cli.invoke(app, ["--config", str(config), "scan-gaps"])
    queue = cli.invoke(app, ["--config", str(config), "queue", "--json"])
    assert queue.exit_code == 0, queue.output
    rows = json.loads(queue.stdout)
    assert rows and {"id", "type", "status", "priority"} <= set(rows[0])
    person = cli.invoke(app, ["--config", str(config), "person",
                              root.id, "--json"])
    payload = json.loads(person.stdout)
    assert payload["name"] == "Elias Hawthorne"
    assert any(c["claim_type"] == "birth" for c in payload["claims"])
    found = cli.invoke(app, ["--config", str(config), "search",
                             "Elias Hawthorne", "--born", "1850",
                             "--place", "Millbrook", "--json"])
    assert [r["id"] for r in json.loads(found.stdout)] == [root.id]
    missed = cli.invoke(app, ["--config", str(config), "search",
                              "Elias Hawthorne", "--born", "1900", "--json"])
    assert json.loads(missed.stdout) == []


def test_cli_backup_manifest_and_restore_hint(cli_tree, tmp_path: Path) -> None:
    config, _store, _root, _samuel = cli_tree
    result = cli.invoke(app, ["--config", str(config), "backup"])
    assert result.exit_code == 0, result.output
    assert "hashes verified" in result.output
    backups = list((tmp_path / "data" / "backups").iterdir())
    assert len(backups) == 1
    manifest = json.loads((backups[0] / "manifest.json").read_text())
    assert "tree.db" in manifest["files"]
    assert "tree.json" in manifest["files"]
    restored = TreeStore(backups[0], auto_sync=False)
    assert len(restored.list_persons()) == 2


def test_cli_daemon_status(cli_tree) -> None:
    config, _store, _root, _samuel = cli_tree
    result = cli.invoke(app, ["--config", str(config), "daemon",
                              "status", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["running"] is False
    status = cli.invoke(app, ["--config", str(config), "status"])
    assert "Daemon: not running" in status.output


# --- web UI runs (GEN-103/104) ------------------------------------------------

def test_webui_runs_manual_trigger_and_report(
    tmp_path: Path, tree_store: TreeStore
) -> None:
    root, _ = _tree(tree_store)
    config = _config(root.id)
    logs = tmp_path / "logs"
    client = TestClient(create_app(
        tree_store.data_dir, app_config=config, logs_dir=logs,
        runner_factory=lambda store: _runner(store, config, logs)))
    page = client.get("/runs")
    assert page.status_code == 200
    assert "Run research sprint now" in page.text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert token is not None
    # Tokenless POST is refused (CSRF, GEN-158).
    refused = client.post("/runs/manual", data={"max_tasks": "1"},
                          follow_redirects=False)
    assert refused.status_code == 403
    response = client.post(
        "/runs/manual",
        data={"max_tasks": "1", "csrf_token": token.group(1)},
        follow_redirects=False)
    assert response.status_code == 303
    report_page = client.get(response.headers["location"])
    assert report_page.status_code == 200
    assert "Run report" in report_page.text
    assert "Mode: manual" in report_page.text
    assert client.get("/runs/nope").status_code == 404
