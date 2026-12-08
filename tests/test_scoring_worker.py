"""Scoring wired into the worker (GEN-060–063): bands drive action.

The worker judges with the LLM (mock), scores deterministically,
and acts on the band: high proposes (or auto-adds when explicitly
enabled), medium proposes, lead is kept, discard is recorded and
logged, never proposed.
"""

from __future__ import annotations

from test_worker import (
    FakeClock,
    _config,
    _missing_birth_task,
    _setup_tree,
    _worker,
)

from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    SourceCreate,
)


def _result(
    title: str, snippet: str = "", *, date: str = "1880",
    record_type: str = "", **fields: str,
) -> SearchResult:
    claim = {
        "claim_type": "birth", "date_raw": date, "place_raw": "Millbrook",
        **fields,
    }
    return SearchResult(
        title=title, snippet=snippet, date=date,
        record_type=record_type, claim=ClaimCandidate(**claim),
    )


def _judge(supports: bool, contradicts: bool = False) -> FakeLLMClient:
    return FakeLLMClient(
        json_response={
            "supports": supports, "contradicts": contradicts,
            "confidence": 99, "reason": "judge verdict",
        }
    )


def _findings_for(store, task_id: str):
    out = []
    for hyp in store.list_hypotheses(task_id):
        out.extend(store.list_findings(hyp.id))
    return out


def test_scored_finding_keeps_full_breakdown(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(tree_store, _config(root.id))
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    findings = [f for f in _findings_for(tree_store, task.id) if f.outcome == "propose"]
    assert findings
    import json

    for finding in findings:
        breakdown = json.loads(finding.score_breakdown_json)
        scoring = breakdown["scoring"]
        assert scoring["method"] == "weighted"
        assert scoring["score"] == finding.confidence
        assert scoring["band"] == "medium"
        # Recompute the weighted score from the stored factors.
        factors = scoring["weighted"]["factors"]
        total = sum(r["weight"] * r["subscore"] for r in factors.values())
        weights = sum(r["weight"] for r in factors.values())
        assert round(total / weights) == scoring["score"]
        assert breakdown["query"] and breakdown["adapter"] == "mock"


def test_medium_band_proposes(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(tree_store, _config(root.id))
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    assert tree_store.list_claims(subject_id=samuel.id) == []


def test_lead_band_kept_not_proposed(tree_store) -> None:
    # Derivative index entry, no name in it: 25*60 + 20*40 + 20*40
    # + 15*100 + 10*50 + 10*33 = 54 -> lead.
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(
        tree_store, config,
        adapters=[MockAdapter({"samuel hawthorne": [
            _result("Index entry, 1880", record_type="index")
        ]})],
        llm_client=_judge(True),
        clock=FakeClock(), sleep=lambda s: None,
    )
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["proposals"] == 0
    findings = _findings_for(tree_store, task.id)
    assert any(f.outcome == "lead" and f.confidence == 54 for f in findings)
    assert tree_store.list_proposals() == []


def test_discard_band_recorded_and_logged(tree_store, caplog) -> None:
    # Authored book, wrong year, no name: 25*35 + 20*40 + 20*40
    # + 15*30 + 10*35 + 0 = 33 -> discard.
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(
        tree_store, config,
        adapters=[MockAdapter({"samuel hawthorne": [
            _result(
                "Hawthorne family tree", "an old book of the family",
                date="1920", record_type="book",
                date_raw="1920", place_raw="Cedar County",
            )
        ]})],
        llm_client=_judge(True),
        clock=FakeClock(), sleep=lambda s: None,
    )
    task = _missing_birth_task(tree_store, samuel.id)
    with caplog.at_level("INFO"):
        result = worker.run_task(task)
    assert result["proposals"] == 0
    findings = _findings_for(tree_store, task.id)
    discarded = [f for f in findings if f.outcome == "discarded"]
    assert discarded and discarded[0].confidence == 33
    assert any("discarded low-scoring" in r.message for r in caplog.records)
    assert tree_store.list_proposals() == []


def _strong_setup(store):
    """Tree where a birth register scores >=85: Elias's birth is
    cited in Millbrook, so place + date + relative all corroborate."""
    root, samuel = _setup_tree(store)
    claim = store.add_claim(
        ClaimCreate(
            subject_id=root.id, claim_type="birth", date_raw="1850",
            place_raw="Millbrook", status="approved", confidence=90,
        )
    )
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    return root, samuel


def _strong_worker(store, config):
    return _worker(
        store, config,
        adapters=[MockAdapter({"samuel hawthorne": [
            _result(
                "Birth register — Samuel Hawthorne, 1880, Millbrook",
                "son of Elias Hawthorne", record_type="register",
            )
        ]})],
        llm_client=_judge(True),
        clock=FakeClock(), sleep=lambda s: None,
    )


def test_high_band_proposes_when_auto_add_off(tree_store) -> None:
    root, samuel = _strong_setup(tree_store)
    config = _config(root.id)  # auto_add_enabled defaults to False
    assert config.research.auto_add_enabled is False
    worker = _strong_worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    # Nothing was added to the tree without a human.
    assert tree_store.list_claims(subject_id=samuel.id) == []
    assert any(
        f.outcome == "propose" and f.confidence >= 85
        for f in _findings_for(tree_store, task.id)
    )


def test_high_band_auto_adds_when_explicitly_enabled(tree_store) -> None:
    root, samuel = _strong_setup(tree_store)
    config = _config(root.id, auto_add_enabled=True)
    worker = _strong_worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["auto_added"] == 1
    # The medium-band proposal opened by the first hypothesis for
    # this same claim was closed as redundant when the high-band
    # result auto-added it — nothing is left waiting for review.
    assert tree_store.list_proposals(status="pending") == []
    claims = tree_store.list_claims(subject_id=samuel.id)
    assert len(claims) == 1
    # The store normalises an approved claim to "preferred" (Sprint 1).
    assert claims[0].status in ("approved", "preferred")
    assert claims[0].claim_type == "birth"
    assert claims[0].date_raw == "1880"
    assert claims[0].place_raw == "Millbrook"
    assert claims[0].confidence >= 85
    assert any(
        f.outcome == "auto_add" for f in _findings_for(tree_store, task.id)
    )
    # Re-running adds nothing twice.
    worker.run_task(tree_store.get_research_task(task.id))
    assert len(tree_store.list_claims(subject_id=samuel.id)) == 1


def test_auto_add_never_adds_a_rejected_change(tree_store) -> None:
    from genealogy_agent.tree import review as review_module

    root, samuel = _strong_setup(tree_store)
    config = _config(root.id, auto_add_enabled=True)
    # A human already rejected this exact birth claim.
    review_module.propose_change(
        tree_store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": samuel.id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1880",
                "place_raw": "Millbrook", "status": "proposed",
                "confidence": 96,
            },
        },
    )
    proposal = tree_store.list_proposals(status="pending")[0]
    review_module.review_action(
        tree_store, proposal.id, "reject", reason="wrong Samuel",
    )
    worker = _strong_worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    assert tree_store.list_claims(subject_id=samuel.id) == []
    assert tree_store.list_proposals(status="pending") == []


