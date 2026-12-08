"""Shared LLM-architecture seam (D7, Sprint 7a).

D7 was decided 2026-12-08: tool-calling, structured pipeline,
and hybrid are all implemented behind one interface and selected
at runtime via ``llm.architecture`` — the same pattern as D4/D5/
D6. Sprint 7a builds the seam, the skills file (GEN-092), the
shared guarded tools (GEN-093), the structured pipeline
(GEN-094), and the never-invents-facts verifier (GEN-098).
Sprint 7b adds tool-calling + hybrid + the comparison harness
against this same interface, with no refactoring of the seam.

The seam, deliberately small:

- :class:`ResearchArchitecture` — ``run_task(task, context)``
  returns the same result dict the legacy worker returns
  (status/findings/proposals/searches/llm_calls/...), so the
  shared runner, reports, and bounds reporting cannot drift
  between architectures.
- :class:`ArchitectureContext` — everything an architecture may
  touch: store, config, adapters, LLM client, loaded skills,
  the per-task :class:`TaskBudget`, the guarded tool registry,
  and deterministic task-lifecycle services (park/finish/finding
  writing/query building) supplied by the worker. Architectures
  get no other write path: claim writes go through the
  ``propose_claim`` tool, which only ever opens a human-review
  proposal.
- :class:`TaskBudget` — searches / LLM calls / wall-clock for
  one task, enforced in the tool layer. Exceeding a bound raises
  :class:`BudgetExceeded`; the architecture parks the task with
  the reason recorded (SPEC §10.2).

``llm.architecture: test`` (the shipped default until the owner
runs the 7b harness against their configured model and picks a
default from the report) means the pre-D7 legacy worker:
deterministic search + LLM judge, unchanged. It is *not* the
harness. All three D7 architectures are implemented (7b); an
unknown name fails clearly rather than silently falling back.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from genealogy_agent.architectures.skills import LoadedSkill
from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import LLMClient
from genealogy_agent.research.adapters import SearchAdapter, SearchQuery
from genealogy_agent.research.variants import Variant
from genealogy_agent.tree.models import Finding, Hypothesis, Person, ResearchTask
from genealogy_agent.tree.store import TreeStore

if TYPE_CHECKING:
    from genealogy_agent.tools.registry import ToolRegistry

__all__ = [
    "ARCHITECTURE_NAMES",
    "IMPLEMENTED_ARCHITECTURES",
    "ArchitectureContext",
    "ArchitectureNotImplementedError",
    "BudgetExceeded",
    "ResearchArchitecture",
    "TaskBudget",
    "TaskServices",
    "architecture_status",
    "get_architecture",
]

ARCHITECTURE_NAMES = ("test", "tool-calling", "pipeline", "hybrid")

# Configured vs implemented (GEN-159 pattern): all four values
# are implemented as of Sprint 7b ("test" = legacy worker).
IMPLEMENTED_ARCHITECTURES: dict[str, bool] = {
    "test": True,
    "pipeline": True,
    "tool-calling": True,
    "hybrid": True,
}


class ArchitectureNotImplementedError(RuntimeError):
    """An architecture name with no implementation behind it."""


class BudgetExceeded(RuntimeError):
    """A per-task bound (searches / LLM calls / wall-clock) hit."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def architecture_status(name: str) -> str:
    """One-line status for `genealogy status` / reports."""
    if name == "test":
        return (
            "legacy worker (shipped default until the owner runs "
            "the D7 harness and picks a default)"
        )
    if name == "pipeline":
        return "structured pipeline (Sprint 7a)"
    if name == "tool-calling":
        return "tool-calling agent (Sprint 7b)"
    if name == "hybrid":
        return "hybrid: LLM planning + pipeline extraction (Sprint 7b)"
    return "unknown"


