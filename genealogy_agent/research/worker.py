"""Worker (GEN-048/050, SPEC §10.2; scoring GEN-060–063, SPEC §10.3).

One task, bounded, resumable, idempotent:

- **Bounded**: max searches/task (default 5), max LLM calls/task
  (default 10), max wall-clock/task (default 10 min) — all from
  ``research.*`` config. Exceeding a bound parks the task; it
  never hangs the daemon.
- **Resumable**: the task stays ``in_progress`` in SQLite with its
  findings written incrementally. A crash mid-task leaves a partial
  log, not a half-merged tree. The next run picks the task up and
  continues where it stopped — already-searched queries and
  already-open proposals are skipped, never duplicated.
- **Idempotent**: re-running the same job creates no duplicate
  persons, facts, or proposals. Findings are keyed by
  (hypothesis, query, adapter) in their score breakdown; proposals
  are checked against pending ones before opening.
- **Scored, then banded**: every judged result is scored by the
  configured D6 scorer (weighted / Bayesian / both — deterministic
  rules and math only; the LLM judge decides *whether* a record
  supports a hypothesis, the scorer decides *how much* that is
  worth). The confidence band drives the action: high (≥85)
  proposes — or auto-adds, but only when auto-add is explicitly
  enabled in config; medium (≥60) proposes; lead (≥40) is kept
  as a lead; discard (<40) is recorded and logged, never proposed.
  Auto-add stays OFF by default (D9/spec).
- **Privacy**: a possibly-living person is never sent to an
  adapter (Sprint 1 guard) — the task is blocked instead. The
  same guard holds at the LLM boundary (GEN-153): the worker
  judge refuses, without calling, when the hypothesis or record
  names a possibly-living relative; the duplicate judge refuses
  likewise. Refusals are recorded on the finding.

The worker judges each result with the LLM client when one is
given (versioned prompt ``v1``, Pydantic-validated
``{"supports", "contradicts", "reason"}`` — GEN-160; prompt
version + model are recorded with each judged finding). Without
a judge, results are recorded as leads and nothing is proposed.
Searches are structured :class:`SearchQuery` objects (GEN-154).
Adapters come from the registry (GEN-084): every enabled provider
in ``sources.*`` config, local files first. Tests inject adapters
explicitly; the mock is never on by default.

D7 architectures: ``llm.architecture: hybrid`` is the shipped
default (owner chose it directly 2026-12-08, Sprint 8 — not
from harness evidence); ``llm.architecture: test`` is this
legacy worker, unchanged and still selectable. ``tool-calling`` / ``pipeline`` /
``hybrid`` dispatch each task behind the shared architecture
seam (skills file + guarded tools, Sprint 7a/7b); an unknown
name fails clearly rather than silently falling back.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, StrictBool

from genealogy_agent.architectures.base import (
    ArchitectureContext,
    ArchitectureNotImplementedError,
    TaskBudget,
    get_architecture,
)
from genealogy_agent.architectures.skills import LoadedSkill, load_skill
from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import LLMClient, llm_model_name
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.research import hypotheses as hypotheses_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    AdapterBlockedError,
    AdapterError,
    SearchAdapter,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.cache import (
    RateLimiter,
    SearchCacheStore,
    call_with_backoff,
    result_from_dict,
)
from genealogy_agent.research.planner import (
    park_note,
    plan_tasks,
    reprioritise,
)
from genealogy_agent.research.scoring import (
    derive_factors,
    score_for_config,
)
from genealogy_agent.research.variants import (
    generate_variants,
    variants_log_line,
)
from genealogy_agent.tools.registry import ToolContext, ToolRegistry
from genealogy_agent.tree import privacy as privacy_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import (
    Finding,
    Hypothesis,
    Person,
    ResearchTask,
)
from genealogy_agent.tree.schemas import ClaimCreate, FindingCreate, FindingOutcome
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "WORKER_JUDGE_PROMPT_VERSION",
    "Worker",
    "WorkerJudgeVerdict",
    "build_worker_judge_prompt",
]

logger = logging.getLogger(__name__)

NEXT_TRY_DAYS = 90

# Versioned worker-judge prompt (GEN-160 / GEN-091), like the
# duplicate judge's v1. Bump on any wording change; the version
# and model are recorded with each judged finding.
WORKER_JUDGE_PROMPT_VERSION = "v1"


class WorkerJudgeVerdict(BaseModel):
    """The worker judge's answer, Pydantic-validated (GEN-160).

    Extra keys are ignored, deliberately: models like to add a
    ``confidence`` number, and it must never be used — the score
    comes from the deterministic D6 scorer, never the LLM.
    """

    model_config = ConfigDict(extra="ignore")

    # StrictBool: "yes"/1 from a sloppy model is a judge failure
    # (recorded as a lead), never silently coerced to True.
    supports: StrictBool
    contradicts: StrictBool
    reason: str = ""


def build_worker_judge_prompt(hypothesis_statement: str, result: SearchResult) -> str:
    """The versioned worker-judge prompt (GEN-160, prompt v1)."""
    return (
        f"Hypothesis: {hypothesis_statement}\n"
        f"Record: {result.title} — {result.snippet}\n"
        "Does this record support the hypothesis, contradict it, "
        "or neither? Reply as JSON: "
        '{"supports": bool, "contradicts": bool, "reason": "..."}'
    )


@dataclass(frozen=True)
class _JudgeOutcome:
    """One judge decision plus its audit metadata (GEN-153/160)."""

    verdict: str  # supports | contradicts | neither
    note: str
    prompt_version: str | None = None
    model: str = ""
    refused: bool = False

    def breakdown(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "prompt_version": self.prompt_version,
            "model": self.model,
            "refused": self.refused,
        }


def _finding_breakdown(finding: Any) -> dict[str, Any]:
    try:
        data = json.loads(finding.score_breakdown_json or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


class _WorkerTaskServices:
    """TaskServices (D7 seam) backed by the worker's own helpers.

    Parking, finishing, finding rows, and query construction stay
    in one place so every architecture reports identically.
    """

    def __init__(self, worker: Worker) -> None:
        self._worker = worker

    def park(
        self, task: ResearchTask, reason: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        return self._worker._park(task, reason, state)

    def finish(self, task: ResearchTask, state: dict[str, Any]) -> None:
        self._worker._finish_task(task, state)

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
    ) -> Finding:
        return cast(Finding, self._worker._write_finding(
            self._worker.store, hypothesis, adapter, query, date_range,
            outcome=outcome, summary=summary, confidence=confidence,
            score_breakdown=score_breakdown, evidence_id=evidence_id,
        ))

    def build_queries(
        self,
        task: ResearchTask,
        hypothesis: Hypothesis,
        person: Person | None,
        variants: list[Any],
    ) -> list[SearchQuery]:
        return self._worker._build_queries(task, hypothesis, person, variants)

    def already_searched(
        self, hypothesis_id: str, query: str, adapter: str
    ) -> bool:
        return self._worker._already_searched(hypothesis_id, query, adapter)

    def relative_persons(self, person: Person | None) -> list[Person]:
        return cast(list[Person], self._worker._relative_persons(person))

    def is_possibly_living(self, person: Person) -> bool:
        return self._worker._is_possibly_living(person)


class Worker:
    """Runs queued research tasks, one at a time, within bounds."""

    def __init__(
        self,
        store: TreeStore,
        config: AppConfig,
        *,
        adapters: list[SearchAdapter] | None = None,
        llm_client: LLMClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        actor: str = "worker",
        skill_path: str | Path | None = None,
    ) -> None:
        self.store = store
        self.config = config
        if adapters is None:
            # Registry-built from sources.* config (GEN-084):
            # enabled providers only, local files first.
            from genealogy_agent.research.registry import build_adapters

            adapters = build_adapters(config, store)
        self.adapters = adapters
        self.llm_client = llm_client
        self.clock = clock
        self.sleep = sleep
        self.actor = actor
        self.cache = SearchCacheStore(store)
        self.rate_limiter = RateLimiter(
            config.research.rate_limit_seconds,
            monotonic=clock,
            sleep=sleep,
            # Shared cross-process pacing (Sprint 6): daemon and
            # manual runs reserve slots in the same SQLite table.
            store=store,
        )
        self._blocked_adapters: set[str] = set()
        # In-task search memo, keyed ignoring date_range: the
        # hypotheses of one task are alternative framings of the
        # same fact, so re-asking a provider the same names/place
        # with a different range must not burn the search bound.
        # The persistent cache key stays range-exact (Sprint 5a),
        # so a later task with a different range re-queries.
        self._task_memo: dict[str, list[SearchResult]] = {}
        # D7 architecture selection: validate now so an unknown
        # architecture fails clearly at runner start, not mid-task.
        # The skills file loads only for the D7 architectures, so
        # the legacy default never depends on it.
        self.architecture_name = config.llm.architecture
        self.skill: LoadedSkill | None = None
        if self.architecture_name != "test":
            get_architecture(self.architecture_name)
            self.skill = load_skill(skill_path)

    def close(self) -> None:
        """Close adapter HTTP clients, if any."""
        for adapter in self.adapters:
            close = getattr(adapter, "close", None)
            if callable(close):
                close()

    # -- entry points ----------------------------------------------------

    def run_once(
        self,
        *,
        max_tasks: int = 1,
        task_id: str | None = None,
        deadline_monotonic: float | None = None,
    ) -> dict[str, Any]:
        """Work up to ``max_tasks`` tasks from the queue.

        Scans for gaps, re-opens parked tasks that are back within
        the evidence-distance limit, plans with the configured
        strategy, and works the top tasks. In-progress tasks from an
        interrupted run are resumed first. ``task_id`` works that
        one task (GEN-102 ``run-once --task``); a task already
        done/parked/blocked is reported skipped, never re-worked.
        ``deadline_monotonic`` is the sprint wall-clock cap
        (GEN-101): no new task starts after it.
        """
        logger.info(
            "sprint: scanning for gaps, then planning "
            "(max_tasks=%d%s)",
            max_tasks, f", task={task_id}" if task_id else "",
        )
        scanned = queue_module.scan_gaps(
            self.store, config=self.config, actor=self.actor
        )
        reopened = reprioritise(self.store, self.config)
        if reopened:
            logger.info(
                "sprint: re-opened %d parked task(s) back in range",
                len(reopened),
            )
        tasks = [
            t
            for t in self.store.list_research_tasks(status="open")
        ] + [
            t
            for t in self.store.list_research_tasks(status="in_progress")
        ]
        plan = plan_tasks(self.store, tasks, self.config, actor=self.actor)
        # Resume interrupted work before starting anything new.
        ordered = sorted(
            plan.ordered,
            key=lambda item: 0 if item.task.status == "in_progress" else 1,
        )
        summary: dict[str, Any] = {
            "scanned": scanned,
            "tasks_attempted": 0,
            "tasks_done": 0,
            "tasks_parked": 0,
            "tasks_blocked": 0,
            "findings": 0,
            "proposals": 0,
            "auto_added": 0,
            "errors": 0,
            "task_results": [],
            "next_tasks": [],
            "deadline_reached": False,
        }
        if task_id is not None:
            target = self.store.get_research_task(task_id)
            if target is None:
                summary["errors"] += 1
                summary["task_results"].append(
                    {"task_id": task_id, "status": "not_found",
                     "error": f"no such research task: {task_id}"}
                )
                return summary
            ordered = [item for item in ordered if item.task.id == task_id]
            if not ordered:
                # Done/parked/blocked tasks are not in the plan;
                # run_task reports them skipped without touching.
                result = self.run_task(target)
                summary["task_results"].append(result)
                return summary
            max_tasks = 1
        worked_ids: set[str] = set()
        for scored in ordered[:max_tasks]:
            if (
                deadline_monotonic is not None
                and self.clock() >= deadline_monotonic
            ):
                summary["deadline_reached"] = True
                break
            logger.info(
                "sprint: working task %s (%s) %d/%d",
                scored.task.id, scored.task.type,
                len(worked_ids) + 1, min(max_tasks, len(ordered)),
            )
            result = self.run_task(scored.task)
            logger.info(
                "sprint: task %s -> %s (findings %s, proposals %s)",
                scored.task.id, result.get("status"),
                result.get("findings", 0), result.get("proposals", 0),
            )
            worked_ids.add(scored.task.id)
            summary["task_results"].append(result)
            summary["tasks_attempted"] += 1
            summary["findings"] += result.get("findings", 0)
            summary["proposals"] += result.get("proposals", 0)
            summary["auto_added"] += result.get("auto_added", 0)
            if result.get("status") == "done":
                summary["tasks_done"] += 1
            elif result.get("status") == "parked":
                summary["tasks_parked"] += 1
            elif result.get("status") == "blocked":
                summary["tasks_blocked"] += 1
            if result.get("error"):
                summary["errors"] += 1
        summary["next_tasks"] = [
            {
                "task_id": item.task.id,
                "type": item.task.type,
                "person_id": item.task.person_id,
                "status": item.task.status,
                "priority": item.task.priority,
                "due_note": item.task.due_note,
            }
            for item in ordered
            if item.task.id not in worked_ids
        ][:10]
        return summary

    def run_task(self, task: ResearchTask) -> dict[str, Any]:
        """Work one task within its bounds. Returns a result summary."""
        store = self.store
        self._task_memo = {}
        task = store.get_research_task(task.id) or task
        if task.status in ("done", "parked", "blocked"):
            return {"task_id": task.id, "status": task.status, "skipped": True}
        person = (
            store.get_person(task.person_id) if task.person_id else None
        )
        if person is not None:
            claims = store.list_claims(
                subject_id=person.id, subject_kind="person"
            )
            try:
                privacy_module.assert_safe_for_adapter(
                    person, claims,
                    cutoff_years=self.config.privacy.living_cutoff_years,
                    include_living=self.config.privacy.include_living,
                )
            except privacy_module.PrivacyError as exc:
                queue_module.set_task_status(
                    store, task.id, "blocked", actor=self.actor,
                    reason=str(exc),
                )
                store.update_research_task(
                    task.id, due_note=f"{task.due_note} [blocked: {exc}]".strip()
                )
                logger.warning("task %s blocked: %s", task.id, exc)
                return {
                    "task_id": task.id, "status": "blocked",
                    "reason": str(exc),
                }
        store.set_task_status(task.id, "in_progress", actor=self.actor)
        store.update_research_task(task.id, attempts=task.attempts + 1)
        research = self.config.research
        deadline = self.clock() + research.max_task_minutes * 60.0
        state: dict[str, Any] = {
            "task_id": task.id,
            "status": "in_progress",
            "searches": 0,
            "llm_calls": 0,
            "findings": 0,
            "proposals": 0,
            "auto_added": 0,
        }
        try:
            if self.architecture_name != "test":
                return self._run_architecture_task(task, deadline)
            if task.type == "duplicate_review":
                return self._work_duplicate_task(task, deadline, state)
            # Hypotheses are logged BEFORE any searching (GEN-041).
            hypotheses = hypotheses_module.generate_hypotheses(
                store, task.id, actor=self.actor
            )
            if not hypotheses:
                # Every hypothesis for this task is already resolved
                # (supported / contradicted / inconclusive): there is
                # nothing left to test. Park it with a "next try"
                # note instead of re-searching it (GEN-050).
                name = (
                    person_display_name(person)
                    if person is not None
                    else task.id
                )
                next_try = (
                    date.today() + timedelta(days=NEXT_TRY_DAYS)
                ).isoformat()
                return self._park(
                    task,
                    f"all hypotheses resolved with no support; next try "
                    f"when a new source for {name} appears or after {next_try}",
                    state,
                    next_retry_at=datetime.combine(
                        date.today() + timedelta(days=NEXT_TRY_DAYS),
                        datetime.min.time(), tzinfo=UTC,
                    ),
                )
            for hypothesis in hypotheses:
                if hypothesis.status == "contradicted":
                    logger.info(
                        "task %s: skipping contradicted hypothesis %s",
                        task.id, hypothesis.id,
                    )
                    continue
                parked = self._work_hypothesis(
                    task, hypothesis, person, deadline, state
                )
                if parked is not None:
                    return parked
            self._finish_task(task, state)
            return state
        except ArchitectureNotImplementedError:
            raise
        except Exception as exc:  # crash mid-task: leave it resumable
            logger.exception("task %s crashed: %s", task.id, exc)
            state["error"] = str(exc)
            return state

    def _run_architecture_task(
        self, task: ResearchTask, deadline: float
    ) -> dict[str, Any]:
        """Dispatch one task to the configured D7 architecture."""
        assert self.skill is not None  # loaded in __init__ for D7
        research = self.config.research
        budget = TaskBudget(
            max_searches=research.max_searches_per_task,
            max_llm_calls=research.max_llm_calls_per_task,
            deadline=deadline,
            clock=self.clock,
            max_task_minutes=research.max_task_minutes,
        )
        tools = ToolRegistry(ToolContext(
            store=self.store,
            config=self.config,
            adapters=self.adapters,
            llm_client=self.llm_client,
            budget=budget,
            skill=self.skill,
            actor=self.actor,
            clock=self.clock,
            sleep=self.sleep,
            cache=self.cache,
            rate_limiter=self.rate_limiter,
            blocked_adapters=self._blocked_adapters,
            architecture=self.architecture_name,
        ))
        context = ArchitectureContext(
            store=self.store,
            config=self.config,
            adapters=self.adapters,
            llm_client=self.llm_client,
            actor=self.actor,
            clock=self.clock,
            sleep=self.sleep,
            skill=self.skill,
            budget=budget,
            tools=tools,
            services=_WorkerTaskServices(self),
            architecture=self.architecture_name,
        )
        return get_architecture(self.architecture_name).run_task(
            task, context
        )

    # -- one hypothesis ---------------------------------------------------

    def _park(
        self,
        task: ResearchTask,
        reason: str,
        state: dict[str, Any],
        *,
        next_retry_at: datetime | None = None,
    ) -> dict[str, Any]:
        store = self.store
        store.update_research_task(
            task.id, due_note=park_note(task.due_note, reason)
        )
        store.set_task_status(
            task.id, "parked", actor=self.actor,
            reason=reason, next_retry_at=next_retry_at,
        )
        state["status"] = "parked"
        state["park_reason"] = reason
        logger.info("task %s parked: %s", task.id, reason)
        return state

    def _check_bounds(
        self,
        task: ResearchTask,
        deadline: float,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        research = self.config.research
        if state["searches"] >= research.max_searches_per_task:
            return self._park(
                task,
                f"search bound reached ({research.max_searches_per_task})",
                state,
            )
        if state["llm_calls"] >= research.max_llm_calls_per_task:
            return self._park(
                task,
                f"LLM-call bound reached ({research.max_llm_calls_per_task})",
                state,
            )
        if self.clock() > deadline:
            return self._park(
                task,
                f"wall-clock bound reached ({research.max_task_minutes} min)",
                state,
            )
        return None

    def _work_hypothesis(
        self,
        task: ResearchTask,
        hypothesis: Any,
        person: Any,
        deadline: float,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        """One search round for one hypothesis. Returns a park summary, or None."""
        store = self.store
        research = self.config.research
        if hypothesis.attempts >= research.max_attempts_per_hypothesis:
            name = (
                person_display_name(person) if person is not None else task.id
            )
            next_try = (date.today() + timedelta(days=NEXT_TRY_DAYS)).isoformat()
            return self._park(
                task,
                f"hypothesis {hypothesis.id!r} reached "
                f"{research.max_attempts_per_hypothesis} attempts with no new "
                f"information; next try when a new source for {name} appears "
                f"or after {next_try}",
                state,
                next_retry_at=datetime.combine(
                    date.today() + timedelta(days=NEXT_TRY_DAYS),
                    datetime.min.time(), tzinfo=UTC,
                ),
            )
        store.bump_hypothesis_attempts(hypothesis.id, actor=self.actor)
        variants = (
            generate_variants(
                store, person.id,
                max_variants=research.max_variants_per_task,
            )
            if person is not None
            else []
        )
        logger.info(
            "task %s hypothesis %s: %s",
            task.id, hypothesis.id, variants_log_line(variants),
        )
        queries = self._build_queries(task, hypothesis, person, variants)
        for query in queries:
            parked = self._check_bounds(task, deadline, state)
            if parked is not None:
                return parked
            result = self._search_once(
                task, hypothesis, person, query, deadline, state
            )
            if result is not None:  # a park summary
                return result
        fresh = store.get_hypothesis(hypothesis.id)
        if fresh is not None and fresh.status == "open":
            findings = store.list_findings(hypothesis.id)
            if any(f.outcome in ("propose", "auto_add") for f in findings):
                hypotheses_module.mark_hypothesis(
                    store, hypothesis.id, "supported", actor=self.actor
                )
            elif any(f.outcome == "disproven" for f in findings):
                hypotheses_module.mark_hypothesis(
                    store, hypothesis.id, "contradicted", actor=self.actor
                )
            elif findings:
                hypotheses_module.mark_hypothesis(
                    store, hypothesis.id, "inconclusive", actor=self.actor
                )
        return None

    def _relative_persons(self, person: Any) -> list[Any]:
        """Family members of ``person`` (for guards and queries)."""
        relatives: list[Any] = []
        if person is None:
            return relatives
        for membership in self.store.list_person_families(person.id):
            for other in self.store.list_family_members(membership.family_id):
                if other.person_id == person.id:
                    continue
                relative = self.store.get_person(other.person_id)
                if relative is not None and relative.id not in {
                    r.id for r in relatives
                }:
                    relatives.append(relative)
        return relatives

    def _parent_names(self, person: Any) -> tuple[str, str]:
        """(father, mother) display names for labelled search (GEN-163).

        Parents are the spouses in a family where the person is a
        child, split by recorded sex. Possibly-living parents are
        never named to an adapter (GEN-153), exactly like the
        unlabelled relatives list.
        """
        father = ""
        mother = ""
        if person is None:
            return father, mother
        for membership in self.store.list_person_families(person.id):
            if membership.role != "child":
                continue
            for other in self.store.list_family_members(membership.family_id):
                if other.role != "spouse" or other.person_id == person.id:
                    continue
                parent = self.store.get_person(other.person_id)
                if parent is None or self._is_possibly_living(parent):
                    continue
                if parent.sex == "M" and not father:
                    father = person_display_name(parent)
                elif parent.sex == "F" and not mother:
                    mother = person_display_name(parent)
        return father, mother

    def _is_possibly_living(self, person: Any) -> bool:
        """Guard decision, not just classification (Sprint 9).

        With ``privacy.include_living`` on (config default) no
        person is treated as private, so relatives may be named
        to adapters/LLM and living subjects may be researched.
        """
        if self.config.privacy.include_living:
            return False
        claims = self.store.list_claims(
            subject_id=person.id, subject_kind="person"
        )
        return privacy_module.is_possibly_living(
            person, claims,
            cutoff_years=self.config.privacy.living_cutoff_years,
        )

    def _build_queries(
        self,
        task: ResearchTask,
        hypothesis: Any,
        person: Any,
        variants: list[Any],
    ) -> list[SearchQuery]:
        """Structured queries for one hypothesis (GEN-154).

        One query per name variant. Relatives are filtered to the
        not-possibly-living (GEN-153: an adapter never receives
        living-person data), and keywords carry event terms only,
        never hypothesis text.
        """
        date_range = self._date_range_from(hypothesis.statement)
        event_type = ""
        note = task.due_note or ""
        if note.startswith("missing "):
            event_type = note[len("missing ") :].split()[0]
        elif note.startswith("unsourced ") and note.endswith(" claim"):
            event_type = note[len("unsourced ") : -len(" claim")]
        relatives = self._relative_persons(person)
        safe_relatives = tuple(
            person_display_name(r)
            for r in relatives
            if not self._is_possibly_living(r)
        )
        father_name, mother_name = self._parent_names(person)
        # Keywords are event terms only — never the hypothesis
        # statement, which could name a living relative (GEN-153)
        # and would make every hypothesis a distinct cache key.
        keywords = (f"{event_type} record",) if event_type else ()
        place = ""
        if person is not None:
            for claim in self.store.list_claims(
                subject_id=person.id, subject_kind="person"
            ):
                if claim.place_raw:
                    place = claim.place_raw
                    break
        names = (person_display_name(person),) if person is not None else ()
        variant_values = [v.value for v in variants] or [""]
        return [
            SearchQuery(
                names=names,
                variants=(value,) if value else (),
                date_range=date_range,
                place=place,
                event_type=event_type,
                relatives=safe_relatives,
                keywords=keywords,
                father_name=father_name,
                mother_name=mother_name,
            )
            for value in variant_values
        ]

    def _search_once(
        self,
        task: ResearchTask,
        hypothesis: Any,
        person: Any,
        query: SearchQuery,
        deadline: float,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        """One query against every usable adapter. Returns a park summary, or None."""
        store = self.store
        date_range = query.date_range
        query_text = query.primary_text or hypothesis.statement
        for adapter in self.adapters:
            if adapter.name in self._blocked_adapters:
                continue
            if self._already_searched(hypothesis.id, query_text, adapter.name):
                continue
            parked = self._check_bounds(task, deadline, state)
            if parked is not None:
                return parked
            try:
                results, from_cache = self._cached_search(adapter, query)
            except AdapterBlockedError as exc:
                logger.warning("adapter %s blocked: %s", adapter.name, exc)
                self._blocked_adapters.add(adapter.name)
                continue
            except AdapterError as exc:
                # A provider that errors non-retryably (403, bad
                # shape, ...) is logged and skipped for the rest of
                # the run (GEN-084) — one broken source must not
                # crash research on the others.
                logger.warning(
                    "adapter %s error, skipping for this run: %s",
                    adapter.name, exc,
                )
                self._blocked_adapters.add(adapter.name)
                continue
            if not from_cache:
                state["searches"] += 1
            if not results:
                self._write_finding(
                    store, hypothesis, adapter.name, query_text, date_range,
                    outcome="no_result",
                    summary=f"[{adapter.name}] {query_text} ({date_range}): no result",
                    confidence=0,
                )
                state["findings"] += 1
                continue
            for result in results:
                judged = self._judge(person, hypothesis, result, state)
                if judged is None:  # LLM bound hit while judging
                    parked = self._check_bounds(task, deadline, state)
                    if parked is not None:
                        return parked
                    continue
                verdict, note = judged.verdict, judged.note
                scored = self._score_result(
                    task, hypothesis, person, adapter.name, result
                )
                outcome = self._decide_outcome(
                    verdict,
                    scored.band,
                    auto_add_enabled=self.config.research.auto_add_enabled,
                )
                finding = self._write_finding(
                    store, hypothesis, adapter.name, query_text, date_range,
                    outcome=outcome,
                    evidence_id=result.evidence_id or None,
                    summary=(
                        f"[{adapter.name}] {query_text} ({date_range}): "
                        f"{result.title} — {note} "
                        f"(score {scored.score}, band {scored.band})"
                    ),
                    confidence=scored.score,
                    score_breakdown={
                        "scoring": scored.breakdown,
                        "judge": judged.breakdown(),
                    },
                )
                state["findings"] += 1
                if outcome == "discarded":
                    logger.info(
                        "task %s: discarded low-scoring finding %s "
                        "(score %d, band %s)",
                        task.id, finding.id, scored.score, scored.band,
                    )
                elif outcome == "propose":
                    self._maybe_propose(
                        task, hypothesis, finding, result, state,
                        confidence=scored.score,
                    )
                elif outcome == "auto_add":
                    self._maybe_auto_add(
                        task, hypothesis, finding, result, state,
                        confidence=scored.score,
                    )
        return None

    # -- duplicate tasks (GEN-070–073) -----------------------------------------

    def _work_duplicate_task(
        self,
        task: ResearchTask,
        deadline: float,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        """Work one ``duplicate_review`` task (GEN-073).

        The pair comes from the task's due note (``duplicate <id>
        (score N)``, written by the gap scan). The pair is re-scored
        from the live tree, judged when the configured method and an
        LLM client allow it, and then:

        - judge says ``different`` → finding ``disproven``, no
          proposal, task done. The two people stay separate.
        - score ≥ merge threshold **and** auto-add explicitly
          enabled → the merge is applied directly (the Sprint 4b
          auto-add rule, mirrored here), finding ``auto_add``.
        - otherwise → a ``merge_persons`` proposal for human review,
          finding ``propose``.

        Nothing is ever auto-merged below the merge threshold, and
        a pair a human already rejected or marked ``keep_separate``
        is never proposed again.
        """
        store = self.store
        person_a = (
            store.get_person(task.person_id) if task.person_id else None
        )
        person_b_id = duplicates_module.parse_duplicate_note(task.due_note)
        person_b = (
            store.get_person(person_b_id) if person_b_id else None
        )
        if (
            person_a is None
            or person_b is None
            or person_a.id == person_b.id
        ):
            # One side is gone (already merged, or deleted), or the
            # merge re-pointed this task at the surviving person so
            # both sides now resolve to them: the pair is resolved;
            # there is nothing left to work.
            store.set_task_status(task.id, "done", actor=self.actor)
            state["status"] = "done"
            logger.info(
                "task %s: duplicate pair already resolved", task.id
            )
            return state
        try:
            privacy_module.assert_safe_for_adapter(
                person_b,
                store.list_claims(subject_id=person_b.id, subject_kind="person"),
                cutoff_years=self.config.privacy.living_cutoff_years,
                include_living=self.config.privacy.include_living,
            )
        except privacy_module.PrivacyError as exc:
            queue_module.set_task_status(
                store, task.id, "blocked", actor=self.actor,
                reason=str(exc),
            )
            store.update_research_task(
                task.id, due_note=f"{task.due_note} [blocked: {exc}]".strip()
            )
            logger.warning("task %s blocked: %s", task.id, exc)
            return {"task_id": task.id, "status": "blocked", "reason": str(exc)}
        pair = duplicates_module.score_pair(
            store, person_a.id, person_b.id,
            birth_year_window=self.config.duplicates.birth_year_window,
        )
        hypotheses = hypotheses_module.generate_hypotheses(
            store, task.id, actor=self.actor
        )
        if not hypotheses:
            # Every hypothesis for this task is already resolved.
            store.set_task_status(task.id, "done", actor=self.actor)
            state["status"] = "done"
            return state
        hypothesis = next(
            (h for h in hypotheses if "same person" in h.statement),
            hypotheses[0],
        )
        duplicates_cfg = self.config.duplicates
        if (
            duplicates_cfg.method in ("llm", "both")
            and self.llm_client is not None
        ):
            parked = self._check_bounds(task, deadline, state)
            if parked is not None:
                return parked
            # GEN-153: a refused judge makes no LLM call, so it
            # must not consume the LLM bound either.
            refusal = duplicates_module.judge_refusal_reason(
                store, pair,
                cutoff_years=self.config.privacy.living_cutoff_years,
                include_living=self.config.privacy.include_living,
            )
            if not refusal:
                state["llm_calls"] += 1
            pair = duplicates_module.judge_pair(
                store, pair, self.llm_client,
                cutoff_years=self.config.privacy.living_cutoff_years,
                include_living=self.config.privacy.include_living,
            )
        name_a = person_display_name(person_a)
        name_b = person_display_name(person_b)
        if pair.judge_refused:
            judge_note = f"judge: refused ({pair.llm_justification})"
        elif pair.llm_verdict is not None:
            judge_note = (
                f"judge: {pair.llm_verdict} ({pair.llm_justification})"
            )
        else:
            judge_note = "judge: not run"
        summary = (
            f"Duplicate: {name_a} vs {name_b} — fuzzy score "
            f"{pair.score} ({pair.method}); {judge_note}"
        )
        breakdown: dict[str, Any] = {"duplicates": pair.to_dict()}
        if pair.llm_verdict == "different":
            self._write_finding(
                store, hypothesis, "duplicates", task.due_note, "",
                outcome="disproven", summary=summary,
                confidence=pair.score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            hypotheses_module.mark_hypothesis(
                store, hypothesis.id, "contradicted", actor=self.actor
            )
            store.set_task_status(task.id, "done", actor=self.actor)
            state["status"] = "done"
            logger.info(
                "task %s: %s vs %s are different people; no proposal",
                task.id, name_a, name_b,
            )
            return state
        keep_id, remove_id = duplicates_module.choose_keep_remove(
            store, person_a.id, person_b.id
        )
        change = {
            "action": "merge_persons",
            "keep_person_id": keep_id,
            "remove_person_id": remove_id,
        }
        if review_module.is_change_rejected(store, change) is not None:
            # A human already rejected this merge: record the check
            # and close the task without re-proposing (FR-V3).
            self._write_finding(
                store, hypothesis, "duplicates", task.due_note, "",
                outcome="lead",
                summary=summary + "; merge already rejected by a human",
                confidence=pair.score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            store.set_task_status(task.id, "done", actor=self.actor)
            state["status"] = "done"
            return state
        if (
            pair.score >= duplicates_cfg.merge_threshold
            and self.config.research.auto_add_enabled
        ):
            self._write_finding(
                store, hypothesis, "duplicates", task.due_note, "",
                outcome="auto_add", summary=summary,
                confidence=pair.score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            store.merge_persons(keep_id, remove_id, actor=self.actor)
            # A pending proposal for this same merge (opened by an
            # earlier run with auto-add off) is now redundant: the
            # merge is done. Close it as approved by the worker so
            # the queue never shows a proposal for a merged person.
            pending = review_module.find_proposal_with_change(
                store, change, status="pending"
            )
            if pending is not None:
                store.review_proposal(
                    pending.id,
                    "approved",
                    reviewed_by="worker",
                    review_note=(
                        f"auto-merged by the worker (score {pair.score}); "
                        "proposal closed as redundant"
                    ),
                    actor=self.actor,
                )
            state["auto_added"] += 1
            logger.info(
                "task %s: auto-merged %s into %s (score %d)",
                task.id, name_b, name_a, pair.score,
            )
        else:
            finding = self._write_finding(
                store, hypothesis, "duplicates", task.due_note, "",
                outcome="propose", summary=summary,
                confidence=pair.score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            if review_module.find_proposal_with_change(
                store, change, status="pending"
            ) is None:
                try:
                    review_module.propose_change(
                        store, change, finding_id=finding.id, actor=self.actor
                    )
                except ValueError as exc:
                    logger.info("not re-proposing: %s", exc)
                    store.set_task_status(task.id, "done", actor=self.actor)
                    state["status"] = "done"
                    return state
                state["proposals"] += 1
        hypotheses_module.mark_hypothesis(
            store, hypothesis.id, "supported", actor=self.actor
        )
        store.set_task_status(task.id, "done", actor=self.actor)
        state["status"] = "done"
        return state

    # -- scoring (GEN-060–063) ----------------------------------------------

    def _score_context(self, task: ResearchTask, person: Any) -> dict[str, Any]:
        """Names and places the scorer may corroborate against."""
        store = self.store
        relative_names: list[str] = []
        known_places: list[str] = []
        if person is not None:
            for membership in store.list_person_families(person.id):
                for other in store.list_family_members(membership.family_id):
                    if other.person_id == person.id:
                        continue
                    relative = store.get_person(other.person_id)
                    if relative is not None:
                        relative_names.append(person_display_name(relative))
                        for claim in store.list_claims(
                            subject_id=relative.id, subject_kind="person"
                        ):
                            if claim.place_raw:
                                known_places.append(claim.place_raw)
            for claim in store.list_claims(
                subject_id=person.id, subject_kind="person"
            ):
                if claim.place_raw:
                    known_places.append(claim.place_raw)
        return {
            "person_name": person_display_name(person) if person is not None else "",
            "relative_names": relative_names,
            "known_places": known_places,
        }

    def _independent_sources(self, hypothesis_id: str, adapter: str) -> int:
        """Distinct adapters that already supported this hypothesis, + this one."""
        supporting = {
            _finding_breakdown(f).get("adapter")
            for f in self.store.list_findings(hypothesis_id)
            if f.outcome in ("propose", "auto_add", "lead")
        }
        supporting.add(adapter)
        return len([name for name in supporting if name])

    def _score_result(
        self,
        task: ResearchTask,
        hypothesis: Any,
        person: Any,
        adapter: str,
        result: SearchResult,
    ) -> Any:
        """Score one result with the configured D6 method (GEN-060–062)."""
        context = self._score_context(task, person)
        factors = derive_factors(
            result,
            hypothesis_statement=hypothesis.statement,
            person_name=context["person_name"],
            relative_names=context["relative_names"],
            known_places=context["known_places"],
            independent_sources=self._independent_sources(hypothesis.id, adapter),
        )
        return score_for_config(factors, self.config)

    @staticmethod
    def _decide_outcome(
        verdict: str, band: str, *, auto_add_enabled: bool = False
    ) -> str:
        """Finding outcome from the judge's verdict + the score band (GEN-063).

        A contradicting record is always disproven, whatever its
        score. A supporting record auto-adds at high band only when
        auto-add is explicitly enabled (OFF by default), otherwise
        proposes at medium/high, stays a lead at lead, and is
        discarded below the lead threshold. Anything the judge
        neither supports nor refutes is a lead.
        """
        if verdict == "contradicts":
            return "disproven"
        if verdict != "supports":
            return "lead"
        if band == "high" and auto_add_enabled:
            return "auto_add"
        if band in ("high", "medium"):
            return "propose"
        if band == "lead":
            return "lead"
        return "discarded"

    # -- searching helpers -------------------------------------------------

    def _cached_search(
        self, adapter: SearchAdapter, query: SearchQuery
    ) -> tuple[list[SearchResult], bool]:
        """Search via the cache. Returns ``(results, from_cache)``.

        Only a real adapter call consumes the per-task search
        budget; a cache hit is free (GEN-049). The rate limiter
        honours the larger of the configured interval and the
        adapter's own ``rate_limit_seconds()`` (GEN-154).
        """
        memo_key = "|".join([
            adapter.name,
            ",".join(query.names),
            ",".join(query.variants),
            query.place,
            query.event_type,
            ",".join(query.relatives),
            ",".join(query.keywords),
            query.father_name,
            query.mother_name,
        ])
        if memo_key in self._task_memo:
            return list(self._task_memo[memo_key]), True
        cached = self.cache.lookup(
            query, adapter.name,
            ttl_days=getattr(adapter, "cache_ttl_days", 0) or 0,
        )
        if cached is not None:
            logger.info("cache hit: %s / %s", adapter.name, query.primary_text)
            results = [result_from_dict(item) for item in cached]
            self._task_memo[memo_key] = results
            return results, True
        def _paced_search() -> list[SearchResult]:
            # Acquire per attempt (Sprint 6): a 429/5xx retry is
            # still a provider call and must take a shared slot.
            self.rate_limiter.acquire(
                adapter.name,
                min_interval_seconds=adapter.rate_limit_seconds(),
            )
            return adapter.search(query)

        results = call_with_backoff(
            adapter.name,
            _paced_search,
            sleep=self.sleep,
        )
        self.cache.record(query, adapter.name, results)
        self._task_memo[memo_key] = results
        return results, False

    def _already_searched(
        self, hypothesis_id: str, query: str, adapter: str
    ) -> bool:
        """True when this (hypothesis, query, adapter) already has a finding."""
        for finding in self.store.list_findings(hypothesis_id):
            breakdown = _finding_breakdown(finding)
            if (
                breakdown.get("query") == query
                and breakdown.get("adapter") == adapter
            ):
                return True
        return False

    def _date_range_from(self, statement: str) -> str:
        # Same 1600s–2099 pattern as scoring._years_in: the old
        # ``1[678]`` pattern silently missed every 19xx year.
        years: list[str] = re.findall(r"\b((?:1[6789]|20)\d{2})\b", statement)
        if len(years) >= 2:
            return f"{min(years)}–{max(years)}"
        if len(years) == 1:
            return years[0]
        return ""

    # -- judging & proposing ------------------------------------------------

    def _judge(
        self,
        person: Any,
        hypothesis: Any,
        result: SearchResult,
        state: dict[str, Any],
    ) -> _JudgeOutcome | None:
        """Ask the LLM judge whether a result supports the hypothesis.

        Versioned prompt (v1), Pydantic-validated verdict, prompt
        version + model recorded on the finding (GEN-160). Returns
        ``None`` when the LLM-call bound was hit (the caller
        re-checks bounds). Without a judge, results are leads —
        never proposals.

        Privacy at the boundary (GEN-153): if the subject or any
        relative named in the hypothesis/record is possibly
        living, the judge refuses *before* any prompt is sent —
        no LLM call, no bound consumed, refusal recorded, result
        kept as a lead. The judge's verdict is used; its
        confidence number is not — the score comes from the
        deterministic D6 scorer, never from the LLM (GEN-060–063).
        """
        if self.llm_client is None:
            return _JudgeOutcome(
                "neither", "no LLM judge configured; recorded as a lead"
            )
        # GEN-131: check ALL possibly-living persons, not only
        # relatives — obituaries name living survivors/informants
        # who may not be in the subject's family.
        named = self.store.list_persons()
        claims_by_person = {
            p.id: self.store.list_claims(subject_id=p.id, subject_kind="person")
            for p in named
        }
        variants_by_person: dict[str, list[str]] = {}
        for variant in self.store.list_all_name_variants():
            variants_by_person.setdefault(variant.person_id, []).append(
                variant.value_raw
            )
        prompt_text = (
            f"{hypothesis.statement}\n{result.title}\n{result.snippet}"
        )
        living_named = privacy_module.living_names_in_text(
            prompt_text, named, claims_by_person,
            cutoff_years=self.config.privacy.living_cutoff_years,
            variants_by_person=variants_by_person,
            include_living=self.config.privacy.include_living,
        )
        if living_named or (
            person is not None and self._is_possibly_living(person)
        ):
            logger.info(
                "worker judge refused: possibly-living person named "
                "in hypothesis/record; no LLM call made"
            )
            return _JudgeOutcome(
                "neither",
                "judge refused: possibly-living person named in the "
                "hypothesis or record; no LLM call made, recorded "
                "as a lead (GEN-153)",
                prompt_version=None,
                model="",
                refused=True,
            )
        if state["llm_calls"] >= self.config.research.max_llm_calls_per_task:
            return None
        state["llm_calls"] += 1
        prompt = build_worker_judge_prompt(hypothesis.statement, result)
        model = llm_model_name(self.llm_client)
        try:
            raw = self.llm_client.complete_json(prompt)
            judged = WorkerJudgeVerdict.model_validate(raw)
        except Exception as exc:
            logger.warning("LLM judge failed: %s", type(exc).__name__)
            return _JudgeOutcome(
                "neither",
                "judge failed (endpoint/parse error); recorded as a lead",
                prompt_version=WORKER_JUDGE_PROMPT_VERSION,
                model=model,
            )
        if judged.contradicts:
            verdict, fallback = "contradicts", "record contradicts it"
        elif judged.supports:
            verdict, fallback = "supports", "record supports it"
        else:
            verdict, fallback = (
                "neither", "record neither supports nor refutes it"
            )
        return _JudgeOutcome(
            verdict,
            judged.reason or fallback,
            prompt_version=WORKER_JUDGE_PROMPT_VERSION,
            model=model,
        )

    def _write_finding(
        self,
        store: TreeStore,
        hypothesis: Any,
        adapter: str,
        query: str,
        date_range: str,
        *,
        outcome: str,
        summary: str,
        confidence: int,
        score_breakdown: dict[str, Any] | None = None,
        evidence_id: str | None = None,
    ) -> Any:
        breakdown: dict[str, Any] = {
            "query": query,
            "adapter": adapter,
            "date_range": date_range,
        }
        breakdown.update(score_breakdown or {})
        return store.add_finding(
            FindingCreate(
                hypothesis_id=hypothesis.id,
                evidence_id=evidence_id,
                confidence=max(0, min(100, confidence)),
                outcome=cast(FindingOutcome, outcome),
                summary=summary,
                score_breakdown=breakdown,
            ),
            actor=self.actor,
        )

    def _change_for_result(
        self,
        task: ResearchTask,
        result: SearchResult,
        *,
        confidence: int,
    ) -> dict[str, Any] | None:
        """The ``add_claim`` change a supported result implies, if any.

        The typed :class:`ClaimCandidate` is the claim source
        (GEN-154); there is no untyped fields dict to sniff.
        """
        claim = result.claim
        if claim is None or not claim.claim_type or task.person_id is None:
            return None
        change: dict[str, Any] = {
            "action": "add_claim",
            "claim": {
                "subject_id": task.person_id,
                "subject_kind": "person",
                "claim_type": claim.claim_type,
                "value_raw": claim.value_raw,
                "date_raw": claim.date_raw,
                "place_raw": claim.place_raw,
                "status": "proposed",
                "confidence": confidence,
            },
        }
        # The citation travels with the proposal so approval lands
        # the fact cited (Sprint 5a), including the exact vault
        # evidence for local documents (GEN-081).
        if result.source or result.title or result.evidence_id:
            change["citation"] = {
                "source_title": result.source or result.title,
                "source_type": result.source_type or "unknown",
                "repository": "",
                "url_or_path": result.url,
                "external_id": result.external_id,
                "source_id": result.source_id,
                "evidence_id": result.evidence_id,
                "page": "",
                "quote": result.snippet[:500],
                "notes": result.relevance_note,
            }
        return change

    def _claim_already_approved(
        self, task: ResearchTask, change: dict[str, Any]
    ) -> bool:
        """True when this exact claim is already an approved claim."""
        claim = change.get("claim") or {}
        for existing in self.store.list_claims(
            subject_id=str(claim.get("subject_id", "")),
            subject_kind="person",
        ):
            if (
                existing.status in ("approved", "preferred")
                and existing.claim_type == claim.get("claim_type")
                and existing.value_raw == claim.get("value_raw")
                and existing.date_raw == claim.get("date_raw")
                and existing.place_raw == claim.get("place_raw")
            ):
                return True
        return False

    def _maybe_propose(
        self,
        task: ResearchTask,
        hypothesis: Any,
        finding: Any,
        result: SearchResult,
        state: dict[str, Any],
        *,
        confidence: int = 0,
    ) -> None:
        """Open a review proposal for a supported result, once only."""
        store = self.store
        change = self._change_for_result(task, result, confidence=confidence)
        if change is None:
            return
        if self._claim_already_approved(task, change):
            return  # already in the tree — never propose it
        if review_module.find_proposal_with_change(store, change, status="pending"):
            return  # already waiting for review — never duplicate it
        try:
            review_module.propose_change(
                store, change, finding_id=finding.id, actor=self.actor
            )
        except ValueError as exc:
            logger.info("not re-proposing: %s", exc)
            return
        state["proposals"] += 1

    def _maybe_auto_add(
        self,
        task: ResearchTask,
        hypothesis: Any,
        finding: Any,
        result: SearchResult,
        state: dict[str, Any],
        *,
        confidence: int = 0,
    ) -> None:
        """Apply a high-scoring supported result directly (GEN-063).

        Only ever called when auto-add is explicitly enabled in
        config (OFF by default). A change a human already rejected
        is never auto-added, and a claim that is already approved
        is never added twice — re-runs stay idempotent.
        """
        store = self.store
        change = self._change_for_result(task, result, confidence=confidence)
        if change is None:
            return
        if review_module.is_change_rejected(store, change) is not None:
            logger.info("not auto-adding a change a human rejected: %s", change)
            return
        if self._claim_already_approved(task, change):
            return  # already in the tree — never duplicate it
        claim_data = dict(change["claim"])
        claim_data["status"] = "approved"
        added = store.add_claim(ClaimCreate(**claim_data), actor=self.actor)
        review_module.attach_citation(
            store, added.id, change.get("citation"), actor=self.actor
        )
        # A pending proposal for this same change (opened by an
        # earlier hypothesis in this run) is now redundant: the
        # claim is in the tree. Close it as approved by the worker
        # so the queue never shows a proposal for an applied claim.
        pending = review_module.find_proposal_with_change(
            store, change, status="pending"
        )
        if pending is not None:
            store.review_proposal(
                pending.id,
                "approved",
                reviewed_by="worker",
                review_note=(
                    f"auto-added by the worker (score {confidence}); "
                    "proposal closed as redundant"
                ),
                actor=self.actor,
            )
        state["auto_added"] += 1

    # -- finishing ----------------------------------------------------------

    def _finish_task(self, task: ResearchTask, state: dict[str, Any]) -> None:
        """Mark the task done when nothing open is left to test."""
        store = self.store
        remaining = [
            h for h in store.list_hypotheses(task.id) if h.status == "open"
        ]
        if not remaining:
            store.set_task_status(task.id, "done", actor=self.actor)
            state["status"] = "done"
        logger.info(
            "task %s finished: %s (findings %d, proposals %d)",
            task.id, state["status"], state["findings"], state["proposals"],
        )
