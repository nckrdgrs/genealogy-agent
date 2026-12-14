"""Structured-output pipeline architecture (GEN-094, D7).

Fixed steps, code controls flow, the LLM returns JSON at the
extraction/judging step (Pydantic-validated, invalid → retry
once → log failure, never guess — that retry lives in the
``extract_fields`` tool). Selected when
``llm.architecture: pipeline``.

Pipeline for one task:

1. ``get_person`` + ``get_evidence_state`` (safe record, D10).
2. Hypotheses logged before searching (deterministic templates,
   GEN-041 — the LLM does not invent hypotheses in 7a).
3. Per hypothesis: name variants → structured queries →
   ``search_source`` per provider (cache/rate-limit/budget in
   the tool layer).
4. Per result: ``fetch_evidence`` → ``extract_fields`` (skills
   file as system prompt; source document in the prompt) →
   ``score_evidence`` (deterministic D6) → band decision in code
   → ``propose_claim`` for medium/high support. Contradictions
   are disproven findings; everything else is a lead or discard.
5. Hypothesis marked supported/contradicted/inconclusive from
   its findings; task finished or parked on a bound.

Duplicate-review tasks run the same fixed shape through
``check_duplicate``: judge "different" → no merge proposed;
otherwise a merge *proposal* for human review. The pipeline
never auto-adds or auto-merges, even when
``research.auto_add_enabled`` is on — D7 architectures are
propose-only by construction (the legacy ``test`` worker keeps
the old auto-add behaviour). That is a deliberate 7a judgment
call, recorded in PROGRESS.md.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Literal, cast

from genealogy_agent.architectures.base import (
    ArchitectureContext,
    BudgetExceeded,
)
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.research import hypotheses as hypotheses_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.variants import generate_variants, variants_log_line
from genealogy_agent.tools.registry import (
    CheckDuplicateInput,
    CheckDuplicateOutput,
    ExtractFieldsInput,
    FetchEvidenceInput,
    GetEvidenceStateInput,
    GetPersonInput,
    ProposeClaimInput,
    ScoreEvidenceInput,
    SearchSourceInput,
    ToolError,
)
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import Hypothesis, Person, ResearchTask

logger = logging.getLogger(__name__)

NEXT_TRY_DAYS = 90


class PipelineArchitecture:
    """GEN-094: structured-output pipeline behind the D7 seam."""

    name = "pipeline"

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
        try:
            if person is not None:
                # Step 1: safe record + evidence state (tools
                # redact/refuse living data themselves).
                context.tools.get_person(GetPersonInput(person_id=person.id))
                context.tools.get_evidence_state(
                    GetEvidenceStateInput(person_id=person.id, task_id=task.id)
                )
            if task.type == "duplicate_review":
                return self._work_duplicate_task(task, person, context, state)
            hypotheses = hypotheses_module.generate_hypotheses(
                store, task.id, actor=context.actor
            )
            if not hypotheses:
                name = (
                    person_display_name(person) if person is not None else task.id
                )
                next_try = (date.today() + timedelta(days=NEXT_TRY_DAYS)).isoformat()
                return self._park(
                    task, context, state,
                    f"all hypotheses resolved with no support; next try "
                    f"when a new source for {name} appears or after {next_try}",
                )
            for hypothesis in hypotheses:
                if hypothesis.status == "contradicted":
                    continue
                parked = self._work_hypothesis(
                    task, hypothesis, person, context, state
                )
                if parked is not None:
                    return parked
            self._sync_counts(context, state)
            context.services.finish(task, state)
            state["tool_calls"] = context.tools.call_count
            return state
        except BudgetExceeded as exc:
            return self._park(task, context, state, str(exc))

    # -- helpers ---------------------------------------------------------------

    @staticmethod
    def _sync_counts(
        context: ArchitectureContext, state: dict[str, Any]
    ) -> None:
        state["searches"] = context.budget.searches
        state["llm_calls"] = context.budget.llm_calls

    def _park(
        self,
        task: ResearchTask,
        context: ArchitectureContext,
        state: dict[str, Any],
        reason: str,
    ) -> dict[str, Any]:
        self._sync_counts(context, state)
        parked = context.services.park(task, reason, state)
        parked["tool_calls"] = context.tools.call_count
        return parked

    # -- one hypothesis -----------------------------------------------------------

    def _work_hypothesis(
        self,
        task: ResearchTask,
        hypothesis: Hypothesis,
        person: Person | None,
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> dict[str, Any] | None:
        store = context.store
        research = context.config.research
        if hypothesis.attempts >= research.max_attempts_per_hypothesis:
            name = person_display_name(person) if person is not None else task.id
            next_try = (date.today() + timedelta(days=NEXT_TRY_DAYS)).isoformat()
            return self._park(
                task, context, state,
                f"hypothesis {hypothesis.id!r} reached "
                f"{research.max_attempts_per_hypothesis} attempts with no new "
                f"information; next try when a new source for {name} appears "
                f"or after {next_try}",
            )
        store.bump_hypothesis_attempts(hypothesis.id, actor=context.actor)
        variants = (
            generate_variants(
                store, person.id, max_variants=research.max_variants_per_task
            )
            if person is not None
            else []
        )
        logger.info(
            "pipeline task %s hypothesis %s: %s",
            task.id, hypothesis.id, variants_log_line(variants),
        )
        queries = context.services.build_queries(task, hypothesis, person, variants)
        for query in queries:
            query_text = query.primary_text or hypothesis.statement
            for adapter in context.adapters:
                if adapter.name in context.tools.context.blocked_adapters:
                    continue
                if context.services.already_searched(
                    hypothesis.id, query_text, adapter.name
                ):
                    continue
                context.budget.ensure_search_available()
                searched = context.tools.search_source(SearchSourceInput(
                    provider=adapter.name,
                    person_id=person.id if person else None,
                    hypothesis_id=hypothesis.id,
                    names=list(query.names),
                    variants=list(query.variants),
                    date_range=query.date_range,
                    place=query.place,
                    event_type=query.event_type,
                    relatives=list(query.relatives),
                    keywords=list(query.keywords),
                    father_name=query.father_name,
                    mother_name=query.mother_name,
                ))
                self._sync_counts(context, state)
                if adapter.name in searched.provider_errors:
                    continue  # logged + blocked in the tool layer
                if not searched.results:
                    context.services.write_finding(
                        hypothesis, adapter.name, query_text, query.date_range,
                        outcome="no_result",
                        summary=(
                            f"[{adapter.name}] {query_text} "
                            f"({query.date_range}): no result"
                        ),
                        confidence=0,
                        score_breakdown={"architecture": self.name},
                    )
                    state["findings"] += 1
                    continue
                for result in searched.results:
                    self._work_result(
                        task, hypothesis, person, adapter.name,
                        query_text, query.date_range, result.result_ref,
                        result.privacy_blocked, context, state,
                    )
                    self._sync_counts(context, state)
        self._mark_hypothesis_from_findings(hypothesis, context)
        return None

    @staticmethod
    def _mark_hypothesis_from_findings(
        hypothesis: Hypothesis, context: ArchitectureContext
    ) -> None:
        """Supported/contradicted/inconclusive from finding outcomes.

        Shared by all three architectures (7b) so hypothesis
        resolution cannot drift between them.
        """
        store = context.store
        fresh = store.get_hypothesis(hypothesis.id)
        if fresh is None or fresh.status != "open":
            return
        findings = store.list_findings(hypothesis.id)
        if any(f.outcome in ("propose", "auto_add") for f in findings):
            status = "supported"
        elif any(f.outcome == "disproven" for f in findings):
            status = "contradicted"
        elif findings:
            status = "inconclusive"
        else:
            return
        hypotheses_module.mark_hypothesis(
            store, hypothesis.id, status, actor=context.actor
        )

    def _work_result(
        self,
        task: ResearchTask,
        hypothesis: Hypothesis,
        person: Person | None,
        provider: str,
        query_text: str,
        date_range: str,
        result_ref: str,
        privacy_blocked: bool,
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> None:
        """Fetch → extract → score → decide → propose (fixed steps)."""
        if privacy_blocked or person is None:
            context.services.write_finding(
                hypothesis, provider, query_text, date_range,
                outcome="lead",
                summary=(
                    f"[{provider}] {query_text} ({date_range}): result "
                    "names a possibly-living person; refused, recorded "
                    "as a lead (GEN-153)"
                ),
                confidence=0,
                score_breakdown={
                    "architecture": self.name, "privacy_refused": True,
                },
            )
            state["findings"] += 1
            return
        try:
            fetched = context.tools.fetch_evidence(
                FetchEvidenceInput(result_ref=result_ref)
            )
        except ToolError as exc:
            context.services.write_finding(
                hypothesis, provider, query_text, date_range,
                outcome="lead",
                summary=(
                    f"[{provider}] {query_text} ({date_range}): fetch "
                    f"failed ({exc}); recorded as a lead, nothing guessed"
                ),
                confidence=0,
                score_breakdown={"architecture": self.name},
            )
            state["findings"] += 1
            return
        extracted = context.tools.extract_fields(ExtractFieldsInput(
            evidence_ref=fetched.evidence_ref,
            person_id=person.id,
            hypothesis_id=hypothesis.id,
            hypothesis_statement=hypothesis.statement,
        ))
        verdict = (
            "contradicts" if extracted.contradicts
            else "supports" if extracted.supports
            else "neither"
        )
        scored = context.tools.score_evidence(ScoreEvidenceInput(
            result_ref=result_ref,
            person_id=person.id,
            hypothesis_id=hypothesis.id,
            hypothesis_statement=hypothesis.statement,
            verdict=cast(
                Literal["supports", "contradicts", "neither"], verdict
            ),
        ))
        judge = {
            "verdict": verdict,
            "prompt_version": extracted.prompt_version,
            "model": extracted.model,
            "skill_version": extracted.skill_version,
            "extraction_source": extracted.extraction_source,
            "refused": False,
        }
        summary = (
            f"[{provider}] {query_text} ({date_range}): {fetched.title} — "
            f"{extracted.reason or verdict} "
            f"(score {scored.score}, band {scored.band})"
        )
        # Band decision in code (GEN-063), propose-only: high band
        # proposes here even if auto-add is enabled in config.
        if verdict == "contradicts":
            outcome = "disproven"
        elif verdict != "supports":
            outcome = "lead"
        elif scored.band in ("high", "medium"):
            outcome = "propose"
        elif scored.band == "lead":
            outcome = "lead"
        else:
            outcome = "discarded"
        if outcome != "propose" or extracted.claim is None:
            if outcome == "propose":
                outcome = "lead"
                summary += "; no verified claim extracted, kept as a lead"
            context.services.write_finding(
                hypothesis, provider, query_text, date_range,
                outcome=outcome,
                summary=summary,
                confidence=scored.score,
                score_breakdown={
                    "scoring": scored.breakdown,
                    "judge": judge,
                    "verifier": extracted.verifier,
                    "architecture": self.name,
                },
                evidence_id=fetched.evidence_id or None,
            )
            state["findings"] += 1
            return
        proposed = context.tools.propose_claim(ProposeClaimInput(
            person_id=person.id,
            hypothesis_id=hypothesis.id,
            source_ref=fetched.evidence_ref,
            score_id=scored.score_id,
            claim=extracted.claim,
            summary=summary,
            judge=judge,
            architecture=self.name,
        ))
        if proposed.finding_id is not None:
            state["findings"] += 1
        if proposed.status == "created":
            state["proposals"] += 1
        elif proposed.status in (
            "already_approved", "rejected", "below_threshold",
            "verification_failed",
        ):
            context.services.write_finding(
                hypothesis, provider, query_text, date_range,
                outcome="lead",
                summary=f"{summary}; not proposed: {proposed.reason}",
                confidence=scored.score,
                score_breakdown={
                    "scoring": scored.breakdown,
                    "judge": judge,
                    "verifier": proposed.verifier,
                    "architecture": self.name,
                },
                evidence_id=fetched.evidence_id or None,
            )
            state["findings"] += 1

    # -- duplicate tasks -----------------------------------------------------------

    def _work_duplicate_task(
        self,
        task: ResearchTask,
        person_a: Person | None,
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        store = context.store
        person_b_id = duplicates_module.parse_duplicate_note(task.due_note)
        person_b = store.get_person(person_b_id) if person_b_id else None
        if person_a is None or person_b is None or person_a.id == person_b.id:
            store.set_task_status(task.id, "done", actor=context.actor)
            state["status"] = "done"
            self._sync_counts(context, state)
            state["tool_calls"] = context.tools.call_count
            return state
        hypotheses = hypotheses_module.generate_hypotheses(
            store, task.id, actor=context.actor
        )
        if not hypotheses:
            store.set_task_status(task.id, "done", actor=context.actor)
            state["status"] = "done"
            self._sync_counts(context, state)
            state["tool_calls"] = context.tools.call_count
            return state
        hypothesis = next(
            (h for h in hypotheses if "same person" in h.statement),
            hypotheses[0],
        )
        checked = context.tools.check_duplicate(CheckDuplicateInput(
            person_a_id=person_a.id, person_b_id=person_b.id
        ))
        return self._finish_duplicate_task(
            task, person_a, person_b, hypothesis, checked, context, state
        )

    def _finish_duplicate_task(
        self,
        task: ResearchTask,
        person_a: Person,
        person_b: Person,
        hypothesis: Hypothesis,
        checked: CheckDuplicateOutput,
        context: ArchitectureContext,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        """Deterministic duplicate outcome handling (shared, 7b).

        ``check_duplicate`` is the only duplicate tool; there is
        no merge tool, so turning a ``merge_proposal``
        recommendation into a human-review proposal is code, in
        every architecture. Never auto-merges.
        """
        store = context.store
        self._sync_counts(context, state)
        if checked.blocked:
            queue_module.set_task_status(
                store, task.id, "blocked", actor=context.actor,
                reason=checked.reason,
            )
            store.update_research_task(
                task.id,
                due_note=f"{task.due_note} [blocked: {checked.reason}]".strip(),
            )
            state["status"] = "blocked"
            state["reason"] = checked.reason
            state["tool_calls"] = context.tools.call_count
            return state
        pair = checked.pair or {}
        score = int(pair.get("score") or 0)
        name_a = person_display_name(person_a)
        name_b = person_display_name(person_b)
        summary = (
            f"Duplicate: {name_a} vs {name_b} — fuzzy score {score} "
            f"({pair.get('method', 'fuzzy')}); {checked.reason}"
        )
        breakdown: dict[str, Any] = {
            "duplicates": pair, "architecture": self.name,
        }
        if checked.recommendation == "keep_separate":
            context.services.write_finding(
                hypothesis, "duplicates", task.due_note, "",
                outcome="disproven", summary=summary,
                confidence=score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            hypotheses_module.mark_hypothesis(
                store, hypothesis.id, "contradicted", actor=context.actor
            )
        elif checked.recommendation == "merge_proposal":
            keep_id, remove_id = duplicates_module.choose_keep_remove(
                store, person_a.id, person_b.id
            )
            change = {
                "action": "merge_persons",
                "keep_person_id": keep_id,
                "remove_person_id": remove_id,
            }
            finding = context.services.write_finding(
                hypothesis, "duplicates", task.due_note, "",
                outcome="propose", summary=summary,
                confidence=score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            if review_module.find_proposal_with_change(
                store, change, status="pending"
            ) is None:
                try:
                    review_module.propose_change(
                        store, change, finding_id=finding.id,
                        actor=context.actor,
                    )
                    state["proposals"] += 1
                except ValueError as exc:
                    logger.info("pipeline not re-proposing merge: %s", exc)
            hypotheses_module.mark_hypothesis(
                store, hypothesis.id, "supported", actor=context.actor
            )
        else:  # review: below threshold, no merge proposed
            context.services.write_finding(
                hypothesis, "duplicates", task.due_note, "",
                outcome="lead", summary=summary,
                confidence=score, score_breakdown=breakdown,
            )
            state["findings"] += 1
            hypotheses_module.mark_hypothesis(
                store, hypothesis.id, "inconclusive", actor=context.actor
            )
        store.set_task_status(task.id, "done", actor=context.actor)
        state["status"] = "done"
        self._sync_counts(context, state)
        state["tool_calls"] = context.tools.call_count
        return state
