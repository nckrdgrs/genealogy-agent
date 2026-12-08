"""Task queue (GEN-040, SPEC §6.2 / §10.1).

Tasks are persisted in SQLite — the Sprint 1 ``research_tasks``
table, reused as-is. There is no in-memory-only queue: a crash
leaves the queue exactly where it was.

Task types (the seven queue types from the backlog):

- ``missing_event`` — a vital event with no claim yet.
- ``unsourced_fact`` — an approved/preferred claim with no citation.
- ``brick_wall`` — a line the user flagged as stuck.
- ``conflict`` — a direct contradiction (GEN-032).
- ``duplicate_review`` — a possible duplicate pair to judge.
- ``place_standardise`` — a raw place that needs normalising.
- ``source_check`` — a source to verify against a fact.

Task statuses: ``open / in_progress / done / parked / blocked``.
``parked`` means "not now, try again later" (GEN-047/050);
``blocked`` means "cannot proceed" (e.g. living-person data must
never go to an adapter).

:func:`scan_gaps` finds the gaps a fresh tree has — missing vital
events, unsourced facts, conflicts, and duplicate candidates — and
opens one task per gap. It is idempotent: running it twice creates
nothing the second time.
"""

from __future__ import annotations

import json
import re

from genealogy_agent.config import AppConfig, default_config
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree.models import ResearchTask
from genealogy_agent.tree.schemas import ResearchTaskCreate
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "TASK_STATUSES",
    "TASK_TYPES",
    "base_priority",
    "create_task",
    "duplicate_task_priority",
    "list_queue",
    "scan_gaps",
    "set_task_status",
]

TASK_TYPES = frozenset(
    {
        "missing_event",
        "unsourced_fact",
        "brick_wall",
        "conflict",
        "duplicate_review",
        "place_standardise",
        "source_check",
    }
)

TASK_STATUSES = frozenset({"open", "in_progress", "done", "parked", "blocked"})

# The "search" type is used by the Sprint 3 research log
# (``log_search``) for its bookkeeping tasks. It is not a queue
# type — the planner never orders it — but it must keep working.
_LEGACY_TYPES = frozenset({"search"})

# Base priorities for gap tasks (SPEC §10.1 order, before decay).
# Conflicts first, then brick walls, then missing events for the
# closest generations, then unsourced facts, then the rest.
# ``duplicate_review`` is the exception since GEN-155: its flat 90
# let every sibling/spouse pair outrank missing-event research
# (21 such tasks on the golden fixture), so duplicate tasks are
# score-scaled instead — see duplicate_task_priority(). The 90
# remains only as the fallback for a duplicate task whose score
# cannot be recovered from its due note.
_BASE_PRIORITY = {
    "conflict": 100,
    "duplicate_review": 90,
    "brick_wall": 80,
    "missing_event": 60,
    "unsourced_fact": 40,
    "source_check": 30,
    "place_standardise": 20,
}


def base_priority(task_type: str) -> int:
    """The SPEC §10.1 base priority for a task type (before decay)."""
    if task_type not in _BASE_PRIORITY:
        raise ValueError(f"unknown task type: {task_type!r}")
    return _BASE_PRIORITY[task_type]


def duplicate_task_priority(score: int, config: AppConfig) -> float:
    """Planner base priority for a duplicate pair (GEN-155).

    ``task_priority_base + task_priority_per_point * score`` from
    config (defaults 10 + 0.6·score): a review-threshold pair (60)
    bases at 46, the planted distractor (67) at 50.2, a
    merge-threshold pair (85) at 61 — so missing-event research
    (base 60) is no longer starved by sibling/spouse pairs, while
    a near-certain duplicate still plans early. Owner-correctable
    in config; the planner adds closeness/attempt bonuses and D10
    decay on top, as for every task.
    """
    duplicates = config.duplicates
    return duplicates.task_priority_base + duplicates.task_priority_per_point * score


def create_task(
    store: TreeStore,
    task_type: str,
    *,
    person_id: str | None = None,
    priority: int | None = None,
    due_note: str = "",
    actor: str | None = None,
) -> ResearchTask:
    """Open a queue task. Raises ValueError on an unknown type."""
    if task_type not in TASK_TYPES:
        raise ValueError(
            f"unknown task type: {task_type!r} "
            f"(one of {sorted(TASK_TYPES)})"
        )
    if person_id is not None and store.get_person(person_id) is None:
        raise ValueError(f"no such person: {person_id}")
    return store.create_research_task(
        ResearchTaskCreate(
            type=task_type,
            person_id=person_id,
            priority=priority if priority is not None else base_priority(task_type),
            due_note=due_note,
        ),
        actor=actor,
    )


def set_task_status(
    store: TreeStore,
    task_id: str,
    status: str,
    *,
    actor: str | None = None,
) -> ResearchTask | None:
    """Set a task's status. Raises ValueError on an unknown status."""
    if status not in TASK_STATUSES:
        raise ValueError(
            f"unknown task status: {status!r} "
            f"(one of {sorted(TASK_STATUSES)})"
        )
    return store.set_task_status(task_id, status, actor=actor)


