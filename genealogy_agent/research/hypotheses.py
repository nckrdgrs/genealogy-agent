"""Hypothesis generation (GEN-041, SPEC §6.2).

Research is falsifiable: for every task the worker forms 1–3
testable hypotheses and logs them *before* searching. A hypothesis
is a plain-language statement with a status:

- ``open`` — not yet tested.
- ``supported`` — a finding backed it.
- ``contradicted`` — a finding refuted it.
- ``inconclusive`` — searched, no decisive result.

A contradicted hypothesis is never re-searched blindly: when
hypotheses are (re)generated for a task, statements that already
exist as contradicted on that task are skipped, and statements
that already exist as open are reused, not duplicated.

Hypotheses are generated from the tree itself — the person's known
facts and their relatives' — with deterministic templates. The
worker (Sprint 4) does not invent dates or places: where the tree
has no usable fact, the hypothesis says so ("a birth record for
X exists") rather than guessing one.
"""

from __future__ import annotations

import re

from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import Hypothesis, Person
from genealogy_agent.tree.schemas import HypothesisCreate
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "generate_hypotheses",
    "has_contradicted_hypothesis",
    "mark_hypothesis",
]

MAX_HYPOTHESES_PER_TASK = 3


def has_contradicted_hypothesis(
    store: TreeStore, task_id: str, statement: str
) -> bool:
    """True when this exact statement is already contradicted on the task."""
    return any(
        h.statement == statement and h.status == "contradicted"
        for h in store.list_hypotheses(task_id)
    )


def mark_hypothesis(
    store: TreeStore,
    hypothesis_id: str,
    status: str,
    *,
    actor: str | None = None,
) -> Hypothesis | None:
    """Set a hypothesis status (open/supported/contradicted/inconclusive)."""
    if status not in ("open", "supported", "contradicted", "inconclusive"):
        raise ValueError(f"unknown hypothesis status: {status!r}")
    return store.set_hypothesis_status(hypothesis_id, status, actor=actor)


def _missing_event(due_note: str) -> str | None:
    match = re.search(r"missing (birth|death|marriage|burial|baptism)", due_note)
    return match.group(1) if match else None


def _relatives(store: TreeStore, person: Person) -> list[Person]:
    out: list[Person] = []
    for membership in store.list_person_families(person.id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id == person.id:
                continue
            found = store.get_person(other.person_id)
            if found is not None:
                out.append(found)
    return out


def _first_place(store: TreeStore, person: Person, claim_types: list[str]) -> str:
    """A place from the person's (or a relative's) claims, if any."""
    for subject in [person, *_relatives(store, person)]:
        for claim in store.list_claims(
            subject_id=subject.id, subject_kind="person"
        ):
            if claim.claim_type in claim_types and claim.place_raw:
                return claim.place_raw
    return ""


def _year_range(store: TreeStore, person: Person) -> tuple[int, int] | None:
    """A plausible birth-year range from the parents' birth years."""
    parents: list[int] = []
    for relative in _relatives(store, person):
        for claim in store.list_claims(
            subject_id=relative.id, subject_kind="person"
        ):
            if claim.claim_type != "birth" or not claim.date_raw:
                continue
            match = re.search(r"(\d{4})", claim.date_raw)
            if match:
                parents.append(int(match.group(1)))
    if not parents:
        return None
    return min(parents) + 15, max(parents) + 45


def _statements_for_task(
    store: TreeStore, task_type: str, person: Person | None, due_note: str
) -> list[str]:
    """Template statements for a task, most specific first."""
    if person is None:
        return ["A record exists that would fill this gap."]
    name = person_display_name(person)
    event = _missing_event(due_note)
    if task_type == "missing_event" and event in ("birth", "death"):
        out: list[str] = []
        place = _first_place(store, person, ["birth", "residence", "death"])
        if place:
            out.append(f"{name}'s {event} is recorded in {place}.")
        if event == "birth":
            years = _year_range(store, person)
            if years:
                out.append(
                    f"{name} was born between {years[0]} and {years[1]}."
                )
        out.append(f"A {event} record for {name} exists in public archives.")
        return out
    if task_type == "unsourced_fact":
        match = re.search(r"unsourced (\w+) claim", due_note)
        fact = match.group(1) if match else "fact"
        return [
            f"The {fact} fact for {name} is supported by a primary source.",
            f"The {fact} fact for {name} is contradicted by a primary source.",
        ]
    if task_type == "conflict":
        return [
            f"The conflicting fact for {name} is resolved by a primary source.",
        ]
    if task_type == "duplicate_review":
        return [
            f"{name} is the same person as the duplicate candidate.",
            f"{name} is a different person from the duplicate candidate.",
        ]
    if task_type == "place_standardise":
        return [f"The place in {name}'s records has one standard form."]
    if task_type == "source_check":
        return [f"The source for {name} supports the fact it is cited for."]
    if task_type == "brick_wall":
        return [f"A record exists that breaks the brick wall for {name}."]
    return [f"A record exists that would fill this gap for {name}."]


def generate_hypotheses(
    store: TreeStore,
    task_id: str,
    *,
    actor: str | None = None,
) -> list[Hypothesis]:
    """Form (and log) 1–3 hypotheses for a task, before any searching.

    Existing open hypotheses for the task are reused, not duplicated;
    contradicted statements are skipped, never re-searched. Returns
    the task's open hypotheses afterwards (at least one, at most
    ``MAX_HYPOTHESES_PER_TASK``).
    """
    task = store.get_research_task(task_id)
    if task is None:
        raise ValueError(f"no such task: {task_id}")
    existing = store.list_hypotheses(task_id)
    open_ones = [h for h in existing if h.status == "open"]
    person = (
        store.get_person(task.person_id) if task.person_id else None
    )
    wanted = _statements_for_task(store, task.type, person, task.due_note)
    for statement in wanted:
        if len(open_ones) >= MAX_HYPOTHESES_PER_TASK:
            break
        if any(h.statement == statement for h in existing):
            continue
        created = store.add_hypothesis(
            HypothesisCreate(task_id=task.id, statement=statement),
            actor=actor,
        )
        open_ones.append(created)
        existing.append(created)
    if not open_ones and not existing:
        # A fresh task whose templates produced nothing testable:
        # keep one open generic statement so it is still workable,
        # and let the worker's attempt limit (GEN-050) park it.
        # When hypotheses already exist but none is open, return
        # nothing — re-searching a resolved task would duplicate
        # work, and the worker parks it instead (GEN-050).
        generic = f"A record exists that would fill this gap for task {task.id}."
        created = store.add_hypothesis(
            HypothesisCreate(task_id=task.id, statement=generic),
            actor=actor,
        )
        open_ones.append(created)
    return open_ones
