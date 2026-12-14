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
import logging
import re
from datetime import UTC, datetime
from typing import Any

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
    "list_parked_blocked",
    "list_queue",
    "parked_blocked_row",
    "scan_gaps",
    "set_task_status",
    "task_status_reason",
]

logger = logging.getLogger(__name__)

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
    reason: str | None = None,
    next_retry_at: datetime | None = None,
) -> ResearchTask | None:
    """Set a task's status. Raises ValueError on an unknown status.

    ``reason`` / ``next_retry_at`` are recorded for parked/blocked
    tasks (GEN-173) so the queue view can explain them.
    """
    if status not in TASK_STATUSES:
        raise ValueError(
            f"unknown task status: {status!r} "
            f"(one of {sorted(TASK_STATUSES)})"
        )
    return store.set_task_status(
        task_id, status, actor=actor,
        reason=reason, next_retry_at=next_retry_at,
    )


def list_queue(
    store: TreeStore, *, status: str | None = "open"
) -> list[ResearchTask]:
    """Queue tasks, highest priority first (``status=None`` = all)."""
    if status is not None and status not in TASK_STATUSES:
        raise ValueError(f"unknown task status: {status!r}")
    return store.list_research_tasks(status=status)


_LEGACY_REASON_RE = re.compile(r"\[(?:parked|blocked): ([^\]]*)\]\s*$")


def task_status_reason(task: ResearchTask) -> str:
    """Why a task is parked/blocked (GEN-173).

    The recorded ``status_reason`` wins; rows parked before
    migration 007 only carry a ``[parked: ...]`` / ``[blocked:
    ...]`` due-note suffix, which is parsed as a fallback.
    """
    if task.status_reason:
        return task.status_reason
    match = _LEGACY_REASON_RE.search(task.due_note or "")
    return match.group(1) if match else ""


def parked_blocked_row(
    store: TreeStore, task: ResearchTask
) -> dict[str, Any]:
    """One parked/blocked task as a display/JSON row (GEN-173)."""
    from genealogy_agent.tree.distance import person_display_name

    person = store.get_person(task.person_id) if task.person_id else None
    hypotheses = store.list_hypotheses(task.id)
    since = task.status_since or task.updated_at

    def _iso(value: datetime | None) -> str | None:
        # SQLite returns naive datetimes; stored values are UTC.
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat()

    return {
        "id": task.id,
        "type": task.type,
        "status": task.status,
        "priority": task.priority,
        "person_id": task.person_id,
        "person_name": person_display_name(person) if person else None,
        "due_note": task.due_note,
        "reason": task_status_reason(task),
        "since": _iso(since),
        "attempts": task.attempts,
        "next_retry_at": _iso(task.next_retry_at),
        "hypothesis": hypotheses[0].statement if hypotheses else None,
    }


def list_parked_blocked(
    store: TreeStore, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Parked and/or blocked tasks as rows, oldest-parked first."""
    wanted = [status] if status else ["parked", "blocked"]
    rows = [
        parked_blocked_row(store, task)
        for one in wanted
        for task in store.list_research_tasks(status=one)
    ]
    rows.sort(key=lambda row: (row["since"] or "", row["id"]))
    return rows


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
    logger.info("scan-gaps: checking for duplicate candidates")
    live_keys = _live_task_keys(store)
    pending_merges = {
        (change.get("keep_person_id"), change.get("remove_person_id"))
        for proposal in store.list_proposals(status="pending")
        for change in [json.loads(proposal.change_json)]
        if change.get("action") == "merge_persons"
    }
    pairs = duplicates_module.detect_duplicates(store, config)
    logger.info(
        "scan-gaps: %d duplicate candidate pair(s) at/above threshold",
        len(pairs),
    )
    for pair in pairs:
        logger.debug(
            "scan-gaps: duplicate pair %s vs %s score %s",
            pair.person_a_id, pair.person_b_id, pair.score,
        )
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
    persons = store.list_persons()
    logger.info(
        "scan-gaps: examining %d person(s) for missing events "
        "and unsourced facts",
        len(persons),
    )
    live_keys = _live_task_keys(store)
    created = 0
    skipped = 0
    created_by_type: dict[str, int] = {}
    gaps_by_type: dict[str, int] = {}
    for person in persons:
        logger.debug(
            "scan-gaps: examining person %s (%s %s)",
            person.id, person.given_names, person.surname,
        )
        claims = store.list_claims(subject_id=person.id, subject_kind="person")
        live = [c for c in claims if c.status != "rejected"]
        if not any(c.claim_type == "birth" for c in live):
            note = "missing birth"
            gaps_by_type["missing_event"] = (
                gaps_by_type.get("missing_event", 0) + 1
            )
            logger.debug(
                "scan-gaps: gap missing_event for %s: %s", person.id, note
            )
            if ("missing_event", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "missing_event", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("missing_event", person.id, note))
                created += 1
                created_by_type["missing_event"] = (
                    created_by_type.get("missing_event", 0) + 1
                )
        if person.status == "deceased" and not any(
            c.claim_type == "death" for c in live
        ):
            note = "missing death"
            gaps_by_type["missing_event"] = (
                gaps_by_type.get("missing_event", 0) + 1
            )
            logger.debug(
                "scan-gaps: gap missing_event for %s: %s", person.id, note
            )
            if ("missing_event", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "missing_event", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("missing_event", person.id, note))
                created += 1
                created_by_type["missing_event"] = (
                    created_by_type.get("missing_event", 0) + 1
                )
        for claim in live:
            if claim.status not in ("approved", "preferred"):
                continue
            if store.list_citations(claim_id=claim.id):
                continue
            note = f"unsourced {claim.claim_type} claim"
            gaps_by_type["unsourced_fact"] = (
                gaps_by_type.get("unsourced_fact", 0) + 1
            )
            logger.debug(
                "scan-gaps: gap unsourced_fact for %s: %s (claim %s)",
                person.id, note, claim.id,
            )
            if ("unsourced_fact", person.id, note) in live_keys:
                skipped += 1
            else:
                create_task(
                    store, "unsourced_fact", person_id=person.id,
                    due_note=note, actor=actor,
                )
                live_keys.add(("unsourced_fact", person.id, note))
                created += 1
                created_by_type["unsourced_fact"] = (
                    created_by_type.get("unsourced_fact", 0) + 1
                )
    logger.info(
        "scan-gaps: %d person(s) examined, gaps by type %s, "
        "%d task(s) created so far, %d already tracked",
        len(persons), gaps_by_type or "{}", created, skipped,
    )
    logger.info("scan-gaps: syncing conflict tasks")
    synced = conflicts_module.sync_conflict_tasks(store)
    logger.info(
        "scan-gaps: conflict tasks %d created, %d resolved",
        synced["created"], synced["resolved"],
    )
    duplicates_created = _scan_duplicates(store, app_config, actor=actor)
    if duplicates_created:
        created_by_type["duplicate_review"] = duplicates_created
    if synced["created"]:
        created_by_type["conflict"] = synced["created"]
    logger.info(
        "scan-gaps: done — %d task(s) created %s, %d already "
        "tracked, %d conflict(s) resolved",
        created + duplicates_created + synced["created"],
        created_by_type or "{}", skipped, synced["resolved"],
    )
    return {
        "created": created,
        "skipped": skipped,
        "conflicts_created": synced["created"],
        "conflicts_resolved": synced["resolved"],
        "duplicates_created": duplicates_created,
    }