def test_contradiction_stays_disproven_whatever_the_score(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(tree_store, _config(root.id), llm_client=_judge(False, True))
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    findings = _findings_for(tree_store, task.id)
    assert any(f.outcome == "disproven" for f in findings)
    assert tree_store.list_proposals() == []
    hyps = tree_store.list_hypotheses(task.id)
    assert any(h.status == "contradicted" for h in hyps)


def test_bayesian_method_changes_worker_scores(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    config.scoring.method = "bayesian"
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    findings = [
        f for f in _findings_for(tree_store, task.id) if f.outcome == "propose"
    ]
    assert findings
    import json

    for finding in findings:
        scoring = json.loads(finding.score_breakdown_json)["scoring"]
        assert scoring["method"] == "bayesian"
        assert scoring["bayesian"]["prior"] == 0.5
        assert scoring["bayesian"]["updates"]
        assert "posterior" in scoring["bayesian"]
    # Bayesian scores the standard register at 86, weighted at 79.
    assert findings[0].confidence == 86


def test_both_mode_stores_both_breakdowns_in_worker(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    config.scoring.method = "both"
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    findings = [
        f for f in _findings_for(tree_store, task.id) if f.outcome == "propose"
    ]
    assert findings
    import json

    scoring = json.loads(findings[0].score_breakdown_json)["scoring"]
    assert scoring["method"] == "both"
    assert scoring["weighted"]["score"] == 79
    assert scoring["bayesian"]["score"] == 86
    assert scoring["bayesian_cap"] is False
    assert findings[0].confidence == 79


def test_no_judge_still_scores_but_never_proposes(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(tree_store, _config(root.id), llm_client=None)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["proposals"] == 0
    findings = _findings_for(tree_store, task.id)
    assert findings
    # Scored (a strong record), but with no verdict it stays a lead.
    assert any(f.outcome == "lead" and f.confidence >= 60 for f in findings)
