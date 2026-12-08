"""Planner (GEN-043–047, D4/D10): BFS / priority / DFS + decay + parking."""

from __future__ import annotations

import pytest

from genealogy_agent.config import AppConfig, ConfigError, load_config
from genealogy_agent.research import planner as planner_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)


def _person(store, given, surname="Hawthorne", status="deceased"):
    return store.create_person(
        PersonCreate(given_names=given, surname=surname, sex="M", status=status)
    )


def _family(store, child, *spouses):
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=child.id, family_id=family.id, role="child")
    )
    for spouse in spouses:
        store.add_person_to_family(
            PersonFamilyCreate(person_id=spouse.id, family_id=family.id, role="spouse")
        )
    return family


def _give_approved_evidence(store, person_id):
    claim = store.add_claim(
        ClaimCreate(
            subject_id=person_id, claim_type="birth", date_raw="1880",
            status="approved", confidence=90,
        )
    )
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))


def _tree(store):
    """Root Elias; parents Aaron + Beth; grandparents Edith + Frank (Aaron's),
    Grace + Henry (Beth's); child Carl + spouse Diana (Elias's)."""
    root = _person(store, "Elias")
    aaron = _person(store, "Aaron")
    beth = _person(store, "Beth")
    edith = _person(store, "Edith")
    frank = _person(store, "Frank")
    grace = _person(store, "Grace")
    henry = _person(store, "Henry")
    carl = _person(store, "Carl")
    diana = _person(store, "Diana")
    _family(store, root, aaron, beth)
    _family(store, aaron, edith, frank)
    _family(store, beth, grace, henry)
    _family(store, carl, root, diana)
    _give_approved_evidence(store, root.id)
    return {
        "root": root, "aaron": aaron, "beth": beth, "edith": edith,
        "frank": frank, "grace": grace, "henry": henry,
        "carl": carl, "diana": diana,
    }


def _config(store, people, **overrides):
    config = AppConfig()
    config.tree.root_person_id = people["root"].id
    for key, value in overrides.items():
        setattr(config.research, key, value)
    return config


def _missing_task(store, person_id):
    return queue_module.create_task(
        store, "missing_event", person_id=person_id, due_note="missing birth"
    )


def test_person_depth(tree_store) -> None:
    people = _tree(tree_store)
    assert planner_module.person_depth(tree_store, people["root"].id, people["root"].id) == 0
    assert planner_module.person_depth(tree_store, people["aaron"].id, people["root"].id) == 1
    assert planner_module.person_depth(tree_store, people["edith"].id, people["root"].id) == 2
    assert planner_module.person_depth(tree_store, people["carl"].id, people["root"].id) == 1
    assert planner_module.person_depth(tree_store, people["root"].id, "") is None