def list_queue(
    store: TreeStore, *, status: str | None = "open"
) -> list[ResearchTask]:
    """Queue tasks, highest priority first (``status=None`` = all)."""
    if status is not None and status not in TASK_STATUSES:
        raise ValueError(f"unknown task status: {status!r}")
    return store.list_research_tasks(status=status)


def _live_task_keys(
    store: TreeStore,
) -> set[tuple[str, str | None, str]]:
    """Keys of every non-done task: (type, person_id, due note).

    Parked and blocked tasks count: the gap is already tracked, and
    re-scanning must not open a duplicate for it. (The planner
    appends a ``[parked: ...]`` note to a parked task's due note, so
    the comparison strips that suffix first.) Built once per scan
    (GEN-161): checking per gap by re-listing every task made
    ``scan_gaps`` quadratic at scale.
    """
    keys: set[tuple[str, str | None, str]] = set()
    for status in ("open", "in_progress", "parked", "blocked"):
        for task in store.list_research_tasks(status=status):
            note = re.sub(r" \[parked: [^\]]*\]$", "", task.due_note)
            keys.add((task.type, task.person_id, note))
    return keys


def _scan_duplicates(
    store: TreeStore, config: AppConfig, *, actor: str | None = None
) -> int:
    """Open one ``duplicate_review`` task per candidate pair (GEN-070/072).

    Detection runs fuzzy-only here — the gap scan owns no LLM
    client, so the judge (if configured) runs later, in the worker.
    The task's person is the pair's first person; the due note
    names the second person and the fuzzy score, so the worker can
    recover the pair from the task alone. Pairs with a pending
    merge proposal, or a human ``keep_separate`` decision, are
    never re-opened (the decision check lives in
    :func:`detect_duplicates`).
    """
    created = 0
    live_keys = _live_task_keys(store)
    pending_merges = {
        (change.get("keep_person_id"), change.get("remove_person_id"))
        for proposal in store.list_proposals(status="pending")
        for change in [json.loads(proposal.change_json)]
        if change.get("action") == "merge_persons"
    }
    for pair in duplicates_module.detect_duplicates(store, config):
        keep_id, remove_id = duplicates_module.choose_keep_remove(
            store, pair.person_a_id, pair.person_b_id
        )
        if (keep_id, remove_id) in pending_merges:
            continue
        note = duplicates_module.format_duplicate_note(pair)
        key = ("duplicate_review", pair.person_a_id, note)
        if key in live_keys:
            continue
        live_keys.add(key)
        create_task(
            store, "duplicate_review", person_id=pair.person_a_id,
            priority=round(duplicate_task_priority(pair.score, config)),
            due_note=note, actor=actor,
        )
        created += 1
    return created


def scan_gaps(
    store: TreeStore,
    *,
    config: AppConfig | None = None,
    actor: str | None = None,
) -> dict[str, int]:
    """Open one task per gap in the tree. Idempotent.

    - ``missing_event``: a person with no birth claim at all, and a
      deceased person with no death claim. The due note names the
      event (``missing birth`` / ``missing death``) — the hypothesis
      generator reads it.
    - ``unsourced_fact``: an approved/preferred claim with no
      citation at all. Due note: ``unsourced <type> claim``.
    - ``duplicate_review``: via fuzzy duplicate detection (GEN-070).
      Due note: ``duplicate <other person id> (score N)``.
    - ``conflict``: via the Sprint 3 conflict sync (GEN-032).

    Returns ``{"created": n, "skipped": n, "conflicts_created": n,
    "conflicts_resolved": n, "duplicates_created": n}``. "Skipped"
    counts gaps that already have an open (or in-progress) task.
    """
    app_config = config if config is not None else default_config()
    live_keys = _live_task_keys(store)
    created = 0
    skipped = 0
    for person in store.list_persons():
        claims = store.list_claims(subject_id=person.id, subject_kind="person")
        live = [c for c in claims if c.status != "rejected"]
        if not any(c.claim_type == "birth" for c in live):
            note = "missing birth"
            if ("missing_event", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "missing_event", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("missing_event", person.id, note))
                created += 1
        if person.status == "deceased" and not any(
            c.claim_type == "death" for c in live
        ):
            note = "missing death"
            if ("missing_event", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "missing_event", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("missing_event", person.id, note))
                created += 1
        for claim in live:
            if claim.status not in ("approved", "preferred"):
                continue
            if store.list_citations(claim_id=claim.id):
                continue
            note = f"unsourced {claim.claim_type} claim"
            if ("unsourced_fact", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "unsourced_fact", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("unsourced_fact", person.id, note))
                created += 1
    synced = conflicts_module.sync_conflict_tasks(store)
    duplicates_created = _scan_duplicates(store, app_config, actor=actor)
    return {
        "created": created,
        "skipped": skipped,
        "conflicts_created": synced["created"],
        "conflicts_resolved": synced["resolved"],
        "duplicates_created": duplicates_created,
    }
