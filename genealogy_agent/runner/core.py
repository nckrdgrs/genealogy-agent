"""Shared runner (GEN-100, D8): one sprint entry point for all modes.

Daemon, cron/run-once, and manual (CLI + web UI) all call
:meth:`SharedRunner.run_sprint`, so bounds, idempotency, write
coalescing, and reporting cannot drift between modes. A sprint:

1. opens a ``runs`` row,
2. works up to ``execution.max_tasks_per_sprint`` tasks (or the
   caller's smaller cap / one named task) within
   ``execution.max_sprint_minutes``, canonical-file writes
   coalesced to one flush at the end (Sprint 6),
3. writes ``logs/runs/<run_id>/report.md`` (GEN-104) and finishes
   the run row — even when the worker raised, so a crashed sprint
   still leaves a report naming the error.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import LLMClient
from genealogy_agent.logging_setup import get_run_id, new_run_id, set_run_id
from genealogy_agent.research.adapters import SearchAdapter
from genealogy_agent.research.worker import Worker
from genealogy_agent.runner.reports import render_run_report, write_run_report
from genealogy_agent.tree.schemas import RunCreate
from genealogy_agent.tree.store import TreeStore

__all__ = ["RunResult", "SharedRunner"]

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    run_id: str
    mode: str
    summary: dict[str, Any]
    report_path: Path
    started_at: datetime
    ended_at: datetime

    @property
    def errors(self) -> int:
        return int(self.summary.get("errors", 0))


@dataclass
class SharedRunner:
    """Runs research sprints against one store/config."""

    store: TreeStore
    config: AppConfig
    logs_dir: str | Path
    adapters: list[SearchAdapter] | None = None
    llm_client: LLMClient | None = None
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = field(
        default=lambda: datetime.now(UTC)
    )

    def close(self) -> None:
        """Close the LLM client, if one was supplied."""
        close = getattr(self.llm_client, "close", None)
        if callable(close):
            close()

    def run_sprint(
        self,
        *,
        mode: str,
        run_id: str | None = None,
        max_tasks: int | None = None,
        task_id: str | None = None,
    ) -> RunResult:
        """One bounded sprint + report. Never raises for task errors."""
        execution = self.config.execution
        cap = execution.effective_max_tasks_per_sprint
        if max_tasks is not None:
            cap = max(1, min(max_tasks, cap)) if task_id is None else 1
        run_id = run_id or new_run_id()
        previous_run_id = get_run_id()
        previous_store_run_id = self.store.run_id
        set_run_id(run_id)
        self.store.run_id = run_id
        report_path = Path(self.logs_dir) / "runs" / run_id / "report.md"
        ended = self.now()
        started = self.now()
        summary: dict[str, Any] = {
            "tasks_attempted": 0, "tasks_done": 0, "tasks_parked": 0,
            "tasks_blocked": 0, "findings": 0, "proposals": 0,
            "auto_added": 0, "errors": 0, "task_results": [],
            "next_tasks": [], "scanned": {},
        }
        note = ""
        worker: Worker | None = None
        logger.info(
            "run %s (%s): sprint starting (cap %d task(s), "
            "architecture %s)",
            run_id, mode, cap, self.config.llm.architecture,
        )
        try:
            # Construction validates llm.architecture (Sprint 7a):
            # a not-yet-implemented architecture must land in the
            # run report as a clear error, not crash the mode.
            try:
                worker = Worker(
                    self.store, self.config,
                    adapters=self.adapters, llm_client=self.llm_client,
                    clock=self.clock, sleep=self.sleep,
                    actor=f"runner:{mode}",
                )
            except Exception as exc:
                logger.exception("sprint %s could not start: %s", run_id, exc)
                summary["errors"] = int(summary.get("errors", 0)) + 1
                summary["task_results"] = [{
                    "task_id": task_id or "", "status": "error",
                    "error": str(exc),
                }]
                note = f"sprint could not start: {exc}"
            with self.store.coalesce_canonical_writes():
                self.store.start_run(RunCreate(run_id=run_id))
                if worker is not None:
                    deadline = self.clock() + (
                        execution.effective_max_sprint_minutes * 60.0
                    )
                    try:
                        summary = worker.run_once(
                            max_tasks=cap, task_id=task_id,
                            deadline_monotonic=deadline,
                        )
                    except Exception as exc:  # report, don't crash the mode
                        logger.exception("sprint %s crashed: %s", run_id, exc)
                        summary["errors"] = int(summary.get("errors", 0)) + 1
                        summary["task_results"] = list(
                            summary.get("task_results") or []
                        ) + [{"task_id": task_id or "", "status": "error",
                              "error": str(exc)}]
                        note = f"sprint raised: {exc}"
                ended = self.now()
                report = render_run_report(
                    self.store, run_id=run_id, mode=mode,
                    summary=summary, started_at=started, ended_at=ended,
                    cutoff_years=self.config.privacy.living_cutoff_years,
                    include_living=self.config.privacy.include_living,
                    note=note,
                )
                report_path = write_run_report(
                    self.logs_dir, run_id, report
                )
                self.store.finish_run(
                    run_id,
                    tasks_attempted=int(summary.get("tasks_attempted", 0)),
                    findings_count=int(summary.get("findings", 0)),
                    errors=int(summary.get("errors", 0)),
                    report_path=str(report_path),
                )
        finally:
            if worker is not None:
                worker.close()
            set_run_id(previous_run_id)
            self.store.run_id = previous_store_run_id
        logger.info(
            "run %s (%s): attempted %s, findings %s, proposals %s,"
            " errors %s, report %s",
            run_id, mode, summary.get("tasks_attempted", 0),
            summary.get("findings", 0), summary.get("proposals", 0),
            summary.get("errors", 0), report_path,
        )
        return RunResult(
            run_id=run_id, mode=mode, summary=summary,
            report_path=report_path, started_at=started, ended_at=ended,
        )
