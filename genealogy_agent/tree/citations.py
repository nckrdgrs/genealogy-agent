"""Citation workflow (GEN-030, FR-E2).

A citation links one fact → one source → specific evidence, with a
page and a quote so the fact is checkable. This module is the read
side of the citation workflow: the store already owns writes
(``add_citation`` / ``delete_citation`` in ``store.py``).

Rules:

- A claim may have any number of citations (≥1 is the healthy case).
- A claim with 0 citations is *unsourced* and is listed by
  :func:`list_unsourced_claims` — unsourced facts are a first-class
  research gap (SPEC §10.1 priority 4, task type ``unsourced_fact``).
- :func:`claim_citation_detail` returns each citation with its source
  and evidence rows resolved, so a UI can show the fact, the source
  title, the evidence file, the page, and the quote in one place.
"""

from __future__ import annotations

from dataclasses import dataclass

from genealogy_agent.tree.models import Citation, Claim, Evidence, Source
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "CitationDetail",
    "claim_citation_detail",
    "claim_citation_count",
    "list_unsourced_claims",
]


@dataclass(frozen=True)
class CitationDetail:
    """One citation, with its source and evidence resolved."""

    citation: Citation
    source: Source
    evidence: Evidence | None


def claim_citation_detail(store: TreeStore, claim_id: str) -> list[CitationDetail]:
    """All citations of one claim, with source + evidence attached."""
    details: list[CitationDetail] = []
    for citation in store.list_citations(claim_id=claim_id):
        source = store.get_source(citation.source_id)
        if source is None:
            continue
        evidence = (
            store.get_evidence(citation.evidence_id)
            if citation.evidence_id is not None
            else None
        )
        details.append(
            CitationDetail(citation=citation, source=source, evidence=evidence)
        )
    return details


def claim_citation_count(store: TreeStore, claim_id: str) -> int:
    """How many citations a claim has (0 = unsourced)."""
    return len(store.list_citations(claim_id=claim_id))


def list_unsourced_claims(store: TreeStore) -> list[Claim]:
    """Claims with no citation at all, oldest first.

    Rejected claims are excluded — a rejected fact is not a gap to
    fill, it is a fact that was already judged wrong.
    """
    cited_ids = {c.claim_id for c in store.list_citations()}
    return [
        claim
        for claim in store.list_claims()
        if claim.id not in cited_ids and claim.status != "rejected"
    ]
