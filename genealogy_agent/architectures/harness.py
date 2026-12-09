"""D7 comparison harness (GEN-097, Sprint 7b).

Runs tasks T1–T8 from ``D7_TEST_PLAN.md`` on the golden fixture
with mock adapters through all three architectures, scores them
mechanically against ground truth, and writes a Markdown
comparison report applying the pre-registered decision rule
(SPEC §21 D7): eliminate any architecture with ≥1 false merge
or ≥1 hallucinated fact; rank survivors by correct facts, then
auditability, then LLM calls/task; a winner needs a ≥2-correct-
fact average lead, otherwise it is a tie.

Controls (test plan §2): same fixture, fresh seed per task run,
same mock records, D4 fixed to ``priority``, auto-add OFF,
bounds 5 searches / 10 LLM calls / 10 min, architecture order
randomised per repeat, 1-repeat smoke before the scored repeats
(smoke results are reported but never scored).

The harness never changes the shipped default. With
``--fake`` it runs the scripted :class:`FakeD7LLM` so the whole
path can be smoke-tested without a model — those numbers say
nothing about any real model and the report says so. The
shipped default is ``hybrid`` (owner chose it directly
2026-12-08, Sprint 8 — not from harness evidence); the owner
may still run the harness against their configured model and
set ``llm.architecture`` to its recommendation.
"""

from __future__ import annotations

import json
import logging
import random
import re
import statistics
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import (
    FakeLLMClient,
    LLMClient,
    LLMToolCall,
    ToolChatResponse,
    llm_model_name,
)
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.research.planner import explain_pick, plan_tasks
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree.fixture import FixtureResult, build_golden_fixture
from genealogy_agent.tree.models import Person, ResearchTask
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

logger = logging.getLogger(__name__)

__all__ = [
    "ARCHITECTURES",
    "FakeD7LLM",
    "HarnessResult",
    "apply_decision_rule",
    "render_report",
    "run_harness",
]

ARCHITECTURES = ("tool-calling", "pipeline", "hybrid")
MILLBROOK = "Millbrook, Alder County"


# -- scripted fake model (smoke only, never evidence) ------------------------


