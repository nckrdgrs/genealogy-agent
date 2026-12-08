"""Citation workflow (GEN-030): ≥1 citation per fact, unsourced list."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree import citations as citations_module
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


def _seed(tree_store: TreeStore) -> tuple[str, str, str]:
    """One person, one cited claim, one uncited claim, one source."""
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    cited = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=85,
        )
    )
    uncited = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="residence", value_raw="Ohio",
            date_raw="1870", status="approved", confidence=60,
        )
    )
    source = tree_store.add_source(
        SourceCreate(title="1850 US Census, Ohio", type="census")
    )
    tree_store.add_citation(
        CitationCreate(
            claim_id=cited.id, source_id=source.id,
            page="12", quote="John Smith, age 8",
        )
    )
    return person.id, cited.id, uncited.id


def test_claim_with_citations_has_source_page_quote(tree_store) -> None:
    _, cited_id, _ = _seed(tree_store)
    details = citations_module.claim_citation_detail(tree_store, cited_id)
    assert len(details) == 1
    assert details[0].source.title == "1850 US Census, Ohio"
    assert details[0].citation.page == "12"
    assert details[0].citation.quote == "John Smith, age 8"
    assert details[0].evidence is None  # no evidence file attached
    assert citations_module.claim_citation_count(tree_store, cited_id) == 1


def test_claim_can_have_many_citations(tree_store) -> None:
    _, cited_id, _ = _seed(tree_store)
    second = tree_store.add_source(
        SourceCreate(title="Parish register", type="register")
    )
    tree_store.add_citation(
        CitationCreate(claim_id=cited_id, source_id=second.id, page="3")
    )
    assert citations_module.claim_citation_count(tree_store, cited_id) == 2


def test_unsourced_claims_listed(tree_store) -> None:
    _, _, uncited_id = _seed(tree_store)
    unsourced = citations_module.list_unsourced_claims(tree_store)
    assert [c.id for c in unsourced] == [uncited_id]


def test_rejected_claim_is_not_an_unsourced_gap(tree_store) -> None:
    _, _, uncited_id = _seed(tree_store)
    tree_store.reject_claim(uncited_id)
    assert citations_module.list_unsourced_claims(tree_store) == []


def test_cli_citations_and_unsourced(isolated: Path) -> None:
    config = _write_config(isolated)
    _, cited_id, uncited_id = _seed(TreeStore(isolated / "data"))
    result = runner.invoke(
        app, ["--config", str(config), "citations", "--claim", cited_id]
    )
    assert result.exit_code == 0, result.output
    assert "1850 US Census, Ohio" in result.output
    assert "John Smith, age 8" in result.output
    result = runner.invoke(app, ["--config", str(config), "unsourced"])
    assert result.exit_code == 0, result.output
    assert uncited_id in result.output
    assert cited_id not in result.output
