"""Local web UI (GEN-110–114, D9): localhost-only review queue."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FindingCreate,
    HypothesisCreate,
    PersonCreate,
    ResearchTaskCreate,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import LOCALHOST, create_app
from genealogy_agent.webui.server import run_webui


@pytest.fixture()
def app_client(tmp_path: Path):
    """TestClient over a store seeded with the golden fixture."""
    store = TreeStore(tmp_path / "data")
    result = build_golden_fixture(store)
    client = TestClient(create_app(tmp_path / "data"))
    return client, store, result


def _csrf(client: TestClient, page: str = "/queue") -> str:
    """The per-session CSRF token from a rendered form (GEN-158)."""
    match = re.search(
        r'name="csrf_token" value="([^"]+)"', client.get(page).text
    )
    assert match is not None, "no CSRF token rendered"
    return match.group(1)


def _add_proposal(store: TreeStore, person_id: str, date_raw: str = "1842"):
    return review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": date_raw, "confidence": 80,
            },
        },
    )


def test_localhost_constant_and_run_binds_loopback_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert LOCALHOST == "127.0.0.1"
    captured: dict[str, object] = {}

    def fake_run(app: object, *, host: str, port: int) -> None:
        captured["host"] = host
        captured["port"] = port

    monkeypatch.setattr("uvicorn.run", fake_run)
    run_webui(tmp_path / "data", port=8123)
    assert captured == {"host": "127.0.0.1", "port": 8123}


def test_index_redirects_to_queue(app_client) -> None:
    client, _, _ = app_client
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/queue"


def test_queue_page_lists_proposals_with_diff_and_distance(app_client) -> None:
    client, store, result = app_client
    person = store.list_persons()[0]
    proposal = _add_proposal(store, person.id)
    response = client.get("/queue")
    assert response.status_code == 200
    assert proposal.id in response.text
    assert "Add" in response.text
    assert "Distance from approved evidence" in response.text
    # The fixture root has approved evidence: distance is a number.
    assert "0 step(s)" in response.text


def test_queue_filters_by_status_person_confidence(app_client) -> None:
    client, store, _ = app_client
    persons = store.list_persons()
    first, second = persons[0], persons[1]
    p1 = _add_proposal(store, first.id)
    p2 = _add_proposal(store, second.id)
    review_module.review_action(
        store, p2.id, "reject", reason="not this one"
    )
    assert p1.id in client.get("/queue").text
    assert p2.id not in client.get("/queue").text  # default: pending only
    assert p2.id in client.get("/queue?status=rejected").text
    assert p1.id in client.get("/queue?status=all").text
    # Person filter: second person's surname is Hawthorne too, so use
    # a given name that only one person has.
    from genealogy_agent.tree.distance import person_display_name

    name = person_display_name(first).split()[0]
    assert p1.id in client.get(f"/queue?person={name}").text
    # Confidence filter: proposals here have no finding, confidence 0.
    assert p1.id not in client.get("/queue?min_confidence=50").text
    assert p1.id in client.get("/queue?min_confidence=0").text


def test_queue_shows_score_breakdown_and_confidence(app_client) -> None:
    client, store, result = app_client
    person_id = result.root_person_id
    task = store.create_research_task(
        ResearchTaskCreate(type="missing_event", person_id=person_id, priority=50)
    )
    hypothesis = store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="Elias was born 1912")
    )
    finding = store.add_finding(
        FindingCreate(
            hypothesis_id=hypothesis.id, confidence=82, outcome="propose",
            summary="census match",
            score_breakdown={"source_type": 30, "directness": 25, "consistency": 27},
        )
    )
    proposal = review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1912", "confidence": 82,
            },
        },
        finding_id=finding.id,
    )
    text = client.get("/queue").text
    assert proposal.id in text
    assert "82" in text
    assert "source_type: 30" in text
    assert "directness: 25" in text


def test_review_post_approves_and_rejects(app_client) -> None:
    client, store, _ = app_client
    person = store.list_persons()[0]
    proposal = _add_proposal(store, person.id)
    response = client.post(
        f"/proposals/{proposal.id}/review",
        data={
            "action": "approve", "reason": "looks right",
            "reviewed_by": "owner", "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert store.get_proposal(proposal.id).status == "approved"
    assert len(store.list_claims(subject_id=person.id, claim_type="birth")) >= 1
    # Reject path, with a reason kept.
    proposal2 = _add_proposal(store, person.id, date_raw="1843")
    response = client.post(
        f"/proposals/{proposal2.id}/review",
        data={
            "action": "reject", "reason": "wrong year",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    reviewed = store.get_proposal(proposal2.id)
    assert reviewed.status == "rejected"
    assert reviewed.review_note == "wrong year"
    # A review without a reason is refused.
    proposal3 = _add_proposal(store, person.id, date_raw="1844")
    response = client.post(
        f"/proposals/{proposal3.id}/review",
        data={
            "action": "approve", "reason": "   ",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert store.get_proposal(proposal3.id).status == "pending"


def test_review_post_merge_and_keep_separate(app_client) -> None:
    client, store, _ = app_client
    keep = store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    remove = store.create_person(
        PersonCreate(given_names="Jon", surname="Smith", sex="M", status="deceased")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=remove.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    proposal = review_module.propose_change(
        store,
        {
            "action": "merge_persons",
            "keep_person_id": keep.id, "remove_person_id": remove.id,
        },
    )
    response = client.post(
        f"/proposals/{proposal.id}/review",
        data={
            "action": "merge_duplicate", "reason": "same person",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert store.get_person(remove.id) is None
    assert store.get_person(keep.id) is not None


def test_person_page_lists_claims_with_status_and_sources(app_client) -> None:
    client, store, result = app_client
    response = client.get(f"/person/{result.root_person_id}")
    assert response.status_code == 200
    assert "Elias Hawthorne" in response.text
    assert "birth" in response.text
    assert "preferred" in response.text
    assert "Parish register" in response.text or "Millbrook parish" in response.text
    assert client.get("/person/nope").status_code == 404


def test_tree_page_lists_persons(app_client) -> None:
    client, _, _ = app_client
    response = client.get("/tree")
    assert response.status_code == 200
    assert "Elias Hawthorne" in response.text
    assert "Thomas Hawthorne" in response.text


def test_conflicts_page_shows_contradiction(app_client) -> None:
    client, store, _ = app_client
    person = store.list_persons()[0]
    store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1900",
            status="approved", confidence=80,
        )
    )
    response = client.get("/conflicts")
    assert response.status_code == 200
    assert "Conflicts" in response.text
    assert "birth" in response.text


def test_log_page_and_markdown_export(app_client) -> None:
    client, store, result = app_client
    response = client.get(f"/log?person={result.root_person_id}")
    assert response.status_code == 200
    assert "Research log" in response.text
    md = client.get(f"/log?person={result.root_person_id}&format=md")
    assert md.status_code == 200
    assert md.text.startswith("# Research log — Elias Hawthorne")
    assert client.get("/log").status_code == 400


def test_audit_page_and_undo_button(app_client) -> None:
    client, store, _ = app_client
    person = store.list_persons()[0]
    claim = store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="residence", value_raw="Ohio",
            date_raw="1870", status="approved", confidence=70,
        )
    )
    text = client.get("/audit").text
    assert "add_claim" in text
    assert "Undo" in text
    entry = next(
        row for row in store.list_audit(limit=1000)
        if row.action == "add_claim" and row.entity_id == claim.id
    )
    response = client.post(
        f"/audit/{entry.id}/undo",
        data={"csrf_token": _csrf(client, "/audit")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert store.get_claim(claim.id) is None
    assert client.post(
        "/audit/nope/undo",
        data={"csrf_token": _csrf(client, "/audit")},
        follow_redirects=False,
    ).status_code == 400


def test_living_person_hidden_in_ui_by_default(app_client) -> None:
    client, store, _ = app_client
    living = store.create_person(
        PersonCreate(given_names="Baby", surname="Smith", sex="F")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=living.id, claim_type="birth", date_raw="2020",
            status="approved", confidence=90,
        )
    )
    proposal = _add_proposal(store, living.id, date_raw="2020")
    assert "Baby Smith" not in client.get("/tree").text
    assert proposal.id not in client.get("/queue").text
    assert "possibly living" in client.get(f"/person/{living.id}").text
    assert "Baby Smith" in client.get("/tree?include_living=1").text
    assert proposal.id in client.get("/queue?include_living=1").text
    assert "possibly living" not in client.get(
        f"/person/{living.id}?include_living=1"
    ).text


def test_evidence_download(app_client, tmp_path: Path) -> None:
    client, store, _ = app_client
    evidence = store.list_evidence()
    assert evidence  # the fixture stores census texts as evidence
    row = evidence[0]
    response = client.get(f"/evidence/{row.id}")
    assert response.status_code == 200
    assert response.content == store.read_evidence(row.id)
    assert client.get("/evidence/nope").status_code == 404
