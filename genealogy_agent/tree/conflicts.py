"""Conflict detection (GEN-032, SPEC §8 conflict rule).

A *direct contradiction* is two approved/preferred claims about the
same subject and the same single-valued fact that cannot both be
true — e.g. two different birth years for one person, each from a
sourced fact. Multi-valued facts (residence, occupation, …) are
never contradictions: a person can live in two places.

Consequences (SPEC §8):

- A finding that touches a contradicted fact is forced to **Propose**,
  regardless of score — see :func:`review.force_propose_on_conflict`
  in ``review.py``. It may never be auto-approved.
- Every detected conflict is a first-class queue item: an open
  ``research_tasks`` row of type ``conflict`` (synced by
  :func:`sync_conflict_tasks`), so the queue page and the CLI show
  conflicts alongside proposals.

``name`` claims are excluded: two different names are variants, not
a contradiction (GEN-012).
"""

from __future__ import annotations

from dataclasses import dataclass

from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree.models import Claim
from genealogy_agent.tree.store import TreeStore

__all__ = ["Conflict", "detect_conflicts", "sync_conflict_tasks"]

# Claim types with at most one true value per subject.
_SINGLE_VALUED_TYPES = frozenset(
    {"birth", "death", "burial", "baptism", "marriage", "divorce"}
)


@dataclass(frozen=True)
class Conflict:
    """Two or more approved facts about one subject that disagree."""

    subject_id: str
    subject_kind: str
    claim_type: str
    claims: tuple[Claim, ...]

    @property
    def key(self) -> str:
        """Stable key, also used as the conflict task's due note."""
        return f"conflict:{self.subject_kind}:{self.subject_id}:{self.claim_type}"

    def describe(self) -> str:
        """One line: what disagrees, with both values."""
        values = "; ".join(
            _claim_summary(claim) for claim in self.claims
        )
        return f"{self.claim_type} conflict: {values}"


def _claim_summary(claim: Claim) -> str:
    value = claim.value_raw or claim.date_raw or claim.place_raw
    return f"{value!r} (confidence {claim.confidence})"


def detect_conflicts(store: TreeStore) -> list[Conflict]:
    """All direct contradictions currently in the tree.

    Groups approved/preferred claims by (subject, type) for
    single-valued types; a group is a conflict when it holds ≥2
    distinct (value_norm, date_norm) pairs. Proposed and rejected
    claims never create a conflict — only facts the tree stands
    behind can contradict each other.
    """
    groups: dict[tuple[str, str, str], list[Claim]] = {}
    for claim in store.list_claims():
        if claim.claim_type not in _SINGLE_VALUED_TYPES:
            continue
        if claim.status not in ("approved", "preferred"):
            continue
        key = (claim.subject_id, claim.subject_kind, claim.claim_type)
        groups.setdefault(key, []).append(claim)
    conflicts: list[Conflict] = []
    for (subject_id, subject_kind, claim_type), claims in sorted(groups.items()):
        distinct = {(c.value_norm, c.date_norm) for c in claims}
        if len(distinct) < 2:
            continue
        conflicts.append(
            Conflict(
                subject_id=subject_id,
                subject_kind=subject_kind,
                claim_type=claim_type,
                claims=tuple(sorted(claims, key=lambda c: c.id)),
            )
        )
    return conflicts


def conflict_sources(store: TreeStore, conflict: Conflict) -> dict[str, list[str]]:
    """Source titles behind each side of a conflict (claim id → titles)."""
    out: dict[str, list[str]] = {}
    for claim in conflict.claims:
        out[claim.id] = [
            detail.source.title
            for detail in citations_module.claim_citation_detail(store, claim.id)
        ]
    return out


def sync_conflict_tasks(store: TreeStore) -> dict[str, int]:
    """Keep one open ``conflict`` task per detected conflict.

    Creates a task for each new conflict; marks done the tasks whose
    conflict has been resolved (the claims no longer contradict).
    Idempotent: running it twice creates nothing the second time.
    Returns ``{"created": n, "resolved": n}``.
    """
    from genealogy_agent.tree.schemas import ResearchTaskCreate

    conflicts = detect_conflicts(store)
    live_keys = {c.key for c in conflicts}
    created = 0
    for conflict in conflicts:
        person_id = (
            conflict.subject_id if conflict.subject_kind == "person" else None
        )
        existing = [
            t
            for t in store.list_research_tasks(status="open")
            if t.type == "conflict" and t.due_note == conflict.key
        ]
        if existing:
            continue
        store.create_research_task(
            ResearchTaskCreate(
                type="conflict",
                person_id=person_id,
                priority=100,
                due_note=conflict.key,
            )
        )
        created += 1
    resolved = 0
    for task in store.list_research_tasks(status="open"):
        if task.type == "conflict" and task.due_note not in live_keys:
            store.set_task_status(task.id, "done")
            resolved += 1
    return {"created": created, "resolved": resolved}
