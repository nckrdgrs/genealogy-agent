"""Evidence-distance (D10, SPEC §10.1).

The planner must know how far a hypothesis is from the closest
user-approved evidence, in tree steps, and lower its priority the
further away it is. Distance is measured on the person/family graph:
person — family — person edges. A person *has* approved evidence when
they have an approved or preferred claim with at least one citation —
a sourced fact the user (or the seed/import-approval flow) has stood
behind. Proposed claims do not count: they are not approved yet.

- :func:`approved_evidence_distance` — BFS steps from one person to
  the nearest person with approved evidence (0 = the person themself,
  ``None`` = nobody in the connected tree has any).
- :func:`decayed_priority` — ``base * (decay ** distance)``; ``None``
  distance means the hypothesis is parked (returns 0.0).
"""

from __future__ import annotations

from collections import deque

from genealogy_agent.tree.models import Person
from genealogy_agent.tree.store import TreeStore

__all__ = ["approved_evidence_distance", "decayed_priority", "has_approved_evidence"]


def has_approved_evidence(store: TreeStore, person_id: str) -> bool:
    """True when the person has an approved/preferred claim with ≥1 citation.

    Citations are looked up per claim (indexed, GEN-156), not by
    listing every citation in the tree — the planner calls this
    per task, and the old all-citations scan made planning
    quadratic at scale (GEN-161 profiling).
    """
    for claim in store.list_claims(subject_id=person_id, subject_kind="person"):
        if claim.status in ("approved", "preferred") and store.list_citations(
            claim_id=claim.id
        ):
            return True
    return False


def _neighbours(store: TreeStore, person_id: str) -> set[str]:
    """People one family edge away (spouses, parents, children, siblings)."""
    out: set[str] = set()
    for membership in store.list_person_families(person_id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id != person_id:
                out.add(other.person_id)
    return out


def approved_evidence_distance(store: TreeStore, person_id: str) -> int | None:
    """Tree steps to the nearest person with approved evidence.

    Returns 0 when the person themself has approved evidence,
    ``None`` when no one reachable has any (the hypothesis is then
    parked, per SPEC §10.1 — not deleted, re-checked later).
    """
    if store.get_person(person_id) is None:
        raise ValueError(f"no such person: {person_id}")
    seen: set[str] = {person_id}
    queue: deque[tuple[str, int]] = deque([(person_id, 0)])
    while queue:
        current, steps = queue.popleft()
        if has_approved_evidence(store, current):
            return steps
        for neighbour in _neighbours(store, current):
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append((neighbour, steps + 1))
    return None


def decayed_priority(base_priority: float, distance: int | None, decay: float) -> float:
    """Gradual D10 decay: ``base * (decay ** distance)``.

    ``None`` distance (no approved evidence anywhere reachable) parks
    the hypothesis: priority 0.0.
    """
    if distance is None:
        return 0.0
    return base_priority * (decay**distance)


def person_display_name(person: Person) -> str:
    """Display name for logs and the UI (identity fields only)."""
    return f"{person.given_names} {person.surname}".strip() or person.id