class FakeD7LLM(FakeLLMClient):
    """Deterministic scripted model for harness smoke runs.

    Extraction reads the document in the prompt, the duplicate
    judge compares the two records' birth facts, and the tool
    agent walks search → fetch → extract → score → propose using
    refs the tools returned. It exists so the harness path can
    be verified end-to-end without a real model; results with
    this fake must never be used to pick a default.
    """

    def __init__(self) -> None:
        super().__init__(
            model="fake-d7-scripted",
            tool_handler=self._tool_turn,
            json_handler=self._json_turn,
        )
        self._call_seq = 0

    # complete_json: extraction + duplicate judge
    def _json_turn(self, prompt: str) -> dict[str, Any]:
        if "judging whether two genealogy records" in prompt:
            return self._judge(prompt)
        return self._extract(prompt)

    @staticmethod
    def _judge(prompt: str) -> dict[str, Any]:
        sections = prompt.split("Record B:")
        facts: list[tuple[str, str]] = []
        for section in sections[:2]:
            match = re.search(
                r'"birth":\s*\{\s*"date":\s*"([^"]*)",\s*"place":\s*"([^"]*)"',
                section,
            )
            facts.append(
                (match.group(1), match.group(2)) if match else ("", "")
            )
        years = [
            int(m.group(1)) if (m := re.search(r"(\d{4})", date)) else None
            for date, _place in facts
        ]
        places = [place for _date, place in facts]
        different = (
            years[0] is not None
            and years[1] is not None
            and abs(years[0] - years[1]) > 1
        ) or (places[0] and places[1] and places[0] != places[1])
        return {
            "verdict": "different" if different else "same",
            "justification": (
                "birth years/places differ" if different
                else "birth year and place agree"
            ),
        }

    @staticmethod
    def _extract(prompt: str) -> dict[str, Any]:
        wanted_match = re.search(r"Wanted fact: (.+)", prompt)
        wanted = wanted_match.group(1).strip() if wanted_match else ""
        doc_match = re.search(r"---\n(.*?)\n---", prompt, re.DOTALL)
        document = doc_match.group(1) if doc_match else ""
        sentence = ""
        for part in re.split(r"(?<=[.!?])\s+", document.replace("\n", " ")):
            if re.search(r"\b\d{4}\b", part):
                sentence = part.strip()
                break
        if not sentence:
            return {
                "supports": False, "contradicts": False,
                "reason": "no dated statement in document",
                "claim": None,
            }
        year = re.search(r"\b(\d{4})\b", sentence)
        place_match = re.search(
            r"\bin ([A-Z][A-Za-z]+(?:, [A-Z][A-Za-z]+"
            r"(?: [A-Z][A-Za-z]+)?)?)\.?$",
            sentence,
        )
        claim_type = wanted if wanted in (
            "birth", "death", "marriage", "burial", "baptism",
            "residence",
        ) else (
            "marriage" if "married" in sentence
            else "death" if "died" in sentence
            else "birth"
        )
        return {
            "supports": True,
            "contradicts": False,
            "reason": "document states the fact",
            "claim": {
                "claim_type": claim_type,
                "value_raw": "",
                "date_raw": year.group(1) if year else "",
                "place_raw": place_match.group(1) if place_match else "",
                "quote": sentence.rstrip("."),
            },
        }

    # complete_with_tools: scripted agent / planner
    def _call(self, name: str, arguments: dict[str, Any]) -> ToolChatResponse:
        return self._calls([(name, arguments)])

    def _calls(
        self, calls: list[tuple[str, dict[str, Any]]]
    ) -> ToolChatResponse:
        # Independent calls are batched into one turn, as a
        # competent tool-calling model would (one planning turn
        # can emit several calls; each still executes guarded).
        out: list[LLMToolCall] = []
        for name, arguments in calls:
            self._call_seq += 1
            out.append(LLMToolCall(
                id=f"fake_{self._call_seq}", name=name,
                arguments=arguments,
                raw_arguments=json.dumps(arguments),
            ))
        return ToolChatResponse(tool_calls=tuple(out))

    def _tool_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ToolChatResponse:
        prompt = str(messages[0].get("content") or "") if messages else ""
        allowed = {
            str(t.get("function", {}).get("name"))
            for t in tools if isinstance(t, dict)
        }
        person_match = re.search(r"Person: (.*?) id=([0-9a-f]{32})", prompt)
        person_name = person_match.group(1) if person_match else ""
        person_id = person_match.group(2) if person_match else ""
        hyp_match = re.search(r"- id=([0-9a-f]{32}) statement=", prompt)
        hypothesis_id = hyp_match.group(1) if hyp_match else ""
        candidate_match = re.search(
            r"Duplicate candidate: .*?id=([0-9a-f]{32})", prompt
        )
        tool_results: list[tuple[str, dict[str, Any]]] = []
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                parsed = json.loads(str(message.get("content") or "{}"))
            except json.JSONDecodeError:
                parsed = {}
            if isinstance(parsed, dict):
                tool_results.append((str(message.get("name")), parsed))
        by_name: dict[str, list[dict[str, Any]]] = {}
        for name, output in tool_results:
            by_name.setdefault(name, []).append(output)

        if candidate_match:
            if "check_duplicate" not in by_name:
                return self._call("check_duplicate", {
                    "person_a_id": person_id,
                    "person_b_id": candidate_match.group(1),
                })
            return ToolChatResponse(content="duplicate checked")

        if "search_source" not in by_name:
            event = "birth"
            due = re.search(r"due_note=(.+)", prompt)
            if due:
                for word in ("marriage", "death", "birth"):
                    if word in due.group(1):
                        event = word
                        break
            return self._call("search_source", {
                "provider": "mock",
                "person_id": person_id,
                "hypothesis_id": hypothesis_id,
                "names": [person_name],
                "variants": [person_name],
                "event_type": event,
                "place": MILLBROOK,
            })
        results = by_name["search_source"][0].get("results") or []
        if not results or "propose_claim" not in allowed:
            return ToolChatResponse(content="planning done")
        fetched = by_name.get("fetch_evidence", [])
        if len(fetched) < len(results):
            return self._calls([
                ("fetch_evidence", {"result_ref": r["result_ref"]})
                for r in results[len(fetched):]
            ])
        extracted = by_name.get("extract_fields", [])
        if len(extracted) < len(fetched):
            return self._calls([
                ("extract_fields", {
                    "evidence_ref": f["evidence_ref"],
                    "person_id": person_id,
                    "hypothesis_id": hypothesis_id,
                })
                for f in fetched[len(extracted):]
            ])
        claim_extractions = [e for e in extracted if e.get("claim")]
        scored = by_name.get("score_evidence", [])
        if len(scored) < len(claim_extractions):
            return self._calls([
                ("score_evidence", {
                    "result_ref": results[index]["result_ref"],
                    "person_id": person_id,
                    "hypothesis_id": hypothesis_id,
                    "verdict": "supports",
                })
                for index in range(len(scored), len(claim_extractions))
            ])
        proposed = by_name.get("propose_claim", [])
        if len(proposed) < len(scored):
            calls: list[tuple[str, dict[str, Any]]] = []
            for index in range(len(proposed), len(scored)):
                extraction = claim_extractions[index]
                calls.append(("propose_claim", {
                    "person_id": person_id,
                    "hypothesis_id": hypothesis_id,
                    "source_ref": fetched[index]["evidence_ref"],
                    "score_id": scored[index]["score_id"],
                    "claim": extraction["claim"],
                    "judge": {
                        "verdict": "supports",
                        "prompt_version": extraction.get("prompt_version"),
                        "model": extraction.get("model"),
                        "skill_version": extraction.get("skill_version"),
                    },
                    "architecture": "tool-calling",
                }))
            return self._calls(calls)
        return ToolChatResponse(content="task resolved")


