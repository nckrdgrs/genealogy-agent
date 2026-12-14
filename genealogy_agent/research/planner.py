"""Planner (GEN-043–047, D4/D10, SPEC §10.1).

One planner interface, three strategies, chosen in config at
runtime (``research.strategy: bfs | priority | dfs``):

- ``BFSPlanner`` — generation by generation: tasks for people
  closest to the root first, then outward.
- ``PriorityPlanner`` — highest decayed priority first (SPEC §10.1
  order: conflicts, duplicates, brick walls, missing events for
  the closest generations, unsourced facts, then the rest).
- ``DFSPlanner`` — one line down, then the next: depth-first
  visit order from the root.

D10 decay applies in every strategy: a task's priority is
``base * (decay ^ distance)`` where distance is tree steps
(person/family edges) from the task's person to the nearest person
with user-approved evidence (see ``tree.distance``). A task beyond
``research.max_steps_from_approved_evidence`` steps — or with no
approved evidence anywhere reachable — is parked, not deleted.
Approving closer evidence re-prioritises it: the next
:func:`plan_tasks` un-parks tasks that are back within the limit.

"Generation" here is BFS depth from the root person
(``tree.root_person_id``): the root is depth 0, their parents and
children depth 1, and so on. People unreachable from the root
(or when no root is set) sort last.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from dataclasses import dataclass
from typing import Protocol

from genealogy_agent.config import AppConfig
from genealogy_agent.research import queue as queue_module
from genealogy_agent.tree.distance import (
    approved_evidence_distance,
    decayed_priority,
)
from genealogy_agent.tree.models import Person, ResearchTask
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "BFSPlanner",
    "DFSPlanner",
    "PlanResult",
    "Planner",
    "PriorityPlanner",
    "explain_pick",
    "park_note",
    "person_depth",
    "plan_tasks",
    "planner_for_strategy",
    "reprioritise",
    "score_task",
    "unpark_note",
]

logger = logging.getLogger(__name__)

_UNREACHABLE = 9999
_PARK_NOTE_RE = re.compile(r" \[parked: [^\]]*\]$")


@dataclass(frozen=True)
class ScoredTask:
    """A task with its planner numbers attached."""

    task: ResearchTask
    base_priority: float
    distance: int | None
    decayed_priority: float
    parked: bool
    park_reason: str = ""

    @property
    def explanation(self) -> str:
        return explain_pick(self)


def person_depth(store: TreeStore, person_id: str, root_id: str) -> int | None:
    """BFS steps from the root person (0 = the root themself).

    ``None`` when the root is unset, the person is missing, or the
    person is not reachable from the root.
    """
    if not root_id or store.get_person(person_id) is None:
        return None
    if person_id == root_id:
        return 0
    seen: set[str] = {root_id}
    queue: deque[tuple[str, int]] = deque([(root_id, 0)])
    while queue:
        current, depth = queue.popleft()
        for membership in store.list_person_families(current):
            for other in store.list_family_members(membership.family_id):
                if other.person_id in seen:
                    continue
                if other.person_id == person_id:
                    return depth + 1
                seen.add(other.person_id)
                queue.append((other.person_id, depth + 1))
    return None


def _dfs_neighbours(store: TreeStore, person_id: str) -> list[Person]:
    """Neighbours in DFS order: parents first, then everyone else.

    "One line down" means following the parent line: from a person,
    their parents (spouses of a family where the person is a child)
    come before spouses, children, and siblings, so a line is
    followed to its end before the next line starts.
    """
    parents: list[Person] = []
    others: list[Person] = []
    for membership in store.list_person_families(person_id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id == person_id:
                continue
            found = store.get_person(other.person_id)
            if found is None:
                continue
            if membership.role == "child" and other.role == "spouse":
                parents.append(found)
            else:
                others.append(found)
    def key(person: Person) -> tuple[str, str, str]:
        return (person.surname, person.given_names, person.id)

    parents.sort(key=key)
    others.sort(key=key)
    out: list[Person] = []
    seen: set[str] = set()
    for person in parents + others:
        if person.id not in seen:
            seen.add(person.id)
            out.append(person)
    return out


def dfs_visit_index(store: TreeStore, root_id: str) -> dict[str, int]:
    """Depth-first preorder index of every reachable person.

    From the root, one line is followed down before the next is
    started. People unreachable from the root get no index.
    """
    index: dict[str, int] = {}
    if not root_id or store.get_person(root_id) is None:
        return index
    counter = 0
    stack = [root_id]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        index[current] = counter
        counter += 1
        # Push in reverse so the first neighbour is visited first.
        for neighbour in reversed(_dfs_neighbours(store, current)):
            if neighbour.id not in seen:
                stack.append(neighbour.id)
    return index


_DUPLICATE_SCORE_RE = re.compile(r"\(score (\d+)\)")


def _base_score(
    store: TreeStore, task: ResearchTask, root_id: str, config: AppConfig
) -> float:
    """SPEC §10.1 base score, before decay.

    Type weight, plus a closeness bonus (closest generations first)
    and an "easiest wins" bonus (fewest attempts first).
    ``duplicate_review`` tasks are score-scaled (GEN-155): the
    fuzzy score is recovered from the due note and mapped through
    ``queue.duplicate_task_priority``, so a queue of sibling/spouse
    pairs cannot starve missing-event research. A duplicate task
    with no recoverable score keeps the flat type weight.
    """
    base: float | None = None
    if task.type == "duplicate_review":
        match = _DUPLICATE_SCORE_RE.search(task.due_note or "")
        if match is not None:
            base = queue_module.duplicate_task_priority(
                int(match.group(1)), config
            )
    if base is None:
        try:
            base = float(queue_module.base_priority(task.type))
        except ValueError:
            base = 10.0  # legacy "search" log tasks: plan last
    if task.person_id is not None:
        depth = person_depth(store, task.person_id, root_id)
        if depth is not None:
            base += max(0, 10 - depth)
    base += max(0, 5 - task.attempts)
    return base


def score_task(
    store: TreeStore, task: ResearchTask, config: AppConfig
) -> ScoredTask:
    """Score one task: base, D10 distance, decayed priority, parking.

    A task with no person (a tree-level task) cannot be measured
    against evidence, so it is scored at distance 0 — it is never
    parked for distance.
    """
    research = config.research
    root_id = config.tree.root_person_id
    base = _base_score(store, task, root_id, config)
    if task.person_id is None:
        distance: int | None = 0
    else:
        distance = approved_evidence_distance(store, task.person_id)
    decayed = decayed_priority(base, distance, research.evidence_decay_per_step)
    parked = False
    reason = ""
    if distance is None:
        parked = True
        reason = "no approved evidence anywhere reachable"
    elif distance > research.max_steps_from_approved_evidence:
        parked = True
        reason = (
            f"distance {distance} > limit "
            f"{research.max_steps_from_approved_evidence}"
        )
    if parked:
        decayed = 0.0
    return ScoredTask(
        task=task,
        base_priority=base,
        distance=distance,
        decayed_priority=decayed,
        parked=parked,
        park_reason=reason,
    )


def explain_pick(scored: ScoredTask) -> str:
    """One log line explaining why a task was (or was not) picked.

    Includes the D10 distance and the decayed priority (SPEC §10.1).
    """
    task = scored.task
    if scored.parked:
        return (
            f"park ({task.type}) {task.id}: {scored.park_reason} "
            f"(base {scored.base_priority:.1f}, distance {scored.distance})"
        )
    return (
        f"pick ({task.type}) {task.id}: base {scored.base_priority:.1f}, "
        f"distance {scored.distance}, decayed priority "
        f"{scored.decayed_priority:.1f}"
    )


class Planner(Protocol):
    """One planner interface (D4): every strategy orders tasks."""

    name: str

    def order(
        self, store: TreeStore, scored: list[ScoredTask], config: AppConfig
    ) -> list[ScoredTask]:
        """Order scored tasks, highest value first."""
        ...


class BFSPlanner:
    """Breadth-first: generation by generation (GEN-043)."""

    name = "bfs"

    def order(
        self, store: TreeStore, scored: list[ScoredTask], config: AppConfig
    ) -> list[ScoredTask]:
        root_id = config.tree.root_person_id

        def key(item: ScoredTask) -> tuple[int, float, str]:
            task = item.task
            depth = (
                person_depth(store, task.person_id, root_id)
                if task.person_id is not None
                else 0
            )
            return (
                depth if depth is not None else _UNREACHABLE,
                -item.base_priority,
                task.created_at.isoformat(),
            )

        return sorted(scored, key=key)


class PriorityPlanner:
    """Priority queue: highest decayed priority first (GEN-044)."""

    name = "priority"

    def order(
        self, store: TreeStore, scored: list[ScoredTask], config: AppConfig
    ) -> list[ScoredTask]:
        return sorted(
            scored,
            key=lambda item: (
                -item.decayed_priority,
                -item.base_priority,
                item.task.created_at.isoformat(),
            ),
        )


class DFSPlanner:
    """Depth-first: one line down, then the next (GEN-045)."""

    name = "dfs"

    def order(
        self, store: TreeStore, scored: list[ScoredTask], config: AppConfig
    ) -> list[ScoredTask]:
        visit = dfs_visit_index(store, config.tree.root_person_id)

        def key(item: ScoredTask) -> tuple[int, float, str]:
            task = item.task
            index = (
                visit.get(task.person_id, _UNREACHABLE)
                if task.person_id is not None
                else 0
            )
            return (index, -item.base_priority, task.created_at.isoformat())

        return sorted(scored, key=key)


_PLANNERS: dict[str, type[BFSPlanner | PriorityPlanner | DFSPlanner]] = {
    "bfs": BFSPlanner,
    "priority": PriorityPlanner,
    "dfs": DFSPlanner,
}


def planner_for_strategy(strategy: str) -> Planner:
    """The planner for a strategy name. Fails fast on an unknown one."""
    cls = _PLANNERS.get(strategy)
    if cls is None:
        raise ValueError(
            f"unknown research strategy: {strategy!r} "
            f"(one of {sorted(_PLANNERS)})"
        )
    return cls()


def park_note(due_note: str, reason: str) -> str:
    """Append a ``[parked: reason]`` note (stripping any older one)."""
    note = _PARK_NOTE_RE.sub("", due_note)
    return f"{note} [parked: {reason}]" if note else f"[parked: {reason}]"


def unpark_note(due_note: str) -> str:
    """Remove a ``[parked: ...]`` note, if present."""
    return _PARK_NOTE_RE.sub("", due_note)


@dataclass
class PlanResult:
    """What the planner decided: ordered work, and parked tasks."""

    ordered: list[ScoredTask]
    parked: list[ScoredTask]
    strategy: str


def reprioritise(store: TreeStore, config: AppConfig) -> list[str]:
    """Un-park tasks that are back within the evidence-distance limit.

    Returns the ids of the tasks re-opened. Called by
    :func:`plan_tasks` on every plan, so approving closer evidence
    re-prioritises a parked hypothesis on the next run (GEN-047).
    """
    reopened: list[str] = []
    for task in store.list_research_tasks(status="parked"):
        scored = score_task(store, task, config)
        if scored.parked:
            continue
        store.update_research_task(
            task.id,
            priority=int(round(scored.decayed_priority)),
            due_note=unpark_note(task.due_note),
        )
        store.set_task_status(task.id, "open")
        reopened.append(task.id)
        logger.info("reprioritised parked task %s: %s", task.id, scored.explanation)
    return reopened


def plan_tasks(
    store: TreeStore,
    tasks: list[ResearchTask],
    config: AppConfig,
    *,
    actor: str | None = None,
) -> PlanResult:
    """Order tasks with the configured strategy, applying D10 decay.

    Parked tasks are persisted as parked (with the reason appended
    to the due note) and returned separately. Callers that want
    parked tasks re-checked first should call :func:`reprioritise`
    before planning (the worker and the ``plan`` command do).
    Every decision is logged with its distance and decayed priority.
    """
    planner = planner_for_strategy(config.research.strategy)
    live = [
        t for t in tasks if t.status in ("open", "in_progress")
    ]
    scored = [score_task(store, task, config) for task in live]
    ordered: list[ScoredTask] = []
    parked: list[ScoredTask] = []
    for item in planner.order(store, scored, config):
        if item.parked:
            parked.append(item)
            if item.task.status != "parked":
                store.update_research_task(
                    item.task.id,
                    priority=0,
                    due_note=park_note(item.task.due_note, item.park_reason),
                )
                store.set_task_status(
                    item.task.id, "parked", actor=actor,
                    reason=item.park_reason,
                )
        else:
            ordered.append(item)
            if item.task.priority != int(round(item.decayed_priority)):
                store.update_research_task(
                    item.task.id,
                    priority=int(round(item.decayed_priority)),
                )
        logger.debug("planner [%s]: %s", planner.name, item.explanation)
    logger.info(
        "planner [%s]: %d task(s) to work, %d parked",
        planner.name, len(ordered), len(parked),
    )
    return PlanResult(ordered=ordered, parked=parked, strategy=planner.name)
