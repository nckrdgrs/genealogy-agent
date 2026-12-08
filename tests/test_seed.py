"""Seed tests (GEN-020): seed.json, interactive prompt, run 0."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree.seed import SeedFile, seed_from_data
from genealogy_agent.tree.store import TreeStore

runner = CliRunner()

SEED_JSON = {
    "root_key": "root",
    "persons": [
        {
            "key": "root", "given_names": "Ada", "surname": "Hawthorne",
            "sex": "F", "birth_date": "1912", "birth_place": "Millbrook",
            "father_key": "father", "mother_key": "mother",
        },
        {
            "key": "father", "given_names": "Samuel", "surname": "Hawthorne",
            "sex": "M", "birth_date": "1880",
            "father_key": "grandfather", "mother_key": "grandmother",
        },
        {
            "key": "mother", "given_names": "Martha", "surname": "Hawthorne",
            "sex": "F", "birth_date": "1884",
        },
        {
            "key": "grandfather", "given_names": "Thomas",
            "surname": "Hawthorne", "sex": "M", "birth_date": "1842",
        },
        {
            "key": "grandmother", "given_names": "Abigail",
            "surname": "Hawthorne", "sex": "F", "birth_date": "1846",
        },
    ],
}


def test_seed_from_data(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = seed_from_data(store, SeedFile.model_validate(SEED_JSON))
    assert result.run_id == "seed-0"
    assert result.persons_created == 5
    # Two families: root's parents, and father's parents.
    assert result.families_created == 2
    assert result.claims_created > 0
    root = store.get_person(result.root_person_id)
    assert root is not None and root.given_names == "Ada"
    # Seed facts are approved, owner-stated (confidence 100), cited.
    # (The preferred selector promotes the winning claim per group to
    # "preferred" — that is still an approved fact, not a proposal.)
    claims = store.list_claims()
    assert all(c.status in ("approved", "preferred") for c in claims)
    assert all(c.confidence == 100 for c in claims)
    sources = store.list_sources()
    assert len(sources) == 1
    assert sources[0].title == "User-supplied facts"
    assert sources[0].type == "user-supplied"
    assert all(store.list_citations(claim_id=c.id) for c in claims)
    # Logged as run 0.
    runs = store.list_runs()
    assert len(runs) == 1 and runs[0].run_id == "seed-0"
    # Root's parents are linked as a family; so are the grandparents.
    families = store.list_families()
    assert len(families) == 2
    father = next(p for p in store.list_persons() if p.given_names == "Samuel")
    root_families = store.list_person_families(result.root_person_id)
    assert len(root_families) == 1
    assert root_families[0].role == "child"
    father_families = store.list_person_families(father.id)
    assert any(m.role == "spouse" for m in father_families)
    assert any(m.role == "child" for m in father_families)


def test_seed_never_invents_facts(tmp_path: Path) -> None:
    """Only stated facts exist: no birth claim for a dateless person."""
    store = TreeStore(tmp_path / "data")
    seed = SeedFile.model_validate(
        {
            "root_key": "root",
            "persons": [
                {"key": "root", "given_names": "Ada", "surname": "Hawthorne"},
            ],
        }
    )
    seed_from_data(store, seed)
    claims = store.list_claims()
    # Only the name claim: no birth/death invented from blanks.
    assert [c.claim_type for c in claims] == ["name"]


def test_seed_refuses_non_empty_tree(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    seed_from_data(store, SeedFile.model_validate(SEED_JSON))
    with pytest.raises(ValueError, match="already has persons"):
        seed_from_data(store, SeedFile.model_validate(SEED_JSON))


def test_seed_validation_errors(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    with pytest.raises(ValueError, match="unparseable date"):
        SeedFile.model_validate(
            {
                "root_key": "root",
                "persons": [
                    {
                        "key": "root", "given_names": "Ada",
                        "surname": "Hawthorne", "birth_date": "not a date",
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="unknown key"):
        seed_from_data(
            store,
            SeedFile.model_validate(
                {
                    "root_key": "root",
                    "persons": [
                        {
                            "key": "root", "given_names": "Ada",
                            "surname": "Hawthorne", "father_key": "ghost",
                        }
                    ],
                }
            ),
        )
    with pytest.raises(ValueError, match="not in persons"):
        seed_from_data(
            store,
            SeedFile.model_validate(
                {
                    "root_key": "nobody",
                    "persons": [
                        {"key": "root", "given_names": "Ada", "surname": "Hawthorne"}
                    ],
                }
            ),
        )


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


def test_cli_seed_from_file(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(SEED_JSON), encoding="utf-8")
    result = runner.invoke(
        app, ["--config", str(config), "seed", "--file", str(seed_path)]
    )
    assert result.exit_code == 0, result.output
    assert "Seeded 5 persons" in result.output
    assert "Root person id:" in result.output
    store = TreeStore(tmp_path / "data", auto_sync=False)
    assert store.stats()["persons"] == 5


def test_cli_seed_needs_exactly_one_source(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    assert runner.invoke(app, ["--config", str(config), "seed"]).exit_code == 2
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(SEED_JSON), encoding="utf-8")
    assert (
        runner.invoke(
            app,
            ["--config", str(config), "seed", "--interactive",
             "--file", str(seed_path)],
        ).exit_code
        == 2
    )


def test_cli_seed_interactive(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    # Root: Ada Hawthorne, F, b. 1912 Millbrook; no parents known.
    user_input = "Ada\nHawthorne\nF\n1912\nMillbrook\n\n\nn\nn\n"
    result = runner.invoke(
        app, ["--config", str(config), "seed", "--interactive"],
        input=user_input,
    )
    assert result.exit_code == 0, result.output
    assert "Seeded 1 persons" in result.output
    store = TreeStore(tmp_path / "data", auto_sync=False)
    persons = store.list_persons()
    assert len(persons) == 1
    assert persons[0].given_names == "Ada"
    birth = store.list_claims(claim_type="birth")[0]
    assert birth.date_raw == "1912"
    assert birth.status in ("approved", "preferred")