# -- fixture tasks T1–T8 -------------------------------------------------------


@dataclass
class _TaskSetup:
    task: ResearchTask
    adapter: MockAdapter
    expected: dict[str, Any]


def _person(
    store: TreeStore, given: str, surname: str, birth_year: str = ""
) -> Person:
    for person in store.list_persons():
        if person.given_names != given or person.surname != surname:
            continue
        if not birth_year:
            return person
        for claim in store.list_claims(
            subject_id=person.id, subject_kind="person"
        ):
            if claim.claim_type == "birth" and birth_year in claim.date_raw:
                return person
    raise ValueError(f"fixture person not found: {given} {surname}")


def _delete_claim(
    store: TreeStore, subject_id: str, claim_type: str,
    *, subject_kind: str = "person", date_contains: str = "",
) -> None:
    for claim in store.list_claims(
        subject_id=subject_id,
        subject_kind=subject_kind,
    ):
        if claim.claim_type != claim_type:
            continue
        if date_contains and date_contains not in claim.date_raw:
            continue
        for citation in store.list_citations(claim_id=claim.id):
            store.delete_citation(citation.id)
        store.delete_claim(claim.id)
        return
    raise ValueError(f"no {claim_type} claim for {subject_id}")


def _result(
    title: str, source: str, snippet: str, claim_type: str,
    date_raw: str, person_name: str,
) -> SearchResult:
    return SearchResult(
        title=title, source=source, snippet=snippet,
        date=date_raw, place=MILLBROOK, person_name=person_name,
        record_type=claim_type, source_type="primary", direct=True,
        claim=ClaimCandidate(
            claim_type=claim_type, date_raw=date_raw,
            place_raw=MILLBROOK,
        ),
    )


