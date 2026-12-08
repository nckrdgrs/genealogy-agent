"""Tool-calling agent architecture (GEN-095, D7).

The LLM decides the next tool call in a bounded loop
(:mod:`genealogy_agent.architectures.agent_loop`); the skills
file is the system prompt. All eight guarded tools are available
and ``propose_claim`` is the only write — propose-only, never
auto-add/auto-merge, whatever config says.

Deterministic bookkeeping stays in code, identical to the
pipeline: hypotheses are logged before searching, no-result
searches become findings, a ``check_duplicate`` recommendation
is turned into a merge *proposal* by code (there is no merge
tool), hypotheses are resolved from finding outcomes, and the
task is finished or parked with the reason recorded.
"""

from __future__ import annotations

import logging
from typing import Any

from genealogy_agent.architectures.agent_loop import (
    ToolLoopOutcome,
    build_task_prompt,
    run_tool_loop,
)
from genealogy_agent.architectures.base import (
    ArchitectureContext,
    BudgetExceeded,
)
from genealogy_agent.architectures.pipeline import PipelineArchitecture
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.research import hypotheses as hypotheses_module
from genealogy_agent.tools.registry import TOOL_NAMES, CheckDuplicateOutput
from genealogy_agent.tree.models import Hypothesis, Person, ResearchTask

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Research this one task with the tools. Start from "
    "get_person / get_evidence_state if useful, search with "
    "search_source (include person_id and hypothesis_id), "
    "fetch_evidence before extract_fields, score_evidence "
    "before propose_claim, and pass the score_id and "
    "source_ref exactly as the tools returned them. For a "
    "duplicate_review task, call check_duplicate once with the "
    "two person ids; code handles any merge proposal. When "
    "the task is resolved or no source can help, reply without "
    "a tool call to finish. Never invent a fact, score, "
    "citation, or id."
)


