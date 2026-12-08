"""Research log per person / per fact (GEN-031, FR-R5)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree import research_log as research_log_module
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    PersonCreate,
    SourceCreate,
)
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


def _seed(tree_store: TreeStore) -> tuple[str, str]:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=85,
        )
    )
    source = tree_store.add_source(
        SourceCreate(title="Parish register", type="register")
    )
    tree_store.add_citation(
        CitationCreate(claim_id=claim.id, source_id=source.id, page="3")
    )
    return person.id, claim.id


def test_negative_search_logged_with_exact_query_and_range(tree_store) -> None:
    person_id, _ = _seed(tree_store)
    finding = research_log_module.log_search(
        tree_store,
        person_id=person_id,
        query="John Smith",
        date_range="1840-1850",
        adapter="public_archives",
        outcome="no_result",
        summary="no matching record found",
    )
    assert finding.outcome == "no_result"
    assert "John Smith" in finding.summary
    assert "1840-1850" in finding.summary
    entries = research_log_module.person_log(tree_store, person_id)
    texts = [e.text for e in entries]
    assert any("John Smith" in t and "1840-1850" in t for t in texts)
    assert any(e.kind == "hypothesis" for e in entries)
    assert any(e.kind == "finding" for e in entries)


def test_log_search_rejects_unknown_outcome(tree_store) -> None:
    person_id, _ = _seed(tree_store)
    with pytest.raises(ValueError, match="unknown finding outcome"):
        research_log_module.log_search(
            tree_store,
            person_id=person_id,
            query="John Smith",
            date_range="1840-1850",
            adapter="public_archives",
            outcome="maybe",
            summary="?",
        )


def test_person_log_includes_claim_audit(tree_store) -> None:
    person_id, claim_id = _seed(tree_store)
    tree_store.approve_claim(claim_id)  # already approved; writes audit rows
    entries = research_log_module.person_log(tree_store, person_id)
    assert any(e.kind == "audit" for e in entries)
    assert not any(e.kind == "task" for e in entries)  # no tasks yet


def test_fact_log_shows_citations_and_audit(tree_store) -> None:
    _, claim_id = _seed(tree_store)
    entries = research_log_module.fact_log(tree_store, claim_id)
    assert entries[0].kind == "finding"  # the claim itself, first
    assert any(e.kind == "citation" for e in entries)
    assert any("Parish register" in e.text for e in entries)
    assert any(e.kind == "audit" for e in entries)


def test_export_log_markdown_person_and_fact(tree_store) -> None:
    person_id, claim_id = _seed(tree_store)
    research_log_module.log_search(
        tree_store,
        person_id=person_id,
        query="John Smith",
        date_range="1840-1850",
        adapter="public_archives",
        outcome="no_result",
        summary="nothing found",
    )
    md = research_log_module.export_log_markdown(tree_store, person_id=person_id)
    assert md.startswith("# Research log — John Smith")
    assert "no_result" in md
    assert "1840-1850" in md
    md_fact = research_log_module.export_log_markdown(tree_store, claim_id=claim_id)
    assert md_fact.startswith("# Research log — claim birth")
    assert "Parish register" in md_fact
    with pytest.raises(ValueError, match="exactly one"):
        research_log_module.export_log_markdown(tree_store)
    with pytest.raises(ValueError, match="no such person"):
        research_log_module.export_log_markdown(tree_store, person_id="nope")


def test_cli_log_prints_and_exports_markdown(isolated: Path) -> None:
    config = _write_config(isolated)
    person_id, _ = _seed(TreeStore(isolated / "data"))
    result = runner.invoke(
        app, ["--config", str(config), "log", "--person", person_id]
    )
    assert result.exit_code == 0, result.output
    assert "Research log" in result.output
    out = isolated / "log.md"
    result = runner.invoke(
        app,
        ["--config", str(config), "log", "--person", person_id, "--out", str(out)],
    )
    assert result.exit_code == 0, result.output
    assert out.read_text(encoding="utf-8").startswith("# Research log — John Smith")
    result = runner.invoke(app, ["--config", str(config), "log"])
    assert result.exit_code == 2  # exactly one of --person / --claim