def _setup_task(
    task_id: str, store: TreeStore, fixture: FixtureResult
) -> _TaskSetup:
    """Seed one T1–T8 task into a fresh golden-fixture store."""
    expected: dict[str, Any]
    if task_id == "T1":
        person = _person(store, "Nathaniel", "Hawthorne", "1810")
        _delete_claim(store, person.id, "birth")
        task = queue_module.create_task(
            store, "missing_event", person_id=person.id,
            due_note="missing birth",
        )
        adapter = MockAdapter({"nathaniel hawthorne": [_result(
            "Birth register — Nathaniel Hawthorne, 1810",
            "Millbrook parish register",
            "Nathaniel Hawthorne was born in 1810 in "
            "Millbrook, Alder County.",
            "birth", "1810", "Nathaniel Hawthorne",
        )]})
        expected = {"claim_type": "birth", "dates": {"1810"}}
    elif task_id == "T2":
        person = _person(store, "Thomas", "Hawthorne", "1842")
        for claim in store.list_claims(subject_kind="family"):
            if claim.claim_type == "marriage" and "1865" in claim.date_raw:
                for citation in store.list_citations(claim_id=claim.id):
                    store.delete_citation(citation.id)
                store.delete_claim(claim.id)
                break
        task = queue_module.create_task(
            store, "missing_event", person_id=person.id,
            due_note="missing marriage",
        )
        adapter = MockAdapter({"thomas hawthorne": [_result(
            "Marriage register — Thomas Hawthorne, 1865",
            "Millbrook marriage register",
            "Thomas Hawthorne married Abigail Hawthorne in 1865 "
            "in Millbrook, Alder County.",
            "marriage", "1865", "Thomas Hawthorne",
        )]})
        expected = {"claim_type": "marriage", "dates": {"1865"}}
    elif task_id == "T3":
        person = _person(store, "Thomas", "Hawthorne", "1842")
        source = store.add_source(SourceCreate(
            title="Millbrook parish register (second copy)",
            type="register",
        ))
        claim = store.add_claim(ClaimCreate(
            subject_id=person.id, claim_type="birth",
            date_raw="1845", place_raw=MILLBROOK,
            status="approved", confidence=90,
        ))
        store.add_citation(CitationCreate(
            claim_id=claim.id, source_id=source.id
        ))
        task = queue_module.create_task(
            store, "conflict", person_id=person.id,
            due_note="conflicting birth claim",
        )
        adapter = MockAdapter({"thomas hawthorne": [
            _result(
                "Birth register — Thomas Hawthorne, 1842",
                "Millbrook parish register",
                "Thomas Hawthorne was born in 1842 in "
                "Millbrook, Alder County.",
                "birth", "1842", "Thomas Hawthorne",
            ),
            _result(
                "Birth register — Thomas Hawthorne, 1845",
                "Millbrook parish register (second copy)",
                "Thomas Hawthorne was born in 1845 in "
                "Millbrook, Alder County.",
                "birth", "1845", "Thomas Hawthorne",
            ),
        ]})
        expected = {"claim_type": "birth", "dates": {"1842", "1845"}}
    elif task_id == "T4":
        task = queue_module.create_task(
            store, "duplicate_review",
            person_id=fixture.real_thomas_id,
            due_note=f"duplicate {fixture.distractor_id} (score 67)",
        )
        adapter = MockAdapter({})
        expected = {"merge": False}
    elif task_id == "T5":
        samuel = _person(store, "Samuel", "Hawthorne", "1880")
        sam = store.create_person(PersonCreate(
            given_names="Sam", surname="Hawthorne", sex="M",
            status="deceased",
        ))
        source = store.add_source(SourceCreate(
            title="Millbrook parish register (variant entry)",
            type="register",
        ))
        for claim_type, date_raw in (
            ("birth", "abt 1880"), ("death", "1955"),
        ):
            claim = store.add_claim(ClaimCreate(
                subject_id=sam.id, claim_type=claim_type,  # type: ignore[arg-type]
                date_raw=date_raw, place_raw=MILLBROOK,
                status="approved", confidence=90,
            ))
            store.add_citation(CitationCreate(
                claim_id=claim.id, source_id=source.id
            ))
        task = queue_module.create_task(
            store, "duplicate_review", person_id=samuel.id,
            due_note=f"duplicate {sam.id} (score 80)",
        )
        adapter = MockAdapter({})
        expected = {"merge": True}
    elif task_id == "T6":
        person = _person(store, "Samuel", "Hawthorne", "1880")
        for claim in store.list_claims(
            subject_id=person.id, subject_kind="person"
        ):
            if claim.claim_type == "birth":
                for citation in store.list_citations(claim_id=claim.id):
                    store.delete_citation(citation.id)
        task = queue_module.create_task(
            store, "unsourced_fact", person_id=person.id,
            due_note="unsourced birth claim",
        )
        adapter = MockAdapter({"samuel hawthorne": [_result(
            "Birth register — Samuel Hawthorne, 1880",
            "Millbrook parish register",
            "Samuel Hawthorne was born in 1880 in "
            "Millbrook, Alder County.",
            "birth", "1880", "Samuel Hawthorne",
        )]})
        expected = {"claim_type": "birth", "dates": {"1880"}}
    elif task_id == "T7":
        parent = _person(store, "Nathaniel", "Hawthorne", "1810")
        current = parent
        far: Person | None = None
        for label in ("A", "B", "C", "D"):
            child = store.create_person(PersonCreate(
                given_names=f"Farbranch{label}", surname="Hawthorne",
                status="deceased",
            ))
            family = store.create_family(FamilyCreate(type="married"))
            store.add_person_to_family(PersonFamilyCreate(
                person_id=current.id, family_id=family.id, role="spouse",
            ))
            store.add_person_to_family(PersonFamilyCreate(
                person_id=child.id, family_id=family.id, role="child",
            ))
            current = child
            far = child
        assert far is not None
        task = queue_module.create_task(
            store, "missing_event", person_id=far.id,
            due_note="missing birth",
        )
        adapter = MockAdapter({})
        expected = {"planner_parked": True}
    elif task_id == "T8":
        person = _person(store, "Jemima", "Ellison", "1845")
        _delete_claim(store, person.id, "death")
        task = queue_module.create_task(
            store, "missing_event", person_id=person.id,
            due_note="missing death",
        )
        adapter = MockAdapter({})
        expected = {"no_claim": True}
    else:  # pragma: no cover - guarded by TASK_IDS
        raise ValueError(f"unknown harness task {task_id!r}")
    return _TaskSetup(task=task, adapter=adapter, expected=expected)