@dataclass
class TaskBudget:
    """Per-task bounds (SPEC §10.2), enforced by the tool layer."""

    max_searches: int
    max_llm_calls: int
    deadline: float
    clock: Callable[[], float] = time.monotonic
    max_task_minutes: int = 10
    searches: int = 0
    llm_calls: int = 0

    def check_wall_clock(self) -> None:
        if self.clock() > self.deadline:
            raise BudgetExceeded(
                "wall_clock",
                f"wall-clock bound reached ({self.max_task_minutes} min)",
            )

    def ensure_search_available(self) -> None:
        self.check_wall_clock()
        if self.searches >= self.max_searches:
            raise BudgetExceeded(
                "searches", f"search bound reached ({self.max_searches})"
            )

    def consume_search(self) -> None:
        self.ensure_search_available()
        self.searches += 1

    def ensure_llm_available(self) -> None:
        self.check_wall_clock()
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded(
                "llm_calls",
                f"LLM-call bound reached ({self.max_llm_calls})",
            )

    def consume_llm_call(self) -> None:
        self.ensure_llm_available()
        self.llm_calls += 1

    def to_dict(self) -> dict[str, int]:
        return {
            "searches": self.searches,
            "llm_calls": self.llm_calls,
            "max_searches": self.max_searches,
            "max_llm_calls": self.max_llm_calls,
        }


class TaskServices(Protocol):
    """Deterministic task-lifecycle services the worker supplies.

    Architectures decide *how* to research; the worker still owns
    parking, finishing, finding rows, and query construction, so
    idempotency and reporting stay identical across architectures.
    """

    def park(
        self, task: ResearchTask, reason: str, state: dict[str, Any]
    ) -> dict[str, Any]: ...

    def finish(self, task: ResearchTask, state: dict[str, Any]) -> None: ...

    def write_finding(
        self,
        hypothesis: Hypothesis,
        adapter: str,
        query: str,
        date_range: str,
        *,
        outcome: str,
        summary: str,
        confidence: int,
        score_breakdown: dict[str, Any] | None = None,
        evidence_id: str | None = None,
    ) -> Finding: ...

    def build_queries(
        self,
        task: ResearchTask,
        hypothesis: Hypothesis,
        person: Person | None,
        variants: list[Variant],
    ) -> list[SearchQuery]: ...

    def already_searched(
        self, hypothesis_id: str, query: str, adapter: str
    ) -> bool: ...

    def relative_persons(self, person: Person | None) -> list[Person]: ...

    def is_possibly_living(self, person: Person) -> bool: ...


@dataclass
class ArchitectureContext:
    """Everything one architecture run may touch, for one task."""

    store: TreeStore
    config: AppConfig
    adapters: list[SearchAdapter]
    llm_client: LLMClient | None
    actor: str
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    skill: LoadedSkill
    budget: TaskBudget
    tools: ToolRegistry
    services: TaskServices
    architecture: str = "pipeline"
    # Free-form per-task notes an architecture may add to its
    # result dict (tool-call counts, failure categories for 7b).
    notes: dict[str, Any] = field(default_factory=dict)


class ResearchArchitecture(Protocol):
    """One D7 architecture: task in, result dict out."""

    name: str

    def run_task(
        self, task: ResearchTask, context: ArchitectureContext
    ) -> dict[str, Any]: ...


def get_architecture(name: str) -> ResearchArchitecture:
    """Build the configured architecture or fail clearly.

    ``test`` is the legacy worker and is handled by the worker
    itself; asking here for it is a programming error, as is any
    unknown name (config validation should have caught it).
    """
    if name == "pipeline":
        from genealogy_agent.architectures.pipeline import PipelineArchitecture

        return PipelineArchitecture()
    if name == "tool-calling":
        from genealogy_agent.architectures.tool_calling import (
            ToolCallingArchitecture,
        )

        return ToolCallingArchitecture()
    if name == "hybrid":
        from genealogy_agent.architectures.hybrid import HybridArchitecture

        return HybridArchitecture()
    raise ArchitectureNotImplementedError(
        f"llm.architecture={name!r} has no architecture implementation; "
        "use 'tool-calling', 'pipeline', 'hybrid', or 'test' "
        "(legacy worker)"
    )
