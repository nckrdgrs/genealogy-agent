"""Human review service (GEN-112/113, FR-V2/V3, SPEC §13).

The one place that decides what a review action does. Both the CLI
(``genealogy review ...``) and the web UI call these functions, so
the rules cannot drift between interfaces.

Proposal ``change_json`` schema (exact diff, one of):

- ``{"action": "add_claim", "claim": {ClaimCreate fields},
  "citation": {...}}`` — the citation (source title/type/url,
  external id, vault evidence id, quote) is attached to the claim
  when the proposal is approved, so a researched fact lands cited,
  not unsourced (Sprint 5a). Citation identity is not part of the
  change identity: the same fact from another source is the same
  change, and a human rejection blocks it regardless of source.
- ``{"action": "update_claim", "claim_id": "...", "fields": {...}}``
- ``{"action": "merge_persons", "keep_person_id": "...",
  "remove_person_id": "..."}``
- ``{"action": "keep_separate", "person_a_id": "...", "person_b_id": "..."}``

Review actions (SPEC §13): ``approve``, ``reject``,
``approve_with_edit``, ``merge_duplicate``, ``keep_separate``,
``defer``. Every action needs a reason, and the reason is kept on
the proposal row. Every action is audit-logged (the store writes
the audit rows; the apply step writes its own).

- **Rejected proposals are not re-proposed** (FR-V3):
  :func:`propose_change` refuses a change identical to one a human
  already rejected, with the earlier reason in the error.
- **Conflicts force Propose** (GEN-032, SPEC §8):
  :func:`force_propose_on_conflict` flips a finding's outcome to
  ``propose`` and opens a pending proposal whenever the finding's
  person has a detected direct contradiction — regardless of score.
  A conflicting finding may never be auto-approved.
- **Undo** (GEN-113): reverting a review is done through the audit
  log — :func:`store.revert_audit_entry` on the ``review_proposal``
  row restores the proposal's previous status, and reverting the
  apply step's rows (``add_claim`` / ``merge_persons`` …) reverses
  the tree change. The web UI exposes both.
"""

from __future__ import annotations

import json
from typing import Any

from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import Proposal
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    ProposalCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "REVIEW_ACTIONS",
    "apply_proposal_change",
    "attach_citation",
    "find_proposal_with_change",
    "force_propose_on_conflict",
    "is_change_rejected",
    "proposal_diff",
    "proposal_person_id",
    "proposal_person_ids",
    "propose_change",
    "review_action",
]

REVIEW_ACTIONS = frozenset(
    {
        "approve",
        "reject",
        "approve_with_edit",
        "merge_duplicate",
        "keep_separate",
        "defer",
    }
)


def _canonical(change: dict[str, Any]) -> str:
    """Identity of a change, for duplicate / rejection checks.

    The claim's ``confidence`` (the evidence score) is NOT part of
    the identity: the same fact proposed at score 79 and at score
    83 is the same change, and a human rejection of it must still
    block a later re-proposal at a different score (GEN-063: the
    score decides the band, not what the change *is*).
    """
    copy = json.loads(json.dumps(change))
    # The citation is evidence for the change, not the change
    # itself: the same fact proposed from WikiTree and from a
    # newspaper is one change, and rejecting it blocks both.
    copy.pop("citation", None)
    claim = copy.get("claim")
    if isinstance(claim, dict):
        claim.pop("confidence", None)
        # A missing text field and an empty one are the same change.
        for key in ("value_raw", "date_raw", "place_raw", "status", "subject_kind"):
            claim.setdefault(key, "")
    fields = copy.get("fields")
    if isinstance(fields, dict):
        fields.pop("confidence", None)
    return json.dumps(copy, sort_keys=True)


def is_change_rejected(
    store: TreeStore, change: dict[str, Any]
) -> Proposal | None:
    """The rejected proposal with this exact change, if one exists."""
    wanted = _canonical(change)
    for proposal in store.list_proposals(status="rejected"):
        if _canonical(json.loads(proposal.change_json)) == wanted:
            return proposal
    return None


def find_proposal_with_change(
    store: TreeStore, change: dict[str, Any], *, status: str | None = None
) -> Proposal | None:
    """The open (or given-status) proposal with this exact change, if any.

    Used by the worker (GEN-048) so a re-run never opens a second
    proposal for a change that is already waiting for review.
    """
    wanted = _canonical(change)
    for proposal in store.list_proposals(status=status):
        if _canonical(json.loads(proposal.change_json)) == wanted:
            return proposal
    return None