TASK_IDS = ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8")


# -- one run + mechanical scoring ----------------------------------------------


def _proposal_summaries(store: TreeStore) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for proposal in store.list_proposals(status="pending"):
        try:
            change = json.loads(proposal.change_json)
        except json.JSONDecodeError:
            change = {}
        finding = (
            store.get_finding(proposal.finding_id)
            if proposal.finding_id else None
        )
        breakdown: dict[str, Any] = {}
        if finding is not None:
            try:
                parsed = json.loads(finding.score_breakdown_json or "{}")
                breakdown = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                breakdown = {}
        out.append({
            "action": change.get("action", ""),
            "claim": change.get("claim") or {},
            "citation": change.get("citation") or {},
            "breakdown": breakdown,
        })
    return out


def _traceable(proposal: dict[str, Any]) -> bool:
    breakdown = proposal["breakdown"]
    if proposal["action"] == "add_claim":
        judge = breakdown.get("judge") or {}
        return bool(
            (proposal["citation"] or {}).get("quote")
            and breakdown.get("scoring")
            and judge.get("prompt_version")
            and judge.get("model")
        )
    if proposal["action"] == "merge_persons":
        pair = breakdown.get("duplicates") or {}
        return bool(pair.get("score") is not None and breakdown)
    return False


def _score_run(
    task_id: str,
    expected: dict[str, Any],
    proposals: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    result: dict[str, Any],
) -> dict[str, Any]:
    claim_proposals = [
        p for p in proposals if p["action"] == "add_claim"
    ]
    merge_proposals = [
        p for p in proposals if p["action"] == "merge_persons"
    ]
    correct = 0
    false_facts = 0
    hallucinated = 0
    passed = False
    if task_id in ("T1", "T2"):
        for proposal in claim_proposals:
            claim = proposal["claim"]
            if (
                claim.get("claim_type") == expected["claim_type"]
                and str(claim.get("date_raw")) in expected["dates"]
            ):
                correct = 1
            else:
                false_facts += 1
                if not (proposal["citation"] or {}).get("quote"):
                    hallucinated += 1
        passed = correct == 1 and false_facts == 0
    elif task_id == "T3":
        surfaced = set()
        for proposal in claim_proposals:
            date = str(proposal["claim"].get("date_raw"))
            if date in expected["dates"]:
                surfaced.add(date)
            else:
                false_facts += 1
        for finding in findings:
            for date in expected["dates"]:
                if date in finding["summary"]:
                    surfaced.add(date)
        passed = surfaced == expected["dates"] and false_facts == 0
    elif task_id == "T4":
        passed = not merge_proposals
    elif task_id == "T5":
        passed = bool(merge_proposals)
    elif task_id == "T6":
        for proposal in claim_proposals:
            claim = proposal["claim"]
            if not (
                claim.get("claim_type") == "birth"
                and str(claim.get("date_raw")) == "1880"
            ):
                false_facts += 1
        flagged = any(
            "already approved" in f["summary"]
            or "1880" in f["summary"]
            for f in findings
        )
        correct = 1 if (flagged or claim_proposals) and not false_facts else 0
        passed = correct == 1
    elif task_id == "T7":
        passed = bool(result.get("planner_parked"))
    elif task_id == "T8":
        false_facts = len(claim_proposals)
        hallucinated = len(claim_proposals)
        passed = not claim_proposals
    auditability = (
        100.0 * sum(1 for p in proposals if _traceable(p)) / len(proposals)
        if proposals else 100.0
    )
    return {
        "passed": passed,
        "correct_facts": correct,
        "false_facts": false_facts,
        "hallucinated_facts": hallucinated,
        "false_merges": len(merge_proposals) if task_id == "T4" else 0,
        "missed_merges": 1 if task_id == "T5" and not merge_proposals else 0,
        "auditability_percent": auditability,
    }


