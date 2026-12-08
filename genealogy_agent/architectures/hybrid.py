"""Hybrid architecture (GEN-096, D7).

Tool-calling only for planning the next research step; the
structured pipeline does extraction, scoring, and proposing.
The planner may inspect the person/evidence state and choose
searches (or the duplicate check); every search result it
surfaces is immediately worked by the pipeline's fixed
fetch → extract → score → decide → propose steps, with the
same bounds, logging, and guardrails as GEN-094/095.

No silent fallback: if the planner never searches, that is
recorded as a failure mode and the task ends inconclusive —
the hybrid does not quietly become the pipeline. The one
exception is no LLM configured at all, where planning is
impossible and the pipeline's typed-candidate leads are the
honest outcome (documented in PROGRESS.md).
"""

from __future__ import annotations

import logging
from typing import Any

from genealogy_agent.architectures.agent_loop import (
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
from genealogy_agent.tools.registry import CheckDuplicateOutput
from genealogy_agent.tree.models import Hypothesis, Person, ResearchTask

logger = logging.getLogger(__name__)

PLANNING_TOOLS = (
    "search_source",
    "check_duplicate",
    "get_person",
    "get_evidence_state",
)

INSTRUCTIONS = (
    "You are the planner only. Choose the next research step "
    "with search_source (include person_id and hypothesis_id; "
    "structured names/variants/date_range/place/event_type), "
    "or inspect get_person / get_evidence_state first. Code "
    "fetches, extracts, scores, and proposes from every result "
    "your searches return — you cannot call those tools. For a "
    "duplicate_review task, call check_duplicate once with the "
    "two person ids. Reply without a tool call when no further "
    "search can help. Never invent a fact or an id."
)


class HybridArchitecture(PipelineArchitecture):
    """GEN-096: LLM planning + pipeline extraction/scoring."""

    name = "hybrid"

    def run_task(
        self, task: ResearchTask, context: ArchitectureContext
    ) -> dict[str, Any]:
        if context.llm_client is None:
            # No planner possible: pipeline typed-candidate leads.
            result = super().run_task(task, context)
            result["failure_modes"] = ["no_llm_configured"]
            result["termination"] = "no_llm_pipeline_leads"
            return result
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
        try:
            if person is not None:
                from genealogy_agent.tools.registry import (
                    GetEvidenceStateInput,
                    GetPersonInput,
                )

                context.tools.get_person(
                    GetPersonInput(person_id=person.id)
                )
                context.tools.get_evidence_state(
                    GetEvidenceStateInput(
                        person_id=person.id, task_id=task.id
                    )
                )
            hypotheses = hypotheses_module.generate_hypotheses(
                store, task.id, actor=context.actor
            )
            if not hypotheses:
                return self._park(
                    task, context, state,
                    "all hypotheses resolved with no support; "
                    "nothing left to test",
                )
            duplicate_checked: list[CheckDuplicateOutput] = []
            searched = False

            def on_tool_result(
                name: str,
                args: dict[str, Any],
                output: dict[str, Any],
            ) -> bool:
                nonlocal searched
                if name == "search_source":
                    searched = True
                    self._work_search_output(
                        task, person, hypotheses, args, output,
                        context, state,
                    )
                if name == "check_duplicate":
                    duplicate_checked.append(
                        CheckDuplicateOutput.model_validate(output)
                    )
                    return task.type == "duplicate_review"
                return False

            outcome = run_tool_loop(
                context,
                user_prompt=build_task_prompt(
                    task, person, hypotheses, context,
                    instructions=INSTRUCTIONS,
                ),
                allowed_tools=PLANNING_TOOLS,
                on_tool_result=on_tool_result,
            )
            state["termination"] = outcome.termination
            state["tool_errors"] = outcome.tool_errors
            state["failure_modes"] = list(outcome.failure_modes)
            if outcome.termination in (
                "repeated_call", "tool_call_cap", "llm_error",
            ):
                return self._park(
                    task, context, state,
                    outcome.reason or outcome.termination,
                )
            if task.type == "duplicate_review":
                return self._finish_duplicate(
                    task, person, hypotheses, duplicate_checked,
                    context, state,
                )
            if not searched:
                state["failure_modes"].append("planner_no_search")
            for hypothesis in hypotheses:
                self._mark_hypothesis_from_findings(hypothesis, context)
                fresh = store.get_hypothesis(hypothesis.id)
                if fresh is not None and fresh.status == "open":
                    hypotheses_module.mark_hypothesis(
                        store, hypothesis.id, "inconclusive",
                        actor=context.actor,
                    )
            self._sync_counts(context, state)
            context.services.finish(task, state)
            if state["status"] == "in_progress":
                store.set_task_status(task.id, "done", actor=context.actor)
                state["status"] = "done"
            state["tool_calls"] = context.tools.call_count
            return state
        except BudgetExceeded as exc:
            state["termination"] = "budget_exceeded"
            state["failure_modes"] = [f"budget_{exc.kind}"]
            return self._park(task, context, state, str(exc))

    def _work_search_output(
        self,
        task: ResearchTask,
        person: Person | None,
        hypotheses: list[Hypothesis],
        args: dict[str, Any],
        output: dict[str, Any],
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> None:
        """Pipeline-work every result one planned search returned."""
        hypothesis = next(
            (h for h in hypotheses if h.id == args.get("hypothesis_id")),
            hypotheses[0],
        )
        names = args.get("names") or []
        query_text = " ".join(str(n) for n in names) or hypothesis.statement
        date_range = str(args.get("date_range") or "")
        results = output.get("results") or []
        if not results:
            context.services.write_finding(
                hypothesis,
                str(args.get("provider") or "mock"),
                query_text,
                date_range,
                outcome="no_result",
                summary=f"[{args.get('provider') or 'all providers'}] "
                f"{query_text} ({date_range}): no result",
                confidence=0,
                score_breakdown={"architecture": self.name},
            )
            state["findings"] += 1
            return
        for result in results:
            self._work_result(
                task, hypothesis, person,
                str(result.get("provider") or args.get("provider") or "mock"),
                query_text, date_range,
                str(result["result_ref"]),
                bool(result.get("privacy_blocked")),
                context, state,
            )
            self._sync_counts(context, state)

    def _finish_duplicate(
        self,
        task: ResearchTask,
        person: Person | None,
        hypotheses: list[Hypothesis],
        duplicate_checked: list[CheckDuplicateOutput],
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        store = context.store
        if not duplicate_checked:
            state["failure_modes"].append("planner_no_check")
            for hypothesis in hypotheses:
                hypotheses_module.mark_hypothesis(
                    store, hypothesis.id, "inconclusive",
                    actor=context.actor,
                )
            self._sync_counts(context, state)
            store.set_task_status(task.id, "done", actor=context.actor)
            state["status"] = "done"
            state["tool_calls"] = context.tools.call_count
            return state
        person_b_id = duplicates_module.parse_duplicate_note(task.due_note)
        person_b = store.get_person(person_b_id) if person_b_id else None
        if person is None or person_b is None:
            store.set_task_status(task.id, "done", actor=context.actor)
            state["status"] = "done"
            self._sync_counts(context, state)
            state["tool_calls"] = context.tools.call_count
            return state
        hypothesis = next(
            (h for h in hypotheses if "same person" in h.statement),
            hypotheses[0],
        )
        result = self._finish_duplicate_task(
            task, person, person_b, hypothesis,
            duplicate_checked[0], context, state,
        )
        result["termination"] = state.get("termination", "")
        result["tool_errors"] = state.get("tool_errors", 0)
        result["failure_modes"] = list(state.get("failure_modes", []))
        return result