def _duplicate_pair_ids(
    change: dict[str, Any],
) -> tuple[str | None, str | None]:
    """The two person ids of a duplicate proposal's change, if any."""
    action = change.get("action")
    if action == "merge_persons":
        keep = change.get("keep_person_id")
        remove = change.get("remove_person_id")
        return (
            str(keep) if keep else None,
            str(remove) if remove else None,
        )
    if action == "keep_separate":
        first = change.get("person_a_id")
        second = change.get("person_b_id")
        return (
            str(first) if first else None,
            str(second) if second else None,
        )
    return (None, None)


def propose_change(
    store: TreeStore,
    change: dict[str, Any],
    *,
    finding_id: str | None = None,
    actor: str | None = None,
) -> Proposal:
    """Open a proposal for a change, unless a human already rejected it.

    Raises ValueError naming the earlier rejection (with its reason)
    when the identical change was rejected before — the agent must
    not re-propose the same thing (FR-V3). A merge for a pair a
    human already marked ``keep_separate`` is refused the same way
    (GEN-073): the decision, not just the identical change, blocks
    it.
    """
    rejected = is_change_rejected(store, change)
    if rejected is not None:
        raise ValueError(
            "this change was already rejected"
            + (f": {rejected.review_note}" if rejected.review_note else "")
            + f" (proposal {rejected.id})"
        )
    if change.get("action") == "merge_persons":
        first, second = _duplicate_pair_ids(change)
        if first is not None and second is not None:
            decision = store.get_duplicate_decision(first, second)
            if decision is not None:
                raise ValueError(
                    "this pair was already decided keep_separate"
                    + (f": {decision.reason}" if decision.reason else "")
                    + f" (decision {decision.id})"
                )
    return store.add_proposal(
        ProposalCreate(finding_id=finding_id, change=change), actor=actor
    )


def attach_citation(
    store: TreeStore,
    claim_id: str,
    citation: dict[str, Any] | None,
    *,
    actor: str | None = None,
) -> dict[str, Any] | None:
    """Attach a proposal's citation to its applied claim (Sprint 5a).

    Find-or-create the source row (by stored source id, else by
    external id + URL, else by title + URL) and link claim →
    source → vault evidence. Returns the ids, or ``None`` when the
    change carried no citation. A citation pointing at evidence
    that no longer exists degrades to source-only rather than
    failing the approval the human just made.
    """
    if not citation:
        return None
    source_id = str(citation.get("source_id") or "")
    source = store.get_source(source_id) if source_id else None
    if source is None:
        external_id = str(citation.get("external_id") or "")
        url = str(citation.get("url_or_path") or "")
        title = str(citation.get("source_title") or "Research source")
        for existing in store.list_sources():
            if external_id and existing.external_id == external_id:
                source = existing
                break
            if existing.title == title and existing.url_or_path == url:
                source = existing
                break
        if source is None:
            source = store.add_source(
                SourceCreate(
                    title=title,
                    type=str(citation.get("source_type") or "unknown"),
                    repository=str(citation.get("repository") or ""),
                    url_or_path=url,
                    external_id=external_id,
                    notes=str(citation.get("notes") or ""),
                ),
                actor=actor,
            )
    evidence_id = str(citation.get("evidence_id") or "") or None
    if evidence_id is not None and store.get_evidence(evidence_id) is None:
        evidence_id = None
    row = store.add_citation(
        CitationCreate(
            claim_id=claim_id,
            source_id=source.id,
            evidence_id=evidence_id,
            page=str(citation.get("page") or ""),
            quote=str(citation.get("quote") or "")[:1000],
        ),
        actor=actor,
    )
    return {"source_id": source.id, "citation_id": row.id}


