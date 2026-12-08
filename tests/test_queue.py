"""Task queue (GEN-040): types, statuses, persistence, gap scan."""

from __future__ import annotations

import pytest

from genealogy_agent.research import queue as queue_module
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    PersonCreate,
)


def _person(store, name="Elias", surname="Hawthorne", status="deceased"):
    return store.create_person(
        PersonCreate(given_names=name, surname=surname, sex="M", status=status)
    )


def test_create_task_validates_type(tree_store) -> None:
    with pytest.raises(ValueError, match="unknown task type"):
        queue_module.create_task(tree_store, "teleport")


def test_create_task_validates_person(tree_store) -> None:
    with pytest.raises(ValueError, match="no such person"):
        queue_module.create_task(tree_store, "missing_event", person_id="missing")


def test_task_statuses(tree_store) -> None:
    person = _person(tree_store)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=person.id, due_note="missing birth"
    )
    assert task.status == "open"
    assert task.priority == 60  # SPEC §10.1 base for missing_event
    for status in ("in_progress", "parked", "blocked"):
        assert queue_module.set_task_status(tree_store, task.id, status) is not None
    with pytest.raises(ValueError, match="unknown task status"):
        queue_module.set_task_status(tree_store, task.id, "flying")
    queue_module.set_task_status(tree_store, task.id, "done")
    assert queue_module.list_queue(tree_store, status="done")[0].id == task.id


def test_tasks_persist_in_sqlite(tree_store) -> None:
    person = _person(tree_store)
    task = queue_module.create_task(
        tree_store, "brick_wall", person_id=person.id, due_note="stuck line"
    )
    # A fresh store object on the same directory sees the same queue.
    from genealogy_agent.tree.store import TreeStore

    again = TreeStore(tree_store.data_dir, auto_sync=False)
    found = again.get_research_task(task.id)
    assert found is not None and found.type == "brick_wall"


def test_all_seven_types(tree_store) -> None:
    person = _person(tree_store)
    for task_type in sorted(queue_module.TASK_TYPES):
        task = queue_module.create_task(
            tree_store, task_type, person_id=person.id
        )
        assert task.type == task_type
    assert len(queue_module.TASK_TYPES) == 7


def test_scan_gaps_creates_missing_birth(tree_store) -> None:
    person = _person(tree_store)
    result = queue_module.scan_gaps(tree_store)
    assert result["created"] >= 1
    tasks = queue_module.list_queue(tree_store)
    assert any(
        t.type == "missing_event" and t.person_id == person.id for t in tasks
    )


def test_scan_gaps_is_idempotent(tree_store) -> None:
    _person(tree_store)
    first = queue_module.scan_gaps(tree_store)
    second = queue_module.scan_gaps(tree_store)
    assert second["created"] == 0
    assert second["skipped"] == first["created"] + first["skipped"]


def test_scan_gaps_skips_parked_task(tree_store) -> None:
    _person(tree_store)
    queue_module.scan_gaps(tree_store)
    task = queue_module.list_queue(tree_store)[0]
    queue_module.set_task_status(tree_store, task.id, "parked")
    result = queue_module.scan_gaps(tree_store)
    assert result["created"] == 0  # the parked task still covers the gap


def test_scan_gaps_unsourced_fact(tree_store) -> None:
    person = _person(tree_store)
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1880",
            status="approved", confidence=90,
        )
    )
    result = queue_module.scan_gaps(tree_store)
    tasks = queue_module.list_queue(tree_store)
    assert any(t.type == "unsourced_fact" for t in tasks)
    assert result["created"] >= 1


def test_scan_gaps_no_death_task_for_living_person(tree_store) -> None:
    _person(tree_store, status="living")
    queue_module.scan_gaps(tree_store)
    tasks = queue_module.list_queue(tree_store)
    assert not any("missing death" in t.due_note for t in tasks)