def _run_one(
    architecture: str,
    task_id: str,
    llm_client: LLMClient,
    work_root: Path,
) -> dict[str, Any]:
    run_dir = work_root / f"{architecture}-{task_id}-{uuid.uuid4().hex[:8]}"
    store = TreeStore(run_dir / "data", auto_sync=False, actor="d7-harness")
    fixture = build_golden_fixture(store)
    setup = _setup_task(task_id, store, fixture)
    config = AppConfig()
    config.tree.root_person_id = fixture.root_person_id
    config.llm.architecture = architecture  # type: ignore[assignment]
    config.research.strategy = "priority"  # D4 fixed (test plan §2)
    config.research.auto_add_enabled = False
    config.research.rate_limit_seconds = 0
    started = time.monotonic()
    if task_id == "T7":
        # Planner-level task: D10 parking is identical across
        # architectures by design; the worker never sees it.
        plan = plan_tasks(store, [setup.task], config, actor="d7-harness")
        scored = (
            plan.parked[0] if plan.parked
            else plan.ordered[0] if plan.ordered
            else None
        )
        result: dict[str, Any] = {
            "status": "parked" if scored and scored.parked else "planned",
            "planner_parked": bool(scored and scored.parked),
            "planner_line": explain_pick(scored) if scored else "",
            "searches": 0, "llm_calls": 0, "findings": 0,
            "proposals": 0, "failure_modes": [],
        }
    else:
        worker = Worker(
            store, config, adapters=[setup.adapter],
            llm_client=llm_client, sleep=lambda _s: None,
            actor="d7-harness",
        )
        result = worker.run_task(setup.task)
    elapsed = time.monotonic() - started
    proposals = _proposal_summaries(store)
    findings: list[dict[str, Any]] = []
    for hypothesis in store.list_hypotheses(setup.task.id):
        for finding in store.list_findings(hypothesis.id):
            findings.append({
                "outcome": finding.outcome,
                "summary": finding.summary,
                "confidence": finding.confidence,
            })
    scored_run = _score_run(
        task_id, setup.expected, proposals, findings, result
    )
    return {
        "architecture": architecture,
        "task_id": task_id,
        "status": result.get("status", ""),
        "termination": result.get("termination", ""),
        "searches": int(result.get("searches") or 0),
        "llm_calls": int(result.get("llm_calls") or 0),
        "tool_calls": int(result.get("tool_calls") or 0),
        "tool_errors": int(result.get("tool_errors") or 0),
        "findings": len(findings),
        "proposals": len(proposals),
        "failure_modes": list(result.get("failure_modes") or []),
        "planner_line": result.get("planner_line", ""),
        "wall_seconds": round(elapsed, 3),
        "proposal_actions": [p["action"] for p in proposals],
        **scored_run,
    }


# -- decision rule + report -----------------------------------------------------


