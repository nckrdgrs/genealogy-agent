"""Duplicate detection / entity resolution (GEN-070–073, D5).

Fuzzy blocking + scoring, the LLM judge, the config switch, and
the merge / keep-separate workflow — including the planted
distractor: the second Thomas Hawthorne (b. 1845, Cedar County)
must never be merged with the real Thomas (b. 1842, Millbrook).
Tests use FakeLLMClient only — no real network calls.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from genealogy_agent.cli import app as cli_app
from genealogy_agent.config import AppConfig, default_config
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import duplicates as dup
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
)
from genealogy_agent.tree.store import TreeStore

runner = CliRunner()


def _person(
    store,
    given: str,
    surname: str,
    *,
    birth: str = "",
    birth_place: str = "",
    death: str = "",
    death_place: str = "",
    status: str = "deceased",
):
    person = store.create_person(
        PersonCreate(
            given_names=given, surname=surname, sex="M", status=status  # type: ignore[arg-type]
        )
    )
    if birth:
        store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="birth", date_raw=birth,
                place_raw=birth_place, status="approved", confidence=90,
            )
        )
    if death:
        store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="death", date_raw=death,
                place_raw=death_place, status="approved", confidence=90,
            )
        )
    return person


def _marry(store, first_id: str, second_id: str) -> str:
    family = store.create_family(FamilyCreate(type="married"))
    for person_id in (first_id, second_id):
        store.add_person_to_family(
            PersonFamilyCreate(
                person_id=person_id, family_id=family.id, role="spouse"  # type: ignore[arg-type]
            )
        )
    return family.id


def _fixture(tree_store):
    return build_golden_fixture(tree_store)


def _thomas_task(store, real_thomas_id: str, distractor_id: str):
    """The duplicate_review task for the Thomas pair, either order."""
    queue_module.scan_gaps(store)
    wanted = {real_thomas_id, distractor_id}
    tasks = [
        t for t in store.list_research_tasks(status="open")
        if t.type == "duplicate_review"
        and {t.person_id, dup.parse_duplicate_note(t.due_note)} == wanted
    ]
    assert tasks, "expected a duplicate_review task for the Thomas pair"
    return tasks[0]


# -- GEN-070: similarity + blocking -------------------------------------------


def test_jaro_winkler_known_values() -> None:
    assert dup.jaro_winkler("thomas hawthorne", "thomas hawthorne") == 1.0
    assert dup.jaro_winkler("", "") == 1.0
    assert dup.jaro_winkler("elias", "") == 0.0
    # Classic Jaro-Winkler example: martha / marhta ≈ 0.961.
    assert dup.jaro_winkler("martha", "marhta") == pytest.approx(0.961, abs=0.001)
    assert dup.jaro_winkler("jon smith", "john smith") > 0.9
    assert dup.jaro_winkler("elias", "obadiah") < 0.5


def test_blocking_surname_and_soundex(tree_store) -> None:
    smith = _person(tree_store, "John", "Smith", birth="1850")
    smyth = _person(tree_store, "John", "Smyth", birth="1851")
    _person(tree_store, "John", "Jones", birth="1850")
    pairs = dup.find_candidate_pairs(tree_store)
    pair_sets = [{a, b} for a, b in pairs]
    assert {smith.id, smyth.id} in pair_sets  # same Soundex S530
    assert not any(
        tree_store.get_person(a).surname == "Jones"
        or tree_store.get_person(b).surname == "Jones"
        for a, b in pairs
    )


def test_blocking_birth_year_window(tree_store) -> None:
    near = _person(tree_store, "John", "Smith", birth="1850")
    middle = _person(tree_store, "John", "Smith", birth="1855")
    far = _person(tree_store, "John", "Smith", birth="1880")
    pairs = dup.find_candidate_pairs(tree_store)
    pair_sets = [{a, b} for a, b in pairs]
    assert {near.id, far.id} not in pair_sets
    assert pair_sets == [{near.id, middle.id}]  # only the in-window pair


def test_blocking_missing_birth_year_never_blocks(tree_store) -> None:
    first = _person(tree_store, "John", "Smith", birth="1850")
    second = _person(tree_store, "John", "Smith")
    pairs = dup.find_candidate_pairs(tree_store)
    assert {first.id, second.id} in [{a, b} for a, b in pairs]


def test_score_identical_records_is_high(tree_store) -> None:
    mary_a = _person(tree_store, "Mary", "Smith", birth="1852",
                     birth_place="Millbrook")
    john_a = _person(tree_store, "John", "Smith", birth="1850",
                     birth_place="Millbrook", death="1920",
                     death_place="Millbrook")
    _marry(tree_store, john_a.id, mary_a.id)
    mary_b = _person(tree_store, "Mary", "Smith", birth="1852",
                     birth_place="Millbrook")
    john_b = _person(tree_store, "John", "Smith", birth="1850",
                     birth_place="Millbrook", death="1920",
                     death_place="Millbrook")
    _marry(tree_store, john_b.id, mary_b.id)
    pair = dup.score_pair(tree_store, john_a.id, john_b.id)
    assert pair.score >= 85  # at/above the merge threshold
    assert pair.factors["name"] == 100
    assert pair.factors["dates"] == 100
    assert pair.factors["places"] == 100
    assert pair.factors["relatives"] == 100
    # The stored breakdown recomputes the score exactly.
    recomputed = round(
        sum(pair.factors[n] * dup.FACTOR_WEIGHTS[n] for n in pair.factors)
        / sum(dup.FACTOR_WEIGHTS.values())
    )
    assert recomputed == pair.score


def test_score_abt_dates_are_tolerant(tree_store) -> None:
    first = _person(tree_store, "John", "Smith", birth="abt 1842",
                    birth_place="Millbrook", death="1920")
    second = _person(tree_store, "John", "Smith", birth="1843",
                     birth_place="Millbrook", death="1920")
    pair = dup.score_pair(tree_store, first.id, second.id)
    # abt 1842 spans 1840–1844, so 1843 is inside the range: no gap.
    assert pair.factors["dates"] == 100


def test_distractor_pair_below_merge_above_review(tree_store) -> None:
    built = _fixture(tree_store)
    pair = dup.score_pair(
        tree_store, built.real_thomas_id, built.distractor_id
    )
    # Identical name, but 3 years apart, different counties, and no
    # shared relatives: a candidate for review, never an auto-merge.
    assert pair.factors["name"] == 100
    assert pair.factors["places"] == 25
    assert 60 <= pair.score < 85
    assert pair.score == 67


# -- GEN-071: LLM judge ---------------------------------------------------------


def test_judge_prompt_is_versioned_and_names_both_records(tree_store) -> None:
    built = _fixture(tree_store)
    record_a = dup.person_record(tree_store, built.real_thomas_id)
    record_b = dup.person_record(tree_store, built.distractor_id)
    assert record_a["birth"] == {"date": "1842", "place": "Millbrook, Alder County"}
    assert record_b["birth"] == {"date": "1845", "place": "Cedar County"}
    assert any(r["name"] == "Abigail Hawthorne" for r in record_a["relatives"])
    assert record_b["relatives"] == []
    prompt = dup.build_duplicate_judge_prompt(record_a, record_b, {"score": 67})
    assert "Thomas Hawthorne" in prompt
    assert "Cedar County" in prompt
    assert dup.DUPLICATE_JUDGE_PROMPT_VERSION == "v1"


def test_judge_verdict_is_pydantic_validated() -> None:
    verdict = dup.DuplicateVerdict.model_validate(
        {"verdict": "same", "justification": "same parents, same county"}
    )
    assert verdict.verdict == "same"
    with pytest.raises(ValidationError):
        dup.DuplicateVerdict.model_validate({"verdict": "maybe", "justification": "?"})
    with pytest.raises(ValidationError):
        dup.DuplicateVerdict.model_validate({"verdict": "same"})


def test_judge_failure_keeps_pair_on_fuzzy_score(tree_store) -> None:
    built = _fixture(tree_store)
    pair = dup.score_pair(
        tree_store, built.real_thomas_id, built.distractor_id
    )
    bad_judge = FakeLLMClient(
        json_response={"verdict": "maybe", "justification": "unsure"}
    )
    judged = dup.judge_pair(tree_store, pair, bad_judge)
    assert judged.llm_verdict is None
    assert judged.score == pair.score
    assert "judge failed" in judged.llm_justification
    assert judged.prompt_version == "v1"


# -- GEN-072: config switch + both-mode ------------------------------------------


def test_detect_fuzzy_mode_lists_distractor(tree_store) -> None:
    built = _fixture(tree_store)
    config = AppConfig()
    config.duplicates.method = "fuzzy"
    found = dup.detect_duplicates(tree_store, config)
    pair_sets = [{p.person_a_id, p.person_b_id} for p in found]
    assert {built.real_thomas_id, built.distractor_id} in pair_sets
    assert all(p.score >= 60 for p in found)
    assert all(p.method == "fuzzy" for p in found)


def test_detect_both_mode_judge_different_drops_pair(tree_store) -> None:
    built = _fixture(tree_store)
    config = default_config()  # method both
    judge = FakeLLMClient(
        json_response={
            "verdict": "different",
            "justification": "different birth years and counties",
        }
    )
    found = dup.detect_duplicates(tree_store, config, llm_client=judge)
    pair_sets = [{p.person_a_id, p.person_b_id} for p in found]
    assert {built.real_thomas_id, built.distractor_id} not in pair_sets
    assert judge.calls  # the judge actually ran


def test_detect_both_mode_judge_same_keeps_pair(tree_store) -> None:
    built = _fixture(tree_store)
    config = default_config()
    judge = FakeLLMClient(
        json_response={
            "verdict": "same",
            "justification": "same parents and county",
        }
    )
    found = dup.detect_duplicates(tree_store, config, llm_client=judge)
    pair = next(
        p for p in found
        if {p.person_a_id, p.person_b_id}
        == {built.real_thomas_id, built.distractor_id}
    )
    assert pair.llm_verdict == "same"
    assert pair.llm_justification == "same parents and county"
    assert pair.prompt_version == "v1"


def test_detect_llm_mode_judge_decides_below_threshold(tree_store) -> None:
    # Low fuzzy score (different given names, dates, places) but the
    # judge says same: in llm mode the judge is the decision-maker.
    first = _person(tree_store, "John", "Smith", birth="1850",
                    birth_place="Millbrook")
    second = _person(tree_store, "Zebedee", "Smith", birth="1855",
                     birth_place="Cedar County")
    config = AppConfig()
    config.duplicates.method = "llm"
    pair = dup.score_pair(tree_store, first.id, second.id)
    assert pair.score < 60
    judge = FakeLLMClient(
        json_response={"verdict": "same", "justification": "same man"}
    )
    found = dup.detect_duplicates(tree_store, config, llm_client=judge)
    assert [{p.person_a_id, p.person_b_id} for p in found] == [
        {first.id, second.id}
    ]


def test_detect_skips_keep_separate_pairs(tree_store) -> None:
    built = _fixture(tree_store)
    tree_store.record_duplicate_decision(
        built.real_thomas_id, built.distractor_id, "keep_separate",
        "different counties", decided_by="tester",
    )
    config = AppConfig()
    config.duplicates.method = "fuzzy"
    found = dup.detect_duplicates(tree_store, config)
    assert {built.real_thomas_id, built.distractor_id} not in [
        {p.person_a_id, p.person_b_id} for p in found
    ]


def test_duplicates_config_validation() -> None:
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"duplicates": {"method": "neural"}})
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"duplicates": {"birth_year_window": -1}})
    config = AppConfig.model_validate(
        {"duplicates": {"method": "llm", "birth_year_window": 5}}
    )
    assert config.duplicates.birth_year_window == 5


def test_choose_keep_remove_prefers_fuller_record(tree_store) -> None:
    fuller = _person(tree_store, "John", "Smith", birth="1850",
                     birth_place="Millbrook", death="1920")
    thinner = _person(tree_store, "John", "Smith", birth="1850",
                      birth_place="Millbrook")
    keep, remove = dup.choose_keep_remove(tree_store, thinner.id, fuller.id)
    assert keep == fuller.id and remove == thinner.id
    # Tie on claim count: the earlier-created person is kept.
    first = _person(tree_store, "John", "Smith", birth="1850")
    second = _person(tree_store, "John", "Smith", birth="1850")
    keep, remove = dup.choose_keep_remove(tree_store, second.id, first.id)
    assert keep == first.id and remove == second.id


# -- scan-gaps wiring (GEN-070/072) ----------------------------------------------


def test_scan_gaps_creates_duplicate_task(tree_store) -> None:
    built = _fixture(tree_store)
    result = queue_module.scan_gaps(tree_store)
    assert result["duplicates_created"] >= 1
    task = _thomas_task(tree_store, built.real_thomas_id, built.distractor_id)
    assert task.type == "duplicate_review"
    assert {task.person_id, dup.parse_duplicate_note(task.due_note)} == {
        built.real_thomas_id, built.distractor_id,
    }
    assert "(score 67)" in task.due_note


def test_scan_gaps_duplicate_tasks_are_idempotent(tree_store) -> None:
    _fixture(tree_store)
    queue_module.scan_gaps(tree_store)
    second = queue_module.scan_gaps(tree_store)
    assert second["duplicates_created"] == 0
    assert second["created"] == 0


def test_scan_gaps_skips_decided_pair(tree_store) -> None:
    built = _fixture(tree_store)
    tree_store.record_duplicate_decision(
        built.real_thomas_id, built.distractor_id, "keep_separate",
        "different counties",
    )
    queue_module.scan_gaps(tree_store)
    tasks = [
        t for t in tree_store.list_research_tasks(status="open")
        if t.type == "duplicate_review"
        and dup.parse_duplicate_note(t.due_note) == built.distractor_id
    ]
    assert tasks == []
    # No task names the decided pair at all.
    assert not any(
        dup.parse_duplicate_note(t.due_note) == built.distractor_id
        for t in tree_store.list_research_tasks(status=None)
        if t.type == "duplicate_review"
    )


# -- worker wiring (GEN-073) ------------------------------------------------------


def test_worker_duplicate_judge_different_no_proposal(tree_store) -> None:
    built = _fixture(tree_store)
    task = _thomas_task(tree_store, built.real_thomas_id, built.distractor_id)
    config = default_config()
    judge = FakeLLMClient(
        json_response={
            "verdict": "different",
            "justification": "different counties",
        }
    )
    worker = Worker(tree_store, config, llm_client=judge)
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 0
    assert result["auto_added"] == 0
    assert tree_store.stats()["persons"] == 30  # nobody merged
    assert tree_store.list_proposals() == []
    assert judge.calls


def test_worker_duplicate_proposes_below_merge_threshold(tree_store) -> None:
    built = _fixture(tree_store)
    task = _thomas_task(tree_store, built.real_thomas_id, built.distractor_id)
    worker = Worker(tree_store, default_config())  # no LLM client
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 1
    proposals = tree_store.list_proposals(status="pending")
    assert len(proposals) == 1
    change = proposals[0].change_json
    assert '"merge_persons"' in change
    assert built.distractor_id in change
    # A proposal is not a merge: both Thomases still exist.
    assert tree_store.get_person(built.distractor_id) is not None
    assert tree_store.get_person(built.real_thomas_id) is not None


def _high_score_pair(store):
    """Two John Smiths, same dates/places/spouse name: score >= 85."""
    mary_a = _person(store, "Mary", "Smith", birth="1852",
                     birth_place="Millbrook")
    john_a = _person(store, "John", "Smith", birth="1850",
                     birth_place="Millbrook", death="1920",
                     death_place="Millbrook")
    _marry(store, john_a.id, mary_a.id)
    mary_b = _person(store, "Mary", "Smith", birth="1852",
                     birth_place="Millbrook")
    john_b = _person(store, "John", "Smith", birth="1850",
                     birth_place="Millbrook", death="1920",
                     death_place="Millbrook")
    _marry(store, john_b.id, mary_b.id)
    assert dup.score_pair(store, john_a.id, john_b.id).score >= 85
    return john_a, john_b


def _john_task(store, john_a_id: str, john_b_id: str):
    queue_module.scan_gaps(store)
    wanted = {john_a_id, john_b_id}
    return next(
        t for t in store.list_research_tasks(status="open")
        if t.type == "duplicate_review"
        and {t.person_id, dup.parse_duplicate_note(t.due_note)} == wanted
    )


def test_worker_duplicate_proposes_when_auto_add_off(tree_store) -> None:
    john_a, john_b = _high_score_pair(tree_store)
    task = _john_task(tree_store, john_a.id, john_b.id)
    worker = Worker(tree_store, default_config())  # auto-add OFF
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    assert tree_store.get_person(john_b.id) is not None  # no merge


def test_worker_duplicate_auto_merges_when_enabled(tree_store) -> None:
    john_a, john_b = _high_score_pair(tree_store)
    task = _john_task(tree_store, john_a.id, john_b.id)
    config = default_config()
    config.research.auto_add_enabled = True
    # Auto-merge is legacy-worker behaviour; D7 architectures
    # are propose-only (Sprint 8 default is hybrid).
    config.llm.architecture = "test"
    worker = Worker(tree_store, config)
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["auto_added"] == 1
    assert result["proposals"] == 0
    assert tree_store.get_person(john_b.id) is None
    # Both claim sets survived on the kept person.
    births = [
        c for c in tree_store.list_claims(
            subject_id=john_a.id, subject_kind="person"
        )
        if c.claim_type == "birth"
    ]
    assert len(births) == 2


def test_worker_duplicate_task_already_resolved(tree_store) -> None:
    built = _fixture(tree_store)
    task = _thomas_task(tree_store, built.real_thomas_id, built.distractor_id)
    # Merge the pair first, by hand, keeping the person named in
    # the task note and removing the task's own person: the merge
    # re-points the task at the keeper, so both sides of the pair
    # now resolve to the same person. The worker must treat the
    # task as already resolved, not crash scoring a person
    # against themselves. (Orientation is forced here because
    # scan pair order follows random person ids; unforced, this
    # test was a coin flip.)
    note_id = dup.parse_duplicate_note(task.due_note)
    assert note_id is not None
    assert task.person_id is not None
    tree_store.merge_persons(note_id, task.person_id)
    worker = Worker(tree_store, default_config())
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 0


# -- merge / keep-separate / undo (GEN-073) ---------------------------------------


def _jon_john_pair(store):
    """Jon Smith (fewer claims) + John Smith (fuller record)."""
    john = _person(store, "John", "Smith", birth="1850",
                   birth_place="Millbrook", death="1920",
                   death_place="Millbrook")
    mary = _person(store, "Mary", "Smith", birth="1852",
                   birth_place="Millbrook")
    _marry(store, john.id, mary.id)
    jon = _person(store, "Jon", "Smith", birth="1850",
                  birth_place="Millbrook")
    mary2 = _person(store, "Mary", "Smith", birth="1852",
                    birth_place="Millbrook")
    _marry(store, jon.id, mary2.id)
    return john, jon


def test_merge_keeps_both_claim_sets_and_aka(tree_store) -> None:
    john, jon = _jon_john_pair(tree_store)
    result = tree_store.merge_persons(john.id, jon.id)
    assert result["keep_person_id"] == john.id
    assert tree_store.get_person(jon.id) is None
    claims = tree_store.list_claims(subject_id=john.id, subject_kind="person")
    assert len([c for c in claims if c.claim_type == "birth"]) == 2
    variants = [v.value_raw for v in tree_store.list_name_variants(john.id)]
    assert "Jon Smith" in variants  # removed name kept as aka
    # Jon's family membership moved: John is now in two families.
    assert len(tree_store.list_person_families(john.id)) == 2


def test_merge_undo_restores_pre_merge_state(tree_store) -> None:
    john, jon = _jon_john_pair(tree_store)
    before_persons = tree_store.stats()["persons"]
    before_claims = len(
        tree_store.list_claims(subject_id=jon.id, subject_kind="person")
    )
    tree_store.merge_persons(john.id, jon.id)
    assert tree_store.get_person(jon.id) is None
    entry = next(
        e for e in tree_store.list_audit(entity_id=john.id)
        if e.action == "merge_persons"
    )
    undone = tree_store.undo_merge(entry.id, actor="user")
    assert undone["result"] == "reverted"
    restored = tree_store.get_person(jon.id)
    assert restored is not None
    assert restored.given_names == "Jon"
    assert tree_store.stats()["persons"] == before_persons
    assert len(
        tree_store.list_claims(subject_id=jon.id, subject_kind="person")
    ) == before_claims
    # The aka variant the merge created is gone again.
    assert "Jon Smith" not in [
        v.value_raw for v in tree_store.list_name_variants(john.id)
    ]
    # Jon's family membership is back on Jon, not John.
    assert len(tree_store.list_person_families(jon.id)) == 1
    assert len(tree_store.list_person_families(john.id)) == 1


def test_merge_undo_via_revert_audit_entry(tree_store) -> None:
    john, jon = _jon_john_pair(tree_store)
    tree_store.merge_persons(john.id, jon.id)
    entry = next(
        e for e in tree_store.list_audit(entity_id=john.id)
        if e.action == "merge_persons"
    )
    result = tree_store.revert_audit_entry(entry.id, actor="user")
    assert result["result"] == "reverted"
    assert tree_store.get_person(jon.id) is not None
    # The revert itself is audit-logged, and cannot be reverted.
    revert_rows = [
        e for e in tree_store.list_audit()
        if e.action == "revert_audit_entry" and e.entity_id == entry.id
    ]
    assert len(revert_rows) == 1
    with pytest.raises(ValueError, match="cannot itself be reverted"):
        tree_store.revert_audit_entry(revert_rows[0].id, actor="user")


def test_undo_merge_rejects_non_merge_entry(tree_store) -> None:
    person = _person(tree_store, "John", "Smith", birth="1850")
    claim = tree_store.list_claims(
        subject_id=person.id, subject_kind="person"
    )[0]
    entry = next(
        e for e in tree_store.list_audit(entity_id=claim.id)
        if e.action == "add_claim"
    )
    with pytest.raises(ValueError, match="not a merge"):
        tree_store.undo_merge(entry.id, actor="user")


def test_keep_separate_records_decision_and_blocks_reproposal(tree_store) -> None:
    built = _fixture(tree_store)
    proposal = review_module.propose_change(
        tree_store,
        {
            "action": "merge_persons",
            "keep_person_id": built.real_thomas_id,
            "remove_person_id": built.distractor_id,
        },
    )
    result = review_module.review_action(
        tree_store, proposal.id, "keep_separate",
        reason="different counties", reviewed_by="tester",
    )
    assert result["status"] == "approved"
    decision = tree_store.get_duplicate_decision(
        built.distractor_id, built.real_thomas_id  # either order
    )
    assert decision is not None
    assert decision.decision == "keep_separate"
    assert decision.reason == "different counties"
    assert decision.decided_by == "tester"
    # The pair is never re-proposed: scan-gaps, detect, and propose all refuse.
    queue_module.scan_gaps(tree_store)
    assert not any(
        dup.parse_duplicate_note(t.due_note) == built.distractor_id
        for t in tree_store.list_research_tasks(status=None)
        if t.type == "duplicate_review"
    )
    assert {built.real_thomas_id, built.distractor_id} not in [
        {p.person_a_id, p.person_b_id}
        for p in dup.detect_duplicates(tree_store, default_config())
    ]
    with pytest.raises(ValueError, match="keep_separate"):
        review_module.propose_change(
            tree_store,
            {
                "action": "merge_persons",
                "keep_person_id": built.real_thomas_id,
                "remove_person_id": built.distractor_id,
            },
        )
    # Both Thomases still exist.
    assert tree_store.get_person(built.distractor_id) is not None


def test_merge_duplicate_review_action_merges(tree_store) -> None:
    john, jon = _jon_john_pair(tree_store)
    proposal = review_module.propose_change(
        tree_store,
        {
            "action": "merge_persons",
            "keep_person_id": john.id,
            "remove_person_id": jon.id,
        },
    )
    result = review_module.review_action(
        tree_store, proposal.id, "merge_duplicate",
        reason="same person, same dates", reviewed_by="tester",
    )
    assert result["status"] == "approved"
    assert result["applied"]["applied"] == "merge_persons"
    assert tree_store.get_person(jon.id) is None


# -- CLI + web UI (GEN-073) ---------------------------------------------------------


def _write_cli_config(tmp_path) -> object:
    config = tmp_path / "config.yaml"
    config.write_text(
        "tree:\n  generations_target: 4\n"
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    return config


def test_cli_duplicates_lists_pairs(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = _write_cli_config(tmp_path)
    store = TreeStore(tmp_path / "data", auto_sync=False)
    built = build_golden_fixture(store)
    result = runner.invoke(cli_app, ["--config", str(config), "duplicates"])
    assert result.exit_code == 0, result.output
    assert "Thomas Hawthorne vs Thomas Hawthorne" in result.output
    assert "score 67" in result.output
    assert built.distractor_id not in result.output  # names, not ids


def test_webui_queue_shows_duplicate_breakdown(tmp_path) -> None:
    from genealogy_agent.webui import create_app

    store = TreeStore(tmp_path / "data")
    built = build_golden_fixture(store)
    task = _thomas_task(store, built.real_thomas_id, built.distractor_id)
    worker = Worker(store, default_config())
    assert worker.run_task(task)["proposals"] == 1
    client = TestClient(create_app(tmp_path / "data"))
    response = client.get("/queue")
    assert response.status_code == 200
    assert "Merge Thomas Hawthorne into Thomas Hawthorne" in response.text
    assert "duplicate factor name" in response.text
    assert "duplicate score" in response.text
    assert "67" in response.text
