"""Sprint 8: hybrid default, GEN-131 privacy audit, GEDCOM warnings."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from genealogy_agent.architectures import TaskBudget, load_skill
from genealogy_agent.config import AppConfig, ConfigError, load_config
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import MockAdapter, SearchResult
from genealogy_agent.research.cache import SearchCacheStore
from genealogy_agent.research.worker import Worker
from genealogy_agent.runner.reports import family_report_markdown
from genealogy_agent.tools import (
    SearchSourceInput,
    ToolContext,
    ToolPrivacyError,
    ToolRegistry,
)
from genealogy_agent.tree.gedcom_import import import_gedcom
from genealogy_agent.tree.privacy import (
    is_possibly_living,
    living_names_in_text,
    redact_living_names,
)
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    HypothesisCreate,
    NameVariantCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.webui import create_app


def _canary(store):  # type: ignore[no-untyped-def]
    dead = store.create_person(PersonCreate(
        given_names="Samuel", surname="Hawthorne", status="deceased"))
    living = store.create_person(PersonCreate(
        given_names="Living", surname="Relative",
        birth_surname="Maidenname", status="living"))
    family = store.create_family(FamilyCreate(type="married"))
    for pid in (dead.id, living.id):
        store.add_person_to_family(PersonFamilyCreate(
            person_id=pid, family_id=family.id, role="spouse"))
    source = store.add_source(SourceCreate(
        title="Interview with Living Maidenname", type="interview"))
    claim = store.add_claim(ClaimCreate(
        subject_id=dead.id, claim_type="residence",
        value_raw="home of Living Relative", date_raw="1900",
        status="approved", confidence=90))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    marriage = store.add_claim(ClaimCreate(
        subject_id=family.id, subject_kind="family", claim_type="marriage",
        date_raw="1999", status="preferred", confidence=90))
    store.add_citation(CitationCreate(claim_id=marriage.id, source_id=source.id))
    return dead, living


def test_default_architecture_hybrid_and_cutoff_floor(tmp_path: Path) -> None:
    assert AppConfig().llm.architecture == "hybrid"
    bad = tmp_path / "config.yaml"
    bad.write_text("privacy:\n  living_cutoff_years: 0\n")
    with pytest.raises(ConfigError):
        load_config(bad)


def test_living_rule_deceased_status_does_not_override_recent_birth(
    tree_store,
) -> None:
    person = tree_store.create_person(PersonCreate(
        given_names="Recent", surname="Person", status="deceased"))
    claim = tree_store.add_claim(ClaimCreate(
        subject_id=person.id, claim_type="birth", date_raw="2020",
        status="approved", confidence=90))
    assert is_possibly_living(person, [claim])


def test_name_forms_maiden_reversed_variant(tree_store) -> None:
    _dead, living = _canary(tree_store)
    tree_store.add_name_variant(living.id, NameVariantCreate(
        variant_type="aka", value_raw="Livvy Maidenname"))
    persons = tree_store.list_persons()
    claims = {p.id: tree_store.list_claims(subject_id=p.id) for p in persons}
    variants = {living.id: ["Livvy Maidenname"]}
    for text in ("ask Living Maidenname", "Relative, Living said",
                 "Livvy Maidenname called", "living relative"):
        assert living_names_in_text(
            text, persons, claims, variants_by_person=variants), text
        assert "Maidenname" not in redact_living_names(
            text, persons, claims, variants_by_person=variants)
    # Bare surname alone does not block.
    assert not living_names_in_text("the Relative family", persons, claims)


def test_gedcom_and_family_report_canary_absent(tree_store) -> None:
    _canary(tree_store)
    for text in (tree_store.export_gedcom_text(),
                 family_report_markdown(tree_store)):
        for form in ("Living Relative", "Living Maidenname", "1999"):
            assert form not in text


def test_search_guard_split_fields_and_place(tree_store) -> None:
    dead, _living = _canary(tree_store)
    config = AppConfig()
    config.privacy.include_living = False  # Sprint 9 guardrail mode
    config.tree.root_person_id = dead.id
    adapter = MockAdapter({})
    tools = ToolRegistry(ToolContext(
        store=tree_store, config=config, adapters=[adapter],
        llm_client=None,
        budget=TaskBudget(max_searches=5, max_llm_calls=10,
                          deadline=1e18, clock=lambda: 0.0),
        skill=load_skill(), actor="test",
        clock=lambda: 0.0, sleep=lambda s: None,
    ))
    for payload in (
        SearchSourceInput(names=["Living"], keywords=["Relative"]),
        SearchSourceInput(names=["Relative, Living"]),
        SearchSourceInput(names=["Samuel Hawthorne"],
                          place="Living Maidenname"),
    ):
        with pytest.raises(ToolPrivacyError):
            tools.search_source(payload)
    assert adapter.calls == []


def test_hybrid_planner_prompt_redacts_living_relative(tree_store) -> None:
    dead, _living = _canary(tree_store)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=dead.id,
        due_note="missing birth; ask Living Maidenname")
    tree_store.add_hypothesis(HypothesisCreate(
        task_id=task.id,
        statement="Samuel Hawthorne, husband of Living Relative, b. 1880"))
    config = AppConfig()  # hybrid default
    config.privacy.include_living = False  # Sprint 9 guardrail mode
    config.tree.root_person_id = dead.id
    config.research.rate_limit_seconds = 0
    fake = FakeLLMClient(json_response={
        "supports": True, "contradicts": False, "reason": "x"})
    worker = Worker(
        tree_store, config,
        adapters=[MockAdapter({"samuel hawthorne": [SearchResult(
            title="Birth register — Samuel Hawthorne, 1880")]})],
        llm_client=fake, sleep=lambda s: None,
    )
    worker.run_task(task)
    blob = str(fake.calls)
    assert "Living Relative" not in blob
    assert "Living Maidenname" not in blob


def test_web_log_gate_and_person_title(tree_store, tmp_path: Path) -> None:
    dead, living = _canary(tree_store)
    client = TestClient(create_app(tree_store.data_dir))
    assert client.get(f"/log?person={living.id}").status_code == 403
    assert client.get(
        f"/log?person={living.id}&format=md").status_code == 403
    page = client.get(f"/person/{living.id}")
    assert "Living Relative" not in page.text
    assert client.get(f"/log?person={dead.id}").status_code == 200


def test_cache_purge_and_resn_import(tree_store, tmp_path: Path) -> None:
    cache = SearchCacheStore(tree_store)
    cache.record("old query", "mock", [], on_date="2020-01-01")
    cache.record("new query", "mock", [], on_date="2026-12-08")
    assert cache.lookup("old query", "mock", on_date="2020-01-01") is None
    ged = tmp_path / "resn.ged"
    ged.write_text(
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
        "0 @I1@ INDI\n1 NAME Private /Person/\n1 RESN privacy\n0 TRLR\n")
    import_gedcom(tree_store, ged)
    person = next(p for p in tree_store.list_persons()
                  if p.surname == "Person")
    assert person.privacy_flag


def test_privacy_audit_script_passes() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/privacy_audit.py"],
        capture_output=True, text=True, timeout=120,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASSED" in result.stdout