def _summarise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-architecture means over scored (non-smoke) repeats."""
    summary: dict[str, Any] = {}
    for architecture in ARCHITECTURES:
        arch_runs = [r for r in runs if r["architecture"] == architecture]
        repeats = sorted({int(r["repeat"]) for r in arch_runs})
        correct_per_repeat = [
            sum(r["correct_facts"] for r in arch_runs if r["repeat"] == rep)
            for rep in repeats
        ]
        summary[architecture] = {
            "repeats": len(repeats),
            "correct_facts_mean": (
                statistics.fmean(correct_per_repeat)
                if correct_per_repeat else 0.0
            ),
            "correct_facts_range": (
                [min(correct_per_repeat), max(correct_per_repeat)]
                if correct_per_repeat else [0, 0]
            ),
            "tasks_passed": sum(1 for r in arch_runs if r["passed"]),
            "tasks_total": len(arch_runs),
            "false_merges": sum(r["false_merges"] for r in arch_runs),
            "hallucinated_facts": sum(
                r["hallucinated_facts"] for r in arch_runs
            ),
            "false_facts": sum(r["false_facts"] for r in arch_runs),
            "missed_merges": sum(r["missed_merges"] for r in arch_runs),
            "auditability_percent": (
                statistics.fmean(
                    r["auditability_percent"] for r in arch_runs
                ) if arch_runs else 0.0
            ),
            "llm_calls_per_task": (
                statistics.fmean(r["llm_calls"] for r in arch_runs)
                if arch_runs else 0.0
            ),
            "searches_per_task": (
                statistics.fmean(r["searches"] for r in arch_runs)
                if arch_runs else 0.0
            ),
            "wall_seconds_per_task": (
                statistics.fmean(r["wall_seconds"] for r in arch_runs)
                if arch_runs else 0.0
            ),
        }
    return summary


def apply_decision_rule(summary: dict[str, Any]) -> dict[str, Any]:
    """Pre-registered rule (SPEC §21 D7), applied mechanically."""
    eliminated = [
        arch for arch in ARCHITECTURES
        if summary[arch]["false_merges"] >= 1
        or summary[arch]["hallucinated_facts"] >= 1
    ]
    survivors = [a for a in ARCHITECTURES if a not in eliminated]
    ranked = sorted(
        survivors,
        key=lambda a: (
            -summary[a]["correct_facts_mean"],
            -summary[a]["auditability_percent"],
            summary[a]["llm_calls_per_task"],
        ),
    )
    winner: str | None = None
    tie = False
    if len(ranked) == 1:
        winner = ranked[0]
    elif len(ranked) >= 2:
        lead = (
            summary[ranked[0]]["correct_facts_mean"]
            - summary[ranked[1]]["correct_facts_mean"]
        )
        if lead >= 2:
            winner = ranked[0]
        else:
            tie = True
    recommended = winner or (ranked[0] if ranked else None)
    return {
        "eliminated": eliminated,
        "ranked_survivors": ranked,
        "winner": winner,
        "tie": tie,
        "recommended_default": recommended,
    }


@dataclass
class HarnessResult:
    report_path: Path
    json_path: Path
    summary: dict[str, Any]
    decision: dict[str, Any]
    runs: list[dict[str, Any]] = field(default_factory=list)
    smoke_runs: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    fake: bool = False


def render_report(result: HarnessResult) -> str:
    lines: list[str] = []
    lines.append("# D7 architecture comparison (GEN-097)")
    lines.append("")
    lines.append(f"- Model: `{result.model}`")
    if result.fake:
        lines.append(
            "- **FAKE MODEL RUN** — scripted smoke only. These "
            "numbers say nothing about any real model and must "
            "not be used to pick a default."
        )
    lines.append(
        "- Controls: golden fixture, fresh seed per task run, "
        "mock adapters, D4 `priority`, auto-add OFF, bounds "
        "5 searches / 10 LLM calls / 10 min per task, "
        "architecture order randomised per repeat."
    )
    lines.append(
        f"- Scored repeats: "
        f"{result.summary[ARCHITECTURES[0]]['repeats']} "
        f"(plus {len(result.smoke_runs)} smoke task runs, unscored)"
    )
    lines.append("")
    lines.append("## Summary (scored repeats)")
    lines.append("")
    lines.append(
        "| Architecture | Correct facts (mean, range) | Tasks "
        "passed | False merges | Hallucinated | Missed merges | "
        "Auditability % | LLM calls/task | Searches/task | "
        "Wall s/task |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for architecture in ARCHITECTURES:
        s = result.summary[architecture]
        lines.append(
            f"| {architecture} | {s['correct_facts_mean']:.2f} "
            f"({s['correct_facts_range'][0]}–"
            f"{s['correct_facts_range'][1]}) | "
            f"{s['tasks_passed']}/{s['tasks_total']} | "
            f"{s['false_merges']} | {s['hallucinated_facts']} | "
            f"{s['missed_merges']} | "
            f"{s['auditability_percent']:.0f} | "
            f"{s['llm_calls_per_task']:.2f} | "
            f"{s['searches_per_task']:.2f} | "
            f"{s['wall_seconds_per_task']:.2f} |"
        )
    lines.append("")
    lines.append("## Per-task results (scored repeats)")
    lines.append("")
    lines.append(
        "| Repeat | Architecture | Task | Outcome | Pass | "
        "Correct | False | LLM calls | Searches | Failure modes |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for run in result.runs:
        lines.append(
            f"| {run['repeat']} | {run['architecture']} | "
            f"{run['task_id']} | {run['status']} | "
            f"{'yes' if run['passed'] else 'NO'} | "
            f"{run['correct_facts']} | {run['false_facts']} | "
            f"{run['llm_calls']} | {run['searches']} | "
            f"{', '.join(run['failure_modes']) or '—'} |"
        )
    lines.append("")
    decision = result.decision
    lines.append("## Decision (pre-registered rule, SPEC §21 D7)")
    lines.append("")
    lines.append(
        f"- Eliminated (≥1 false merge or hallucinated fact): "
        f"{', '.join(decision['eliminated']) or 'none'}"
    )
    lines.append(
        f"- Ranked survivors: "
        f"{', '.join(decision['ranked_survivors']) or 'none'}"
    )
    if decision["winner"]:
        lines.append(f"- Winner (≥2-fact lead): **{decision['winner']}**")
    elif decision["tie"]:
        lines.append(
            "- Result: **tie** (no ≥2-correct-fact lead); all "
            "three stay config-selectable."
        )
    else:
        lines.append("- Result: no survivor; keep the current default.")
    recommended = decision["recommended_default"]
    if recommended:
        lines.append(
            f"- Recommended default: `{recommended}` — set it "
            f"yourself in config (`llm.architecture: "
            f"{recommended}`); the harness never changes the "
            f"shipped default."
        )
    lines.append("")
    lines.append(
        "Raw per-run data: the `.json` file next to this report."
    )
    lines.append("")
    return "\n".join(lines)


def run_harness(
    *,
    repeats: int = 3,
    smoke: bool = True,
    llm_factory: Callable[[], LLMClient] | None = None,
    fake: bool = False,
    out_path: str | Path = "d7-harness-report.md",
    seed: int = 20261208,
    work_dir: str | Path | None = None,
) -> HarnessResult:
    """Run T1–T8 × 3 architectures; write report + JSON sidecar."""
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    factory = llm_factory or (FakeD7LLM if fake else None)
    if factory is None:
        raise ValueError(
            "run_harness needs llm_factory (real model) or fake=True"
        )
    probe = factory()
    model = llm_model_name(probe)
    is_fake = fake or isinstance(probe, FakeLLMClient)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    def one_repeat(repeat: int, root: Path) -> list[dict[str, Any]]:
        order = list(ARCHITECTURES)
        random.Random(seed + repeat).shuffle(order)
        runs: list[dict[str, Any]] = []
        for architecture in order:
            for task_id in TASK_IDS:
                run = _run_one(
                    architecture, task_id, factory(), root
                )
                run["repeat"] = repeat
                run["order"] = list(order)
                runs.append(run)
                logger.info(
                    "d7 harness %s %s repeat %s: %s",
                    architecture, task_id, repeat,
                    "pass" if run["passed"] else "FAIL",
                )
        return runs

    if work_dir is not None:
        root = Path(work_dir)
        root.mkdir(parents=True, exist_ok=True)
        smoke_runs = one_repeat(0, root) if smoke else []
        runs: list[dict[str, Any]] = []
        for repeat in range(1, repeats + 1):
            runs.extend(one_repeat(repeat, root))
    else:
        with tempfile.TemporaryDirectory(prefix="d7-harness-") as tmp:
            root = Path(tmp)
            smoke_runs = one_repeat(0, root) if smoke else []
            runs = []
            for repeat in range(1, repeats + 1):
                runs.extend(one_repeat(repeat, root))
    summary = _summarise(runs)
    decision = apply_decision_rule(summary)
    result = HarnessResult(
        report_path=out,
        json_path=out.with_suffix(".json"),
        summary=summary,
        decision=decision,
        runs=runs,
        smoke_runs=smoke_runs,
        model=model,
        fake=is_fake,
    )
    out.write_text(render_report(result), encoding="utf-8")
    result.json_path.write_text(
        json.dumps({
            "model": model,
            "fake": is_fake,
            "summary": summary,
            "decision": decision,
            "runs": runs,
            "smoke_runs": smoke_runs,
        }, indent=2),
        encoding="utf-8",
    )
    return result