class ToolCallingArchitecture(PipelineArchitecture):
    """GEN-095: LLM-planned tool loop behind the D7 seam.

    Subclasses the pipeline only to reuse its deterministic
    bookkeeping (duplicate outcome handling, hypothesis
    resolution, parking); the research decisions are the
    model's, made through the guarded tools.
    """

    name = "tool-calling"

    def run_task(
        self, task: ResearchTask, context: ArchitectureContext
    ) -> dict[str, Any]:
        store = context.store
        state: dict[str, Any] = {
            "task_id": task.id,
            "status": "in_progress",
            "architecture": self.name,
            "skill_version": context.skill.version,
            "searches": 0,
            "llm_calls": 0,
            "findings": 0,
            "proposals": 0,
            "auto_added": 0,
        }
        person = store.get_person(task.person_id) if task.person_id else None
        proposals_before = {p.id for p in store.list_proposals()}
        try:
            hypotheses = hypotheses_module.generate_hypotheses(
                store, task.id, actor=context.actor
            )
            if not hypotheses:
                return self._park(
                    task, context, state,
                    "all hypotheses resolved with no support; "
                    "nothing left to test",
                )
            findings_before = {
                f.id
                for h in hypotheses
                for f in store.list_findings(h.id)
            }
            duplicate_checked: list[CheckDuplicateOutput] = []

            def on_tool_result(
                name: str,
                args: dict[str, Any],
                output: dict[str, Any],
            ) -> bool:
                if name == "search_source" and not output.get("results"):
                    self._record_no_result(task, hypotheses, args, context)
                if name == "propose_claim" and output.get("status") in (
                    "already_approved", "rejected",
                    "below_threshold", "verification_failed",
                ):
                    # Same lead finding the pipeline writes, so a
                    # verified-but-not-proposed fact is auditable
                    # (conflict T3 / unsourced T6 in the harness).
                    hypothesis = next(
                        (h for h in hypotheses
                         if h.id == args.get("hypothesis_id")),
                        hypotheses[0] if hypotheses else None,
                    )
                    claim = args.get("claim") or {}
                    if hypothesis is not None:
                        context.services.write_finding(
                            hypothesis, "tool-calling",
                            task.due_note, "",
                            outcome="lead",
                            summary=(
                                f"proposed {claim.get('claim_type')} "
                                f"{claim.get('date_raw')} "
                                f"{claim.get('place_raw')}: not "
                                f"proposed: {output.get('reason')}"
                            ),
                            confidence=int(
                                output.get("confidence") or 0
                            ),
                            score_breakdown={
                                "architecture": self.name,
                                "verifier": output.get("verifier"),
                            },
                        )
                if name == "check_duplicate":
                    duplicate_checked.append(
                        CheckDuplicateOutput.model_validate(output)
                    )
                    # Code handles the merge proposal; stop here
                    # so the model cannot re-check or improvise.
                    return task.type == "duplicate_review"
                return False

            outcome = run_tool_loop(
                context,
                user_prompt=build_task_prompt(
                    task, person, hypotheses, context,
                    instructions=INSTRUCTIONS,
                ),
                allowed_tools=TOOL_NAMES,
                on_tool_result=on_tool_result,
            )
            return self._finish(
                task, person, hypotheses, duplicate_checked, outcome,
                proposals_before, findings_before, context, state,
            )
        except BudgetExceeded as exc:
            state["termination"] = "budget_exceeded"
            state["failure_modes"] = [f"budget_{exc.kind}"]
            self._count_new(store, proposals_before, state)
            return self._park(task, context, state, str(exc))

    # -- bookkeeping -----------------------------------------------------------

    def _record_no_result(
        self,
        task: ResearchTask,
        hypotheses: list[Hypothesis],
        args: dict[str, Any],
        context: ArchitectureContext,
    ) -> None:
        hypothesis_id = args.get("hypothesis_id")
        hypothesis = next(
            (h for h in hypotheses if h.id == hypothesis_id),
            hypotheses[0] if hypotheses else None,
        )
        if hypothesis is None:
            return
        names = args.get("names") or []
        query_text = " ".join(str(n) for n in names) or task.due_note
        summary = (
            f"[{args.get('provider') or 'all providers'}] "
            f"{query_text}: no result"
        )
        if any(
            f.summary == summary
            for f in context.store.list_findings(hypothesis.id)
        ):
            return
        context.services.write_finding(
            hypothesis,
            str(args.get("provider") or "mock"),
            query_text,
            str(args.get("date_range") or ""),
            outcome="no_result",
            summary=summary,
            confidence=0,
            score_breakdown={"architecture": self.name},
        )

    @staticmethod
    def _count_new(
        store: Any, proposals_before: set[str], state: dict[str, Any]
    ) -> None:
        state["proposals"] = len(
            {p.id for p in store.list_proposals()} - proposals_before
        )

    def _finish(
        self,
        task: ResearchTask,
        person: Person | None,
        hypotheses: list[Hypothesis],
        duplicate_checked: list[CheckDuplicateOutput],
        outcome: ToolLoopOutcome,
        proposals_before: set[str],
        findings_before: set[str],
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        store = context.store
        state["termination"] = outcome.termination
        state["tool_errors"] = outcome.tool_errors
        state["failure_modes"] = list(outcome.failure_modes)
        if outcome.termination in (
            "repeated_call", "tool_call_cap", "llm_error",
        ):
            self._count_new(store, proposals_before, state)
            state["findings"] = self._new_findings(
                hypotheses, findings_before, context
            )
            return self._park(
                task, context, state,
                outcome.reason or outcome.termination,
            )
        if task.type == "duplicate_review" and duplicate_checked:
            person_b_id = duplicates_module.parse_duplicate_note(
                task.due_note
            )
            person_b = (
                store.get_person(person_b_id) if person_b_id else None
            )
            if person is not None and person_b is not None:
                hypothesis = next(
                    (h for h in hypotheses
                     if "same person" in h.statement),
                    hypotheses[0],
                )
                result = self._finish_duplicate_task(
                    task, person, person_b, hypothesis,
                    duplicate_checked[0], context, state,
                )
                result["termination"] = outcome.termination
                result["tool_errors"] = outcome.tool_errors
                result["failure_modes"] = list(outcome.failure_modes)
                return result
        for hypothesis in hypotheses:
            self._mark_hypothesis_from_findings(hypothesis, context)
            fresh = store.get_hypothesis(hypothesis.id)
            if fresh is not None and fresh.status == "open":
                hypotheses_module.mark_hypothesis(
                    store, hypothesis.id, "inconclusive",
                    actor=context.actor,
                )
        self._count_new(store, proposals_before, state)
        state["findings"] = self._new_findings(
            hypotheses, findings_before, context
        )
        self._sync_counts(context, state)
        context.services.finish(task, state)
        if state["status"] == "in_progress":
            store.set_task_status(task.id, "done", actor=context.actor)
            state["status"] = "done"
        state["tool_calls"] = context.tools.call_count
        return state

    @staticmethod
    def _new_findings(
        hypotheses: list[Hypothesis],
        findings_before: set[str],
        context: ArchitectureContext,
    ) -> int:
        return len(
            {
                f.id
                for h in hypotheses
                for f in context.store.list_findings(h.id)
            }
            - findings_before
        )
