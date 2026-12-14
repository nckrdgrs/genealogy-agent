"""Local web UI (GEN-110–114, D9, SPEC §13).

A FastAPI app that binds **127.0.0.1 only** (see ``server.py``) — no
public exposure, no auth in v1 (documented on every page: anyone on
this machine can reach it, no one else can).

Pages:

- ``/queue`` — review queue (GEN-111): person, proposed change
  (diff), evidence links, confidence + score breakdown, conflicts,
  distance from approved evidence (D10); filters by status / person /
  confidence; review forms (GEN-112).
- ``/person/{id}`` — one person, read-only (GEN-114): claims with
  status, source, confidence, evidence links. No editing of facts
  directly — edits go through proposals.
- ``/tree`` — tree overview, read-only (GEN-114).
- ``/conflicts`` — direct contradictions, side by side (GEN-032).
- ``/log`` — research log per person / per fact, HTML or Markdown
  (GEN-031).
- ``/audit`` — audit log with Undo buttons (GEN-113).
- ``/runs`` — run reports + manual sprint trigger (GEN-103/104).
- ``/evidence/{id}`` — download one vault file (hash-verified).

Privacy (Sprint 9): ``privacy.include_living`` defaults True, so
living persons are shown. With it false, possibly-living persons
are hidden unless ``?include_living=1`` is passed explicitly.

CSRF (GEN-158): binding 127.0.0.1 stops the network, not the
browser — any website the owner visits could form-POST to this UI
while it runs. Every state-changing POST therefore requires the
per-session CSRF token rendered into the UI's own forms, and
cross-site ``Origin`` / ``Sec-Fetch-Site`` headers are rejected
outright. Tokenless POSTs get 403 and change nothing.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from genealogy_agent.config import AppConfig
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.scoring import confidence_band
from genealogy_agent.runner.reports import list_run_reports, run_report_path
from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree import research_log as research_log_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.distance import approved_evidence_distance, person_display_name
from genealogy_agent.tree.privacy import (
    filter_for_export,
    is_possibly_living,
    living_names_in_text,
    redact_living_names,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import templates

__all__ = ["create_app"]

# Audit actions that cannot be reverted from the UI (see
# ``TreeStore.revert_audit_entry`` — these have their own undo paths
# or are not single-row changes).
_IRREVERSIBLE_ACTIONS = frozenset(
    {
        "revert_audit_entry",
        "merge_persons",
        "gedcom_import",
        "gedcom_import_undone",
        "backup",
        "export",
        "seed",
    }
)


def create_app(
    data_dir: str | Path,
    *,
    cutoff_years: int = 110,
    include_living: bool = False,
    evidence_dir: str | Path | None = None,
    auto_add_threshold: int = 85,
    propose_threshold: int = 60,
    lead_threshold: int = 40,
    app_config: AppConfig | None = None,
    logs_dir: str | Path | None = None,
    runner_factory: Callable[[TreeStore], Any] | None = None,
) -> FastAPI:
    """Build the web UI app for one data directory.

    The band thresholds come from the research config (GEN-063
    defaults: 85 / 60 / 40); they only decide which band label a
    score is shown with.
    """
    data_dir = Path(data_dir)
    seeded = (data_dir / "tree.db").is_file()
    # Config flag wins over the parameter default when an
    # AppConfig is supplied (the CLI path).
    if app_config is not None:
        include_living = include_living or app_config.privacy.include_living
        cutoff_years = app_config.privacy.living_cutoff_years
    store = TreeStore(
        data_dir, auto_sync=True, cutoff_years=cutoff_years,
        include_living=include_living,
        evidence_dir=evidence_dir,
    )
    app = FastAPI(title="Genealogy agent — local review UI")
    app.state.store = store
    app.state.seeded = seeded
    app.state.cutoff_years = cutoff_years
    app.state.include_living = include_living
    # Per-session CSRF token (GEN-158): fresh for every app
    # instance, rendered only into this UI's own forms.
    csrf_token = secrets.token_urlsafe(32)
    app.state.csrf_token = csrf_token
    resolved_logs = (
        Path(logs_dir) if logs_dir is not None
        else Path(app_config.paths.logs_dir) if app_config is not None
        else data_dir.parent / "logs"
    )
    app.state.logs_dir = resolved_logs

    def check_csrf(request: Request, submitted: str) -> None:
        """Reject cross-site / tokenless POSTs (GEN-158)."""
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(status_code=403, detail="cross-site POST rejected")
        origin = request.headers.get("origin")
        if origin:
            host = urlparse(origin).hostname
            if host not in ("127.0.0.1", "localhost", "::1"):
                raise HTTPException(
                    status_code=403, detail="cross-site POST rejected"
                )
        if not submitted or not secrets.compare_digest(submitted, csrf_token):
            raise HTTPException(
                status_code=403, detail="missing or invalid CSRF token"
            )

    def claims_by_person() -> dict[str, list[Any]]:
        grouped: dict[str, list[Any]] = {}
        for claim in store.list_claims():
            grouped.setdefault(claim.subject_id, []).append(claim)
        return grouped

    def living_person_ids() -> set[str]:
        if include_living:
            return set()
        grouped = claims_by_person()
        return {
            person.id
            for person in store.list_persons()
            if is_possibly_living(
                person, grouped.get(person.id, []), cutoff_years=cutoff_years
            )
        }

    def visible_persons(include_living_param: bool) -> list[Any]:
        grouped = claims_by_person()
        return filter_for_export(
            store.list_persons(), grouped,
            include_living=include_living_param or include_living,
            cutoff_years=cutoff_years,
        )

    def clean(text: object, include_living_param: bool = False) -> str:
        """Redact living name forms unless included (config/query)."""
        value = str(text)
        if include_living_param or include_living:
            return value
        variants: dict[str, list[str]] = {}
        for variant in store.list_all_name_variants():
            variants.setdefault(variant.person_id, []).append(variant.value_raw)
        return redact_living_names(
            value, store.list_persons(), claims_by_person(),
            cutoff_years=cutoff_years, variants_by_person=variants,
        )

    def person_name(person_id: str | None) -> str:
        if person_id is None:
            return ""
        person = store.get_person(person_id)
        return person_display_name(person) if person is not None else person_id

    def display_breakdown(breakdown: dict[str, Any]) -> dict[str, Any]:
        """Flatten a stored breakdown for the queue page (GEN-060–063).

        The worker stores ``{"query", "adapter", "date_range",
        "scoring": {...}}``. The scoring part is expanded into
        readable lines; anything else passes through unchanged, so
        older flat breakdowns keep rendering as before.
        """
        out: dict[str, Any] = {}
        for key, value in breakdown.items():
            if key == "duplicates" and isinstance(value, dict):
                # Duplicate-pair breakdown (GEN-070–073): factor
                # scores, the LLM verdict + justification, and the
                # prompt version, flattened like the scoring block.
                out["duplicate score"] = value.get("score", "")
                out["duplicate method"] = value.get("method", "")
                factors = value.get("factors") or {}
                if isinstance(factors, dict):
                    for name, sub in sorted(factors.items()):
                        out[f"duplicate factor {name}"] = sub
                out["duplicate llm verdict"] = (
                    value.get("llm_verdict") or "not run"
                )
                if value.get("llm_justification"):
                    out["duplicate llm justification"] = value[
                        "llm_justification"
                    ]
                if value.get("prompt_version"):
                    out["duplicate prompt"] = value["prompt_version"]
            elif key == "scoring" and isinstance(value, dict):
                out["scoring method"] = value.get("method", "")
                out["score"] = value.get("score", "")
                out["band"] = value.get("band", "")
                weighted = value.get("weighted")
                if isinstance(weighted, dict):
                    for name, row in (weighted.get("factors") or {}).items():
                        if isinstance(row, dict):
                            out[f"factor {name}"] = (
                                f"{row.get('subscore')} "
                                f"(weight {row.get('weight')})"
                            )
                bayesian = value.get("bayesian")
                if isinstance(bayesian, dict):
                    out["bayesian prior"] = bayesian.get("prior", "")
                    out["bayesian posterior"] = bayesian.get("posterior", "")
                if value.get("bayesian_cap"):
                    out["bayesian cap"] = (
                        f"capped from {value.get('capped_from')}"
                    )
            else:
                out[key] = value
        return out

    def finding_info(
        proposal: Any,
    ) -> tuple[int, str, dict[str, Any], list[str]]:
        """(confidence, band, score breakdown, evidence ids) for a proposal."""
        if proposal.finding_id is None:
            return 0, "discard", {}, []
        finding = store.get_finding(proposal.finding_id)
        if finding is None:
            return 0, "discard", {}, []
        try:
            breakdown = json.loads(finding.score_breakdown_json or "{}")
        except json.JSONDecodeError:
            breakdown = {}
        evidence_ids = [finding.evidence_id] if finding.evidence_id else []
        band = confidence_band(
            finding.confidence,
            auto_add_threshold=auto_add_threshold,
            propose_threshold=propose_threshold,
            lead_threshold=lead_threshold,
        )
        return finding.confidence, band, display_breakdown(breakdown), evidence_ids

    @app.get("/", include_in_schema=False)
    def index() -> RedirectResponse:
        return RedirectResponse(url="/queue", status_code=303)

    @app.get("/queue", response_class=HTMLResponse)
    def queue(
        status: str = "pending",
        person: str = "",
        min_confidence: int = 0,
        include_living: bool = False,
        msg: str = "",
    ) -> str:
        if status not in ("pending", "approved", "rejected", "deferred", "all"):
            raise HTTPException(status_code=400, detail=f"unknown status: {status}")
        living = living_person_ids()
        proposals = store.list_proposals(
            status=None if status == "all" else status
        )
        conflicts = conflicts_module.detect_conflicts(store)
        conflict_persons = {
            c.subject_id for c in conflicts if c.subject_kind == "person"
        }
        rows: list[dict[str, Any]] = []
        for proposal in proposals:
            person_id = review_module.proposal_person_id(store, proposal)
            touched = review_module.proposal_person_ids(store, proposal)
            if not include_living and any(pid in living for pid in touched):
                continue
            name = person_name(person_id)
            if person and person.lower() not in name.lower():
                continue
            confidence, band, breakdown, evidence_ids = finding_info(proposal)
            if confidence < min_confidence:
                continue
            distance = (
                approved_evidence_distance(store, person_id)
                if person_id is not None
                else None
            )
            rows.append(
                {
                    "id": proposal.id,
                    "person_id": person_id,
                    "person_name": name,
                    "diff": clean(review_module.proposal_diff(store, proposal), include_living),
                    "evidence_ids": evidence_ids,
                    "confidence": confidence,
                    "band": band,
                    "score_breakdown": {
                        k: clean(v, include_living) if isinstance(v, str) else v
                        for k, v in breakdown.items()
                    },
                    "has_conflict": person_id in conflict_persons,
                    "distance": distance,
                    "status": proposal.status,
                    "review_note": clean(proposal.review_note, include_living),
                }
            )
        conflict_rows = [
            {
                "person_id": c.subject_id,
                "person_name": person_name(c.subject_id),
                "claim_type": c.claim_type,
                "description": clean(c.describe(), include_living),
                "sources": clean("; ".join(
                    sorted(
                        {
                            title
                            for titles in conflicts_module.conflict_sources(
                                store, c
                            ).values()
                            for title in titles
                        }
                    )
                ), include_living),
            }
            for c in conflicts
            if c.subject_kind == "person"
            and (include_living or c.subject_id not in living)
        ]
        # Parked/blocked research tasks with reasons (GEN-173).
        show_living = include_living or app.state.include_living
        task_rows = [
            {
                **row,
                "person_name": clean(
                    row["person_name"] or "", include_living
                ),
                "reason": clean(row["reason"], include_living),
                "hypothesis": clean(
                    row["hypothesis"] or "", include_living
                ),
            }
            for row in queue_module.list_parked_blocked(store)
            if show_living or row["person_id"] not in living
        ]
        return templates.render_queue_page(
            rows,
            conflict_rows,
            task_rows=task_rows,
            status_filter=status,
            person_filter=person,
            min_confidence=min_confidence,
            include_living=include_living or app.state.include_living,
            message=f"Review recorded: {msg}" if msg else "",
            csrf_token=csrf_token,
        )

    @app.post("/proposals/{proposal_id}/review", include_in_schema=False)
    def review_proposal(
        proposal_id: str,
        request: Request,
        action: str = Form(...),
        reason: str = Form(...),
        reviewed_by: str = Form(""),
        edits: str = Form(""),
        csrf_token_form: str = Form("", alias="csrf_token"),
    ) -> RedirectResponse:
        check_csrf(request, csrf_token_form)
        try:
            parsed_edits = json.loads(edits) if edits.strip() else None
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400, detail=f"edits must be JSON: {exc}"
            ) from exc
        try:
            result = review_module.review_action(
                store,
                proposal_id,
                action,
                reason=reason,
                reviewed_by=reviewed_by,
                edits=parsed_edits,
                actor="user",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(
            url=f"/queue?msg={result['status']}", status_code=303
        )

    @app.get("/person/{person_id}", response_class=HTMLResponse)
    def person_page(
        person_id: str, include_living: bool = False
    ) -> str:
        person = store.get_person(person_id)
        if person is None:
            raise HTTPException(status_code=404, detail="no such person")
        grouped = claims_by_person()
        claims = grouped.get(person_id, [])
        private = (
            not include_living
            and not app.state.include_living
            and is_possibly_living(person, claims, cutoff_years=cutoff_years)
        )
        claim_rows = []
        for claim in sorted(claims, key=lambda c: c.created_at):
            sources = [
                (
                    detail.source.title,
                    detail.evidence.id if detail.evidence is not None else "",
                )
                for detail in citations_module.claim_citation_detail(store, claim.id)
            ]
            claim_rows.append(
                {
                    "claim_type": claim.claim_type,
                    "value_raw": clean(claim.value_raw, include_living),
                    "date_raw": claim.date_raw,
                    "place_raw": clean(claim.place_raw, include_living),
                    "status": claim.status,
                    "confidence": claim.confidence,
                    "sources": sources,
                }
            )
        variants = [
            {"variant_type": v.variant_type, "value_raw": v.value_raw}
            for v in store.list_name_variants(person_id)
        ]
        families = []
        for membership in store.list_person_families(person_id):
            family = store.get_family(membership.family_id)
            families.append(
                {
                    "id": membership.family_id,
                    "type": family.type if family is not None else "unknown",
                    "role": membership.role,
                }
            )
        return templates.render_person_page(
            {
                "id": person.id,
                "name": (
                    "[possibly living — private]" if private
                    else person_display_name(person)
                ),
                "sex": person.sex,
                "status": person.status,
            },
            claim_rows,
            families,
            variants,
            private=private,
            include_living=include_living or app.state.include_living,
        )

    @app.get("/tree", response_class=HTMLResponse)
    def tree_page(include_living: bool = False) -> str:
        grouped = claims_by_person()
        rows = []
        for person in visible_persons(include_living):
            claims = grouped.get(person.id, [])
            birth = next(
                (
                    c.date_raw
                    for c in claims
                    if c.claim_type == "birth" and c.status == "preferred"
                ),
                "",
            )
            death = next(
                (
                    c.date_raw
                    for c in claims
                    if c.claim_type == "death" and c.status == "preferred"
                ),
                "",
            )
            rows.append(
                {
                    "id": person.id,
                    "name": person_display_name(person),
                    "birth": birth,
                    "death": death,
                    "status": person.status,
                }
            )
        rows.sort(key=lambda r: r["name"])
        return templates.render_tree_page(
            rows, include_living=include_living or app.state.include_living
        )

    @app.get("/conflicts", response_class=HTMLResponse)
    def conflicts_page(include_living: bool = False) -> str:
        living = living_person_ids()
        rows = []
        for conflict in conflicts_module.detect_conflicts(store):
            if conflict.subject_kind != "person":
                continue
            if conflict.subject_id in living and not include_living:
                continue
            sources = "; ".join(
                sorted(
                    {
                        title
                        for titles in conflicts_module.conflict_sources(
                            store, conflict
                        ).values()
                        for title in titles
                    }
                )
            )
            rows.append(
                {
                    "person_id": conflict.subject_id,
                    "person_name": person_name(conflict.subject_id),
                    "claim_type": conflict.claim_type,
                    "description": conflict.describe(),
                    "sources": sources,
                }
            )
        return templates.render_conflicts_page(rows)

    @app.get("/log", response_class=HTMLResponse)
    def log_page(
        person: str | None = None,
        claim: str | None = None,
        format: str = "html",
        include_living: bool = False,
    ) -> Any:
        # GEN-131: /log had no living gate at all.
        if not include_living and not app.state.include_living:
            living = living_person_ids()
            if person is not None and person in living:
                raise HTTPException(
                    status_code=403,
                    detail="possibly living person; pass ?include_living=1",
                )
            if claim is not None:
                row = store.get_claim(claim)
                if (
                    row is not None and row.subject_kind == "person"
                    and row.subject_id in living
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="claim about a possibly living person; "
                        "pass ?include_living=1",
                    )
        if format == "md":
            text = research_log_module.export_log_markdown(
                store, person_id=person, claim_id=claim
            )
            return PlainTextResponse(
                clean(text, include_living), media_type="text/markdown"
            )
        if person is not None:
            entries = research_log_module.person_log(store, person)
            title = clean(f"Research log — {person_name(person)}", include_living)
            href = f"/log?person={person}&format=md"
        elif claim is not None:
            entries = research_log_module.fact_log(store, claim)
            title = f"Research log — claim {claim}"
            href = f"/log?claim={claim}&format=md"
        else:
            raise HTTPException(
                status_code=400, detail="give ?person=<id> or ?claim=<id>"
            )
        return templates.render_log_page(
            title,
            [
                {"kind": e.kind, "text": clean(e.text, include_living),
                 "created_at": e.created_at}
                for e in entries
            ],
            markdown_href=href,
        )

    @app.get("/evidence/{evidence_id}")
    def evidence_download(evidence_id: str, include_living: bool = False) -> Any:
        row = store.get_evidence(evidence_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such evidence")
        # The file may depict a living person: a citation from a
        # living person's claim keeps it private without the opt-in.
        if not include_living and not app.state.include_living:
            living = living_person_ids()
            for citation in store.list_citations():
                if citation.evidence_id != evidence_id:
                    continue
                claim = store.get_claim(citation.claim_id)
                if (
                    claim is not None
                    and claim.subject_kind == "person"
                    and claim.subject_id in living
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="evidence is linked to a possibly living person; "
                        "pass ?include_living=1",
                    )
        if not include_living and not app.state.include_living:
            texts = [row.original_filename or "", row.extracted_text or ""]
            texts += [
                tr.text or tr.normalised_text or ""
                for tr in store.list_transcriptions(evidence_id)
            ]
            variants: dict[str, list[str]] = {}
            for variant in store.list_all_name_variants():
                variants.setdefault(variant.person_id, []).append(variant.value_raw)
            if living_names_in_text(
                "\n".join(texts), store.list_persons(), claims_by_person(),
                cutoff_years=cutoff_years, variants_by_person=variants,
                include_living=include_living,
            ):
                raise HTTPException(
                    status_code=403,
                    detail="evidence names a possibly living person; "
                    "pass ?include_living=1",
                )
        if not store.verify_evidence(evidence_id):
            raise HTTPException(
                status_code=409, detail="evidence file failed its hash check"
            )
        path = store.evidence_dir / row.file_path
        return FileResponse(
            path,
            media_type=row.mime or "application/octet-stream",
            filename=row.original_filename or row.file_path,
        )

    @app.get("/audit", response_class=HTMLResponse)
    def audit_page() -> str:
        rows = [
            {
                "id": row.id,
                "timestamp": row.timestamp.isoformat(),
                "actor": row.actor,
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "reversible": row.action not in _IRREVERSIBLE_ACTIONS,
            }
            for row in store.list_audit(limit=100)
        ]
        return templates.render_audit_page(rows, csrf_token=csrf_token)

    @app.post("/audit/{audit_id}/undo", include_in_schema=False)
    def undo_audit(
        audit_id: str,
        request: Request,
        csrf_token_form: str = Form("", alias="csrf_token"),
    ) -> RedirectResponse:
        check_csrf(request, csrf_token_form)
        try:
            store.revert_audit_entry(audit_id, actor="user")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(url="/audit", status_code=303)


    @app.get("/runs", response_class=HTMLResponse)
    def runs_page(msg: str = "") -> str:
        rows = [
            {
                "run_id": path.parent.name,
                "modified": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=UTC
                ).isoformat(),
            }
            for path in list_run_reports(resolved_logs)
        ]
        return templates.render_runs_page(
            rows, csrf_token=csrf_token, message=msg
        )

    @app.post("/runs/manual", include_in_schema=False)
    def manual_run(
        request: Request,
        max_tasks: int = Form(1),
        csrf_token_form: str = Form("", alias="csrf_token"),
    ) -> RedirectResponse:
        check_csrf(request, csrf_token_form)
        if runner_factory is not None:
            runner = runner_factory(store)
        elif app_config is not None:
            from genealogy_agent.runner.core import SharedRunner

            runner = SharedRunner(store, app_config, resolved_logs)
        else:
            raise HTTPException(
                status_code=400,
                detail="manual runs need the app config (start via "
                "`genealogy webui`)",
            )
        try:
            result = runner.run_sprint(
                mode="manual", max_tasks=max(1, min(max_tasks, 100))
            )
        finally:
            close = getattr(runner, "close", None)
            if callable(close):
                close()
        return RedirectResponse(
            url=f"/runs/{result.run_id}", status_code=303
        )

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_report_page(run_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            raise HTTPException(status_code=404, detail="no such run")
        path = run_report_path(resolved_logs, run_id)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="no such run report")
        return templates.render_run_report_page(
            run_id, path.read_text(encoding="utf-8")
        )

    return app
