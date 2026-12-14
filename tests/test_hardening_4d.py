"""Sprint 4d halftime hardening (GEN-153–162).

One test group per story: LLM-boundary privacy, typed adapter
interface, duplicate-task tuning, SQLite pragmas/indexes, old-DB
migration, web UI CSRF, config honesty, versioned worker judge.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.config import AppConfig, ConfigError, load_config, load_dotenv
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import duplicates as dup
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    AdapterError,
    ClaimCandidate,
    MockAdapter,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.cache import result_from_dict
from genealogy_agent.research.planner import plan_tasks
from genealogy_agent.research.scoring import derive_factors
from genealogy_agent.research.worker import (
    WORKER_JUDGE_PROMPT_VERSION,
    Worker,
)
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.migrations import applied_migrations
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FamilyCreate,
    HypothesisCreate,
    PersonCreate,
    PersonFamilyCreate,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import create_app

runner = CliRunner()
REPO = Path(__file__).resolve().parent.parent


def _person(store, given, surname="Smith", *, status="deceased", birth=None):
    person = store.create_person(
        PersonCreate(given_names=given, surname=surname, sex="M", status=status)
    )
    if birth:
        store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="birth", date_raw=birth,
                place_raw="Millbrook", status="approved", confidence=90,
            )
        )
    return person


def _family(store, members):
    family = store.create_family(FamilyCreate(type="married"))
    for person, role in members:
        store.add_person_to_family(
            PersonFamilyCreate(
                person_id=person.id, family_id=family.id, role=role
            )
        )
    return family


# --------------------------------------------------------------- GEN-153

def test_duplicate_judge_refuses_possibly_living_side(tree_store) -> None:
    young_a = _person(tree_store, "John", status="unknown", birth="2020")
    young_b = _person(tree_store, "John", status="unknown", birth="2021")
    pair = dup.score_pair(tree_store, young_a.id, young_b.id)
    fake = FakeLLMClient(
        json_response={"verdict": "same", "justification": "same"}
    )
    judged = dup.judge_pair(tree_store, pair, fake)
    assert fake.calls == []  # no LLM call was made
    assert judged.judge_refused is True
    assert judged.llm_verdict is None
    assert judged.score == pair.score  # fuzzy score stands
    assert "possibly living" in judged.llm_justification
    assert judged.prompt_version is None and judged.model == ""


def test_duplicate_judge_refuses_living_relative(tree_store) -> None:
    john_a = _person(tree_store, "John", birth="1842")
    john_b = _person(tree_store, "John", birth="1843")
    living_child = _person(
        tree_store, "Baby", status="unknown", birth="2020"
    )
    _family(tree_store, [(john_a, "spouse"), (living_child, "child")])
    pair = dup.score_pair(tree_store, john_a.id, john_b.id)
    fake = FakeLLMClient(
        json_response={"verdict": "same", "justification": "same"}
    )
    judged = dup.judge_pair(tree_store, pair, fake)
    assert fake.calls == []
    assert judged.judge_refused is True
    assert "relative" in judged.llm_justification


def test_detect_duplicates_judge_path_is_guarded(tree_store) -> None:
    """The CLI --judge path goes through detect_duplicates (GEN-153)."""
    _person(tree_store, "John", status="unknown", birth="2020")
    _person(tree_store, "John", status="unknown", birth="2020")
    fake = FakeLLMClient(
        json_response={"verdict": "same", "justification": "same"}
    )
    config = AppConfig()
    config.privacy.include_living = False  # Sprint 9 guardrail mode
    config.duplicates.method = "both"
    config.duplicates.review_threshold = 0
    pairs = dup.detect_duplicates(tree_store, config, llm_client=fake)
    assert fake.calls == []
    assert pairs and all(p.judge_refused for p in pairs)


def test_worker_judge_refuses_hypothesis_naming_living_relative(
    tree_store,
) -> None:
    samuel = _person(tree_store, "Samuel", surname="Hawthorne")
    wife = _person(
        tree_store, "Living", surname="Wife", status="unknown", birth="2020"
    )
    _family(tree_store, [(samuel, "spouse"), (wife, "spouse")])
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id,
        due_note="missing birth",
    )
    for i in range(3):  # fill the hypothesis cap with naming statements
        tree_store.add_hypothesis(
            HypothesisCreate(
                task_id=task.id,
                statement=(
                    f"Samuel Hawthorne, husband of Living Wife, "
                    f"was born in Millbrook ({i})."
                ),
            )
        )
    result = SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )
    adapter = MockAdapter({"samuel hawthorne": [result]})
    fake = FakeLLMClient(
        json_response={
            "supports": True, "contradicts": False, "reason": "matches"
        }
    )
    config = AppConfig()
    config.privacy.include_living = False  # Sprint 9 guardrail mode
    # Sprint 8: shipped default is hybrid; this test pins the
    # legacy worker judge specifically.
    config.llm.architecture = "test"
    config.tree.root_person_id = samuel.id
    config.research.rate_limit_seconds = 0
    worker = Worker(
        tree_store, config, adapters=[adapter], llm_client=fake,
        sleep=lambda s: None,
    )
    outcome = worker.run_task(task)
    assert fake.calls == []  # judge refused before any prompt was sent
    assert outcome["proposals"] == 0
    findings = [
        f
        for hyp in tree_store.list_hypotheses(task.id)
        for f in tree_store.list_findings(hyp.id)
    ]
    judged = [
        json.loads(f.score_breakdown_json)["judge"]
        for f in findings
        if "judge" in json.loads(f.score_breakdown_json)
    ]
    assert judged and all(j["refused"] for j in judged)
    # The adapter query never carried the living relative either.
    assert adapter.calls
    assert all(
        "Living Wife" not in call.relatives for call in adapter.calls
    )
    assert adapter.calls[0].event_type == "birth"


# --------------------------------------------------------------- GEN-154

def test_mock_adapter_fetch_and_rate_limit() -> None:
    result = SearchResult(
        title="Parish register", external_id="rec-1",
        snippet="John Smith baptised", source="Parish",
    )
    adapter = MockAdapter(
        {"smith": [result]}, min_interval_seconds=1.5
    )
    assert adapter.rate_limit_seconds() == 1.5
    evidence = adapter.fetch("rec-1")
    assert evidence.transcription == "John Smith baptised"
    assert evidence.source == "Parish"
    with pytest.raises(AdapterError):
        adapter.fetch("nope")


def test_typed_fields_win_over_keyword_sniffing() -> None:
    # Title/record type look authored + indirect; the adapter's
    # typed assessment says primary + direct, and typed wins.
    result = SearchResult(
        title="Smith family tree book",
        record_type="book",
        source_type="primary",
        direct=True,
        claim=ClaimCandidate(claim_type="birth", date_raw="1842"),
    )
    factors = derive_factors(result, person_name="John Smith")
    assert factors.source_type == "primary"
    assert factors.direct is True


def test_legacy_cache_row_still_reads() -> None:
    legacy = {
        "title": "Old result",
        "fields": {"claim_type": "birth", "date_raw": "1842"},
    }
    result = result_from_dict(legacy)
    assert result.claim is not None
    assert result.claim.claim_type == "birth"
    assert result.date == "1842"


def test_search_query_cache_key_identity() -> None:
    base = SearchQuery(names=("John Smith",), place="Millbrook")
    other_place = SearchQuery(names=("John Smith",), place="Cedar County")
    other_range = SearchQuery(
        names=("John Smith",), place="Millbrook", date_range="1840–1850"
    )
    assert base.cache_key_text() != other_place.cache_key_text()
    # Sprint 5a: real adapters narrow by date range (WikiTree
    # dateSpread, loc.gov start/end), so it IS cache identity now.
    assert base.cache_key_text() != other_range.cache_key_text()


# --------------------------------------------------------------- GEN-155

def test_missing_event_not_starved_by_duplicate_pairs(tree_store) -> None:
    built = build_golden_fixture(tree_store)
    config = AppConfig()
    config.tree.root_person_id = built.root_person_id
    scanned = queue_module.scan_gaps(tree_store, config=config)
    assert scanned["duplicates_created"] == 21
    missing = queue_module.create_task(
        tree_store, "missing_event", person_id=built.root_person_id,
        due_note="missing birth",
    )
    tasks = tree_store.list_research_tasks(status="open")
    plan = plan_tasks(tree_store, tasks, config)
    ordered_types = [item.task.type for item in plan.ordered]
    assert ordered_types.count("duplicate_review") == 21
    # The missing-event task plans first — not behind all 21
    # sibling/spouse duplicate pairs (the halftime starvation).
    assert plan.ordered[0].task.id == missing.id
    duplicate_priorities = [
        item.decayed_priority
        for item in plan.ordered
        if item.task.type == "duplicate_review"
    ]
    assert plan.ordered[0].decayed_priority > max(duplicate_priorities)


def test_duplicate_task_priority_formula() -> None:
    config = AppConfig()
    assert queue_module.duplicate_task_priority(60, config) == 46.0
    assert queue_module.duplicate_task_priority(85, config) == 61.0
    config.duplicates.task_priority_base = 0.0
    config.duplicates.task_priority_per_point = 1.0
    assert queue_module.duplicate_task_priority(67, config) == 67.0


# --------------------------------------------------------------- GEN-156

def test_sqlite_pragmas_and_indexes(tree_store) -> None:
    assert tree_store.pragma("foreign_keys") == "1"
    assert tree_store.pragma("journal_mode") == "wal"
    assert tree_store.pragma("busy_timeout") == "5000"
    assert "005" in applied_migrations(tree_store._engine)
    connection = sqlite3.connect(tree_store.db_path)
    try:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
    finally:
        connection.close()
    for expected in (
        "ix_claims_subject", "ix_citations_claim", "ix_hypotheses_task",
        "ix_findings_hypothesis", "ix_audit_log_entity",
        "ix_research_tasks_person", "ix_person_family_family",
    ):
        assert expected in indexes


def test_foreign_keys_enforced(tree_store) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with tree_store._engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO citations "
                    "(id, claim_id, source_id, page, quote, created_at) "
                    "VALUES ('x', 'no-claim', 'no-source', '', '', "
                    "'2026-12-08 00:00:00')"
                )
            )


# --------------------------------------------------------------- GEN-157

def test_old_database_migrates_with_data_intact(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = TreeStore(data_dir)
    john = _person(store, "John", birth="1842")
    task = queue_module.create_task(
        store, "missing_event", person_id=john.id, due_note="missing death"
    )
    store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="John died in Millbrook.")
    )
    store._engine.dispose()

    # Roll the schema back to Sprint 1 era (pre-002..006).
    connection = sqlite3.connect(data_dir / "tree.db")
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        for table in ("transcriptions", "search_cache",
                      "duplicate_decisions", "provider_rate_limits"):
            connection.execute(f"DROP TABLE IF EXISTS {table}")
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='index' AND name LIKE 'ix_%'"
        ).fetchall():
            connection.execute(f"DROP INDEX {name}")
        connection.execute("ALTER TABLE hypotheses DROP COLUMN attempts")
        connection.execute(
            "DELETE FROM schema_migrations WHERE id != '001'"
        )
        connection.commit()
    finally:
        connection.close()

    upgraded = TreeStore(data_dir)  # migrations 002–007 run on open
    assert applied_migrations(upgraded._engine) == {
        "001", "002", "003", "004", "005", "006", "007"
    }
    person = upgraded.get_person(john.id)
    assert person is not None and person.given_names == "John"
    claims = upgraded.list_claims(subject_id=john.id)
    assert len(claims) == 1 and claims[0].date_raw == "1842"
    hypotheses = upgraded.list_hypotheses(task.id)
    assert len(hypotheses) == 1 and hypotheses[0].attempts == 0
    # Current code works on the upgraded DB.
    jane = _person(upgraded, "Jane", birth="1845")
    assert upgraded.get_person(jane.id) is not None
    connection = sqlite3.connect(data_dir / "tree.db")
    try:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
    finally:
        connection.close()
    assert "ix_claims_subject" in indexes


# --------------------------------------------------------------- GEN-158

def _csrf_token(client: TestClient, page: str) -> str:
    match = re.search(
        r'name="csrf_token" value="([^"]+)"', client.get(page).text
    )
    assert match is not None
    return match.group(1)


def test_webui_csrf_rejects_tokenless_and_cross_site(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    built = build_golden_fixture(store)
    proposal = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": built.root_person_id,
                "subject_kind": "person",
                "claim_type": "residence",
                "value_raw": "Ohio",
                "confidence": 70,
            },
        },
    )
    client = TestClient(create_app(tmp_path / "data"))
    url = f"/proposals/{proposal.id}/review"
    data = {"action": "approve", "reason": "cross-site attempt"}
    # Tokenless (the cross-site form POST shape): rejected, no change.
    assert client.post(url, data=data, follow_redirects=False).status_code == 403
    # Wrong token: rejected.
    assert client.post(
        url, data={**data, "csrf_token": "wrong"}, follow_redirects=False
    ).status_code == 403
    token = _csrf_token(client, "/queue")
    # Cross-site Origin even with a token: rejected.
    assert client.post(
        url,
        data={**data, "csrf_token": token},
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    ).status_code == 403
    assert store.get_proposal(proposal.id).status == "pending"
    # Normal UI flow: correct token succeeds.
    response = client.post(
        url,
        data={**data, "reason": "looks right", "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert store.get_proposal(proposal.id).status == "approved"
    # Audit undo is protected the same way.
    entry = store.list_audit(limit=1)[0]
    assert client.post(
        f"/audit/{entry.id}/undo", follow_redirects=False
    ).status_code == 403


# --------------------------------------------------------------- GEN-159

def test_status_distinguishes_configured_from_implemented(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        f"paths:\n  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        app, ["--config", str(config), "status", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["sources"]["local_files"] == {
        "configured": True, "implemented": True,
    }
    assert payload["sources"]["wikitree"]["implemented"] is True
    assert payload["sources"]["familysearch"]["implemented"] is False


def test_data_dir_resolves_relative_to_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    config = project / "config.yaml"
    config.write_text(
        "paths:\n  data_dir: data\n  logs_dir: logs\n", encoding="utf-8"
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = runner.invoke(
        app, ["--config", str(config), "status", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["data_dir"] == str(project / "data")


def test_private_by_default_key_is_gone(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "privacy:\n  private_by_default: false\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        load_config(config)
    assert not hasattr(AppConfig().privacy, "private_by_default")


def test_load_dotenv_uses_python_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        'export GEN4D_TEST_A="quoted value"\nGEN4D_TEST_B=plain\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("GEN4D_TEST_A", raising=False)
    monkeypatch.setenv("GEN4D_TEST_B", "already set")
    loaded = load_dotenv(env_file)
    assert loaded == {"GEN4D_TEST_A": "quoted value"}
    import os

    assert os.environ["GEN4D_TEST_B"] == "already set"


def test_gitignore_and_readme_hygiene() -> None:
    gitignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    for line in ("config.yaml", "*.zip", ".validator-work/"):
        assert line in gitignore.splitlines()
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "mypy --strict genealogy_agent" in readme
    assert "audit.jsonl" not in readme


# --------------------------------------------------------------- GEN-160

def _worker_setup(tree_store, llm):
    samuel = _person(tree_store, "Samuel", surname="Hawthorne")
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id,
        due_note="missing birth",
    )
    result = SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        snippet="son of Elias Hawthorne",
        date="1880",
        record_type="register",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )
    adapter = MockAdapter({"samuel hawthorne": [result]})
    config = AppConfig()
    config.llm.architecture = "test"  # legacy judge (Sprint 8 default: hybrid)
    config.tree.root_person_id = samuel.id
    config.research.rate_limit_seconds = 0
    worker = Worker(
        tree_store, config, adapters=[adapter], llm_client=llm,
        sleep=lambda s: None,
    )
    return samuel, task, worker


def _judge_breakdowns(store, task_id):
    out = []
    for hyp in store.list_hypotheses(task_id):
        for finding in store.list_findings(hyp.id):
            breakdown = json.loads(finding.score_breakdown_json)
            if "judge" in breakdown:
                out.append((finding, breakdown["judge"]))
    return out


def test_worker_judge_records_prompt_version_and_model(tree_store) -> None:
    fake = FakeLLMClient(
        json_response={
            "supports": True, "contradicts": False,
            "confidence": 99, "reason": "matches",
        },
        model="fake-model-1",
    )
    _, task, worker = _worker_setup(tree_store, fake)
    worker.run_task(task)
    judged = _judge_breakdowns(tree_store, task.id)
    assert judged
    for _, judge in judged:
        assert judge["prompt_version"] == WORKER_JUDGE_PROMPT_VERSION == "v1"
        assert judge["model"] == "fake-model-1"
        assert judge["refused"] is False


def test_worker_judge_invalid_response_is_a_lead(tree_store) -> None:
    fake = FakeLLMClient(
        json_response={"supports": "yes", "contradicts": False}
    )
    _, task, worker = _worker_setup(tree_store, fake)
    outcome = worker.run_task(task)
    assert outcome["proposals"] == 0
    judged = _judge_breakdowns(tree_store, task.id)
    assert judged
    assert all(j["verdict"] == "neither" for _, j in judged)
    assert all(f.outcome == "lead" for f, _ in judged)


def test_duplicate_judge_records_model(tree_store) -> None:
    john_a = _person(tree_store, "John", birth="1842")
    john_b = _person(tree_store, "John", birth="1842")
    pair = dup.score_pair(tree_store, john_a.id, john_b.id)
    fake = FakeLLMClient(
        json_response={"verdict": "same", "justification": "same record"},
        model="fake-model-2",
    )
    judged = dup.judge_pair(tree_store, pair, fake)
    assert judged.llm_verdict == "same"
    assert judged.model == "fake-model-2"
    assert judged.to_dict()["model"] == "fake-model-2"