def test_bfs_visits_generation_by_generation(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(tree_store, people, strategy="bfs")
    tasks = [
        _missing_task(tree_store, people["edith"].id),
        _missing_task(tree_store, people["root"].id),
        _missing_task(tree_store, people["aaron"].id),
    ]
    result = planner_module.plan_tasks(tree_store, tasks, config)
    ordered = [item.task.person_id for item in result.ordered]
    assert ordered == [
        people["root"].id, people["aaron"].id, people["edith"].id,
    ]
    assert result.strategy == "bfs"


def test_dfs_follows_one_line_down(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(tree_store, people, strategy="dfs")
    tasks = [
        _missing_task(tree_store, people["beth"].id),
        _missing_task(tree_store, people["edith"].id),
        _missing_task(tree_store, people["root"].id),
    ]
    result = planner_module.plan_tasks(tree_store, tasks, config)
    ordered = [item.task.person_id for item in result.ordered]
    # DFS from Elias: Aaron's line (Edith) is visited before Beth's line.
    assert ordered.index(people["edith"].id) < ordered.index(people["beth"].id)
    assert ordered[0] == people["root"].id
    assert result.strategy == "dfs"


def test_priority_scores_conflicts_first(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(tree_store, people, strategy="priority")
    tasks = [
        _missing_task(tree_store, people["root"].id),
        queue_module.create_task(
            tree_store, "unsourced_fact", person_id=people["root"].id,
            due_note="unsourced birth claim",
        ),
        queue_module.create_task(
            tree_store, "conflict", person_id=people["root"].id, due_note="x",
        ),
    ]
    result = planner_module.plan_tasks(tree_store, tasks, config)
    types = [item.task.type for item in result.ordered]
    assert types == ["conflict", "missing_event", "unsourced_fact"]


def test_strategy_switch_changes_order(tree_store) -> None:
    people = _tree(tree_store)
    near = queue_module.create_task(
        tree_store, "unsourced_fact", person_id=people["aaron"].id,
        due_note="unsourced birth claim",
    )
    far = _missing_task(tree_store, people["edith"].id)
    bfs = planner_module.plan_tasks(
        tree_store, [near, far], _config(tree_store, people, strategy="bfs")
    )
    assert [item.task.id for item in bfs.ordered] == [near.id, far.id]
    priority = planner_module.plan_tasks(
        tree_store, [near, far], _config(tree_store, people, strategy="priority")
    )
    # far: base 60 + closeness 8 + easiest 5 = 73, decayed 73 * 0.85^2 = 52.7
    # near: base 40 + closeness 9 + easiest 5 = 54, decayed 54 * 0.85^1 = 45.9
    assert [item.task.id for item in priority.ordered] == [far.id, near.id]


def test_invalid_strategy_fails_fast(tmp_path) -> None:
    with pytest.raises(ValueError, match="unknown research strategy"):
        planner_module.planner_for_strategy("sideways")
    bad = tmp_path / "config.yaml"
    bad.write_text("research:\n  strategy: sideways\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="strategy"):
        load_config(bad)


def test_each_strategy_loads() -> None:
    for strategy in ("bfs", "priority", "dfs"):
        assert planner_module.planner_for_strategy(strategy).name == strategy


def test_decay_math_and_explanation(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(tree_store, people, strategy="priority")
    task = _missing_task(tree_store, people["edith"].id)
    scored = planner_module.score_task(tree_store, task, config)
    assert scored.distance == 2  # Edith -> Aaron -> Elias (approved)
    assert scored.base_priority == pytest.approx(60 + 8 + 5)  # type + closeness + easiest
    assert scored.decayed_priority == pytest.approx(73 * 0.85**2)
    line = scored.explanation
    assert "distance 2" in line
    assert f"{scored.decayed_priority:.1f}" in line


def test_beyond_limit_is_parked_not_deleted(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(
        tree_store, people, strategy="priority",
        max_steps_from_approved_evidence=1,
    )
    task = _missing_task(tree_store, people["edith"].id)  # distance 2
    result = planner_module.plan_tasks(tree_store, [task], config)
    assert result.ordered == []
    assert len(result.parked) == 1
    assert tree_store.get_research_task(task.id).status == "parked"
    assert "distance 2 > limit 1" in result.parked[0].park_reason
    # The task still exists — parked, not deleted.
    assert tree_store.get_research_task(task.id) is not None


def test_no_approved_evidence_anywhere_parks(tree_store) -> None:
    root = _person(tree_store, "Elias")
    config = AppConfig()
    config.tree.root_person_id = root.id
    task = _missing_task(tree_store, root.id)
    result = planner_module.plan_tasks(tree_store, [task], config)
    assert len(result.parked) == 1
    assert "no approved evidence" in result.parked[0].park_reason


def test_approving_closer_evidence_reprioritises(tree_store) -> None:
    people = _tree(tree_store)
    config = _config(
        tree_store, people, strategy="priority",
        max_steps_from_approved_evidence=1,
    )
    task = _missing_task(tree_store, people["edith"].id)  # distance 2 -> parked
    planner_module.plan_tasks(tree_store, [task], config)
    assert tree_store.get_research_task(task.id).status == "parked"
    # Approve a cited fact for Aaron (one step from Edith): distance 1.
    _give_approved_evidence(tree_store, people["aaron"].id)
    reopened = planner_module.reprioritise(tree_store, config)
    assert task.id in reopened
    assert tree_store.get_research_task(task.id).status == "open"
    # And it now plans in range.
    result = planner_module.plan_tasks(
        tree_store, [tree_store.get_research_task(task.id)], config
    )
    assert len(result.ordered) == 1