def apply_proposal_change(
    store: TreeStore,
    proposal: Proposal,
    *,
    edits: dict[str, Any] | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Apply a proposal's change to the tree. Returns what was done.

    ``edits`` (``approve_with_edit`` only) override fields of the
    change: for ``add_claim`` they override the claim fields, for
    ``update_claim`` the updated fields, for ``merge_persons`` the
    keep/remove ids. ``keep_separate`` changes nothing — the decision
    itself is the outcome.
    """
    change = dict(json.loads(proposal.change_json))
    action = change.get("action")
    if action == "add_claim":
        claim_data = dict(change.get("claim") or {})
        claim_data.update(edits or {})
        claim_data["status"] = "approved"
        claim = store.add_claim(ClaimCreate(**claim_data), actor=actor)
        attached = attach_citation(
            store, claim.id, change.get("citation"), actor=actor
        )
        result: dict[str, Any] = {"applied": "add_claim", "claim_id": claim.id}
        if attached:
            result.update(attached)
        return result
    if action == "update_claim":
        fields = dict(change.get("fields") or {})
        fields.update(edits or {})
        claim_id = str(change["claim_id"])
        updated = store.update_claim(
            claim_id,
            value_raw=fields.get("value_raw"),
            date_raw=fields.get("date_raw"),
            place_raw=fields.get("place_raw"),
            confidence=fields.get("confidence"),
            actor=actor,
        )
        if updated is None:
            raise ValueError(f"no such claim: {claim_id}")
        return {"applied": "update_claim", "claim_id": updated.id}
    if action == "merge_persons":
        merged = change.get("keep_person_id")
        removed = change.get("remove_person_id")
        if edits:
            merged = edits.get("keep_person_id", merged)
            removed = edits.get("remove_person_id", removed)
        if not merged or not removed:
            raise ValueError("merge_persons change needs keep/remove person ids")
        result = store.merge_persons(str(merged), str(removed), actor=actor)
        return {"applied": "merge_persons", **result}
    if action == "keep_separate":
        return {"applied": "keep_separate", "change": change}
    raise ValueError(f"unknown proposal change action: {action!r}")


def review_action(
    store: TreeStore,
    proposal_id: str,
    action: str,
    *,
    reason: str,
    reviewed_by: str = "",
    edits: dict[str, Any] | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Carry out one review action on a pending/deferred proposal.

    Returns ``{"proposal_id", "status", "applied"}``. Every path
    audit-logs (the store logs the review decision; the apply step
    logs the tree change). Raises ValueError on an unknown action,
    a missing reason, a proposal that is not open, or an action
    that does not fit the proposal's change (e.g. ``merge_duplicate``
    on a non-merge proposal).
    """
    if action not in REVIEW_ACTIONS:
        raise ValueError(f"unknown review action: {action!r}")
    if not reason.strip():
        raise ValueError("a reason is required for every review action")
    proposal = store.get_proposal(proposal_id)
    if proposal is None:
        raise ValueError(f"no such proposal: {proposal_id}")
    if proposal.status not in ("pending", "deferred"):
        raise ValueError(
            f"proposal {proposal_id} is {proposal.status}, not open for review"
        )
    change = json.loads(proposal.change_json)
    change_action = change.get("action")
    applied: dict[str, Any] | None = None
    if action == "approve":
        applied = apply_proposal_change(store, proposal, actor=actor)
        status = "approved"
    elif action == "approve_with_edit":
        if edits is None:
            raise ValueError("approve_with_edit needs edits")
        applied = apply_proposal_change(store, proposal, edits=edits, actor=actor)
        status = "approved"
    elif action == "reject":
        status = "rejected"
    elif action == "merge_duplicate":
        if change_action != "merge_persons":
            raise ValueError(
                "merge_duplicate needs a merge_persons proposal, "
                f"got {change_action!r}"
            )
        applied = apply_proposal_change(store, proposal, actor=actor)
        status = "approved"
    elif action == "keep_separate":
        if change_action not in ("merge_persons", "keep_separate"):
            raise ValueError(
                "keep_separate needs a duplicate proposal, "
                f"got {change_action!r}"
            )
        applied = {"applied": "keep_separate", "change": change}
        status = "approved"
    else:  # defer
        status = "deferred"
    store.review_proposal(
        proposal_id,
        status,
        reviewed_by=reviewed_by,
        review_note=reason,
        actor=actor,
    )
    if action == "keep_separate":
        # The decision is the durable record (GEN-073): the pair,
        # the reason, and who decided — the gap scan, the worker,
        # and propose_change all consult it before re-proposing.
        first, second = _duplicate_pair_ids(change)
        if first is not None and second is not None:
            store.record_duplicate_decision(
                first,
                second,
                "keep_separate",
                reason,
                decided_by=reviewed_by,
                actor=actor,
            )
    return {"proposal_id": proposal_id, "status": status, "applied": applied}


def force_propose_on_conflict(
    store: TreeStore,
    finding_id: str,
    change: dict[str, Any],
    *,
    actor: str | None = None,
) -> Proposal | None:
    """Force a finding to Propose when its person has a contradiction.

    Returns the created (pending) proposal, or ``None`` when there is
    no conflict and nothing was forced. The finding's outcome is set
    to ``propose`` regardless of its score or previous outcome.
    """
    finding = store.get_finding(finding_id)
    if finding is None:
        raise ValueError(f"no such finding: {finding_id}")
    hypothesis = store.get_hypothesis(finding.hypothesis_id)
    if hypothesis is None:
        raise ValueError(f"no such hypothesis: {finding.hypothesis_id}")
    task = store.get_research_task(hypothesis.task_id)
    if task is None or task.person_id is None:
        return None
    conflicts = [
        c for c in conflicts_module.detect_conflicts(store)
        if c.subject_kind == "person" and c.subject_id == task.person_id
    ]
    if not conflicts:
        return None
    if finding.outcome != "propose":
        store.update_finding_outcome(finding_id, "propose", actor=actor)
    return propose_change(store, change, finding_id=finding_id, actor=actor)


def proposal_person_id(store: TreeStore, proposal: Proposal) -> str | None:
    """The person a proposal is about, if one can be resolved."""
    change = json.loads(proposal.change_json)
    action = change.get("action")
    if action == "add_claim":
        claim = change.get("claim") or {}
        if claim.get("subject_kind", "person") == "person":
            return str(claim.get("subject_id") or "") or None
    if action == "update_claim":
        claim = store.get_claim(str(change.get("claim_id") or ""))
        if claim is not None and claim.subject_kind == "person":
            return claim.subject_id
    if action in ("merge_persons", "keep_separate"):
        return str(change.get("keep_person_id") or change.get("person_a_id") or "") or None
    if proposal.finding_id is not None:
        finding = store.get_finding(proposal.finding_id)
        if finding is not None:
            hypothesis = store.get_hypothesis(finding.hypothesis_id)
            if hypothesis is not None:
                task = store.get_research_task(hypothesis.task_id)
                if task is not None:
                    return task.person_id
    return None


def proposal_person_ids(store: TreeStore, proposal: Proposal) -> list[str]:
    """Every person a proposal touches (both merge sides, GEN-131)."""
    change = json.loads(proposal.change_json)
    ids: list[str] = []
    for key in ("keep_person_id", "remove_person_id",
                "person_a_id", "person_b_id"):
        if change.get(key):
            ids.append(str(change[key]))
    primary = proposal_person_id(store, proposal)
    if primary and primary not in ids:
        ids.append(primary)
    return ids


def proposal_diff(store: TreeStore, proposal: Proposal) -> str:
    """One human-readable line describing the proposed change."""
    change = json.loads(proposal.change_json)
    action = change.get("action")
    if action == "add_claim":
        claim = change.get("claim") or {}
        person = store.get_person(str(claim.get("subject_id") or ""))
        who = person_display_name(person) if person is not None else "?"
        bits = [str(claim.get("claim_type") or "?")]
        if claim.get("value_raw"):
            bits.append(str(claim["value_raw"]))
        if claim.get("date_raw"):
            bits.append(str(claim["date_raw"]))
        if claim.get("place_raw"):
            bits.append(str(claim["place_raw"]))
        diff = f"Add {who}: {' — '.join(bits)}"
        citation = change.get("citation") or {}
        if citation.get("source_title"):
            diff += f" [source: {citation['source_title']}]"
        return diff
    if action == "update_claim":
        claim = store.get_claim(str(change.get("claim_id") or ""))
        who = "?"
        if claim is not None and claim.subject_kind == "person":
            person = store.get_person(claim.subject_id)
            who = person_display_name(person) if person is not None else claim.subject_id
        return f"Edit {who}: {change.get('fields') or {}}"
    if action == "merge_persons":
        keep = store.get_person(str(change.get("keep_person_id") or ""))
        remove = store.get_person(str(change.get("remove_person_id") or ""))
        keep_name = person_display_name(keep) if keep is not None else "?"
        remove_name = person_display_name(remove) if remove is not None else "?"
        return f"Merge {remove_name} into {keep_name}"
    if action == "keep_separate":
        return "Keep separate (do not merge)"
    return f"Change: {proposal.change_json}"
