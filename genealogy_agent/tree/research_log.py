"""Research log (GEN-031, FR-R5 / FR-E5).

The written record of what was searched, found, and rejected, and
why — the "written conclusion" leg of the Genealogical Proof
Standard. This module is the log's storage, views, and export; the
research engine itself (planner/worker) is Sprint 4, so entries are
written by the CLI, the import flows, and tests today, and by the
worker tomorrow. The schema is the Sprint 1 provenance tables
(``research_tasks`` → ``hypotheses`` → ``findings``), reused as-is —
no duplicate log tables.

- :func:`log_search` — record one search: task + hypothesis +
  finding in one call. A negative search (nothing found) is a
  finding with outcome ``no_result`` and the exact query + date
  range in its summary (FR-R5) — a negative result is evidence too,
  and must never be silently re-searched.
- :func:`person_log` / :func:`fact_log` — the per-person and
  per-fact views (CLI + web UI).
- :func:`export_log_markdown` — the log as Markdown (FR-I4).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from sqlalchemy import select

from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree.models import Claim, Finding, Hypothesis
from genealogy_agent.tree.schemas import (
    FindingCreate,
    FindingOutcome,
    HypothesisCreate,
    ResearchTaskCreate,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "LogEntry",
    "export_log_markdown",
    "fact_log",
    "log_search",
    "person_log",
]


@dataclass(frozen=True)
class LogEntry:
    """One line of the research log, in display order (oldest first)."""

    kind: str  # "task" | "hypothesis" | "finding" | "audit" | "citation"
    text: str
    created_at: str


def log_search(
    store: TreeStore,
    *,
    person_id: str | None,
    query: str,
    date_range: str,
    adapter: str,
    outcome: str,
    summary: str,
    confidence: int = 0,
    score_breakdown: dict[str, object] | None = None,
    actor: str | None = None,
) -> Finding:
    """Record one search and its result.

    Creates (or reuses) an open task for the person, a hypothesis
    stating what was searched, and a finding with the outcome.
    ``outcome`` is one of the finding outcomes (``no_result`` for a
    negative search, ``lead`` / ``propose`` / ``disproven`` / …).
    The exact query and date range are kept in the hypothesis
    statement and the finding summary, so a later reader — or the
    Sprint 4 worker — can see exactly what was already tried.
    """
    if person_id is not None and store.get_person(person_id) is None:
        raise ValueError(f"no such person: {person_id}")
    if outcome not in (
        "auto_add", "propose", "lead", "disproven", "no_result", "discarded",
    ):
        raise ValueError(f"unknown finding outcome: {outcome!r}")
    task = None
    for candidate in store.list_research_tasks(status="open"):
        if candidate.person_id == person_id and candidate.type == "search":
            task = candidate
            break
    if task is None:
        task = store.create_research_task(
            ResearchTaskCreate(
                type="search",
                person_id=person_id,
                priority=0,
                due_note=f"search log for {person_id or 'tree'}",
            ),
            actor=actor,
        )
    hypothesis = store.add_hypothesis(
        HypothesisCreate(
            task_id=task.id,
            statement=f"Search {adapter} for {query!r} ({date_range})",
        ),
        actor=actor,
    )
    return store.add_finding(
        FindingCreate(
            hypothesis_id=hypothesis.id,
            evidence_id=None,
            confidence=confidence,
            outcome=cast(FindingOutcome, outcome),
            summary=f"[{adapter}] {query} ({date_range}): {summary}",
            score_breakdown=score_breakdown or {},
        ),
        actor=actor,
    )


def person_log(store: TreeStore, person_id: str) -> list[LogEntry]:
    """The research log for one person, oldest first.

    Tasks, hypotheses, and findings for the person, plus audit rows
    for the person's claims. (A person's claims are found by subject;
    audit rows for claims carry the claim id, so they are matched
    through the person's claim list.)
    """
    if store.get_person(person_id) is None:
        raise ValueError(f"no such person: {person_id}")
    entries: list[LogEntry] = []
    claim_ids = {
        c.id
        for c in store.list_claims(subject_id=person_id, subject_kind="person")
    }
    for task in store.list_research_tasks():
        if task.person_id != person_id:
            continue
        entries.append(
            LogEntry(
                kind="task",
                text=f"Task [{task.type}] {task.due_note or ''} "
                f"(status {task.status}, priority {task.priority})",
                created_at=task.created_at.isoformat(),
            )
        )
    for hypothesis in _hypotheses_for_tasks(store, person_id):
        entries.append(
            LogEntry(
                kind="hypothesis",
                text=f"Hypothesis: {hypothesis.statement} (status {hypothesis.status})",
                created_at=hypothesis.created_at.isoformat(),
            )
        )
    for finding in _findings_for_person(store, person_id):
        entries.append(
            LogEntry(
                kind="finding",
                text=f"Finding [{finding.outcome}] {finding.summary} "
                f"(confidence {finding.confidence})",
                created_at=finding.created_at.isoformat(),
            )
        )
    for row in store.list_audit(limit=1000):
        if row.entity_type == "claim" and row.entity_id in claim_ids:
            entries.append(
                LogEntry(
                    kind="audit",
                    text=f"Audit: {row.actor} {row.action} claim {row.entity_id}",
                    created_at=row.timestamp.isoformat(),
                )
            )
        elif row.entity_type == "person" and row.entity_id == person_id:
            entries.append(
                LogEntry(
                    kind="audit",
                    text=f"Audit: {row.actor} {row.action} person {row.entity_id}",
                    created_at=row.timestamp.isoformat(),
                )
            )
    entries.sort(key=lambda e: e.created_at)
    return entries


def _hypotheses_for_tasks(store: TreeStore, person_id: str) -> list[Hypothesis]:
    task_ids = {
        t.id for t in store.list_research_tasks() if t.person_id == person_id
    }
    if not task_ids:
        return []
    with store.session() as session:
        return list(
            session.scalars(
                select(Hypothesis).where(Hypothesis.task_id.in_(task_ids))
            ).all()
        )


def _findings_for_person(store: TreeStore, person_id: str) -> list[Finding]:
    hypothesis_ids = {h.id for h in _hypotheses_for_tasks(store, person_id)}
    if not hypothesis_ids:
        return []
    with store.session() as session:
        return list(
            session.scalars(
                select(Finding).where(Finding.hypothesis_id.in_(hypothesis_ids))
            ).all()
        )


def fact_log(store: TreeStore, claim_id: str) -> list[LogEntry]:
    """The research log for one fact (claim), oldest first.

    The claim's citations (source + evidence + page + quote) and its
    audit rows — what backs this fact, and what has happened to it.
    """
    claim = store.get_claim(claim_id)
    if claim is None:
        raise ValueError(f"no such claim: {claim_id}")
    entries: list[LogEntry] = [
        LogEntry(
            kind="finding",
            text=f"Claim [{claim.claim_type}] {claim.value_raw or claim.date_raw} "
            f"{claim.place_raw} (status {claim.status}, "
            f"confidence {claim.confidence})",
            created_at=claim.created_at.isoformat(),
        )
    ]
    for detail in citations_module.claim_citation_detail(store, claim_id):
        evidence = (
            f", evidence {detail.evidence.file_path}"
            if detail.evidence is not None
            else ""
        )
        entries.append(
            LogEntry(
                kind="citation",
                text=f"Citation: {detail.source.title}"
                f"{' p. ' + detail.citation.page if detail.citation.page else ''}"
                f"{': ' + detail.citation.quote if detail.citation.quote else ''}"
                f"{evidence}",
                created_at=detail.citation.created_at.isoformat(),
            )
        )
    for row in store.list_audit(entity_type="claim", entity_id=claim_id, limit=200):
        entries.append(
            LogEntry(
                kind="audit",
                text=f"Audit: {row.actor} {row.action}",
                created_at=row.timestamp.isoformat(),
            )
        )
    entries.sort(key=lambda e: e.created_at)
    return entries


def export_log_markdown(
    store: TreeStore,
    *,
    person_id: str | None = None,
    claim_id: str | None = None,
) -> str:
    """The research log as Markdown (FR-I4).

    Exactly one of ``person_id`` / ``claim_id``. A person log lists
    the person's tasks, hypotheses, findings, and claim audit rows;
    a fact log lists the claim, its citations, and its audit rows.
    """
    if (person_id is None) == (claim_id is None):
        raise ValueError("give exactly one of person_id / claim_id")
    if person_id is not None:
        person = store.get_person(person_id)
        if person is None:
            raise ValueError(f"no such person: {person_id}")
        from genealogy_agent.tree.distance import person_display_name

        title = f"# Research log — {person_display_name(person)}"
        entries = person_log(store, person_id)
    else:
        assert claim_id is not None
        claim = store.get_claim(claim_id)
        if claim is None:
            raise ValueError(f"no such claim: {claim_id}")
        title = f"# Research log — claim {claim.claim_type} ({claim.id})"
        entries = fact_log(store, claim_id)
    lines = [title, ""]
    if not entries:
        lines.append("_No research logged yet._")
    for entry in entries:
        lines.append(f"- **{entry.kind}** ({entry.created_at}): {entry.text}")
    return "\n".join(lines) + "\n"


def list_claims_with_citations(store: TreeStore, claim: Claim) -> list[str]:
    """Source titles cited by one claim (helper for the person view)."""
    return [
        detail.source.title
        for detail in citations_module.claim_citation_detail(store, claim.id)
    ]
