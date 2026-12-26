"""Choosing a file that came in through the inbox for a prepared search."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_app import client, inside, start  # noqa: F401
from test_pasted import ARK

from genealogy_agent.db import now
from genealogy_agent.reading import Reading, ReadPerson, save

PRINT = (Path(__file__).parent / "files" / "printed-census.pdf").read_bytes()


def drop(client: TestClient, name: str, data: bytes) -> None:  # noqa: F811
    intake = client.app.state.services.inbox  # type: ignore[attr-defined]
    intake.folder.mkdir(exist_ok=True)
    (intake.folder / name).write_bytes(data)
    intake.look()
    intake.look()
    assert not (intake.folder / name).exists()


def scan(color: str = "beige") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80), color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def thomas(inside: TestClient) -> int:  # noqa: F811
    start(inside)
    return inside.get("/api/people").json()["people"][0]["id"]


def search(client: TestClient, person: int, source: str = "familysearch") -> int:  # noqa: F811
    db = client.app.state.services.db  # type: ignore[attr-defined]
    with db.tx() as conn:
        return conn.execute("INSERT INTO request (person_id, source, title, why, terms, created_at) VALUES "
                            "(?, ?, 'Census', '', 'Name: Thomas Hawthorne', ?)", (person, source, now())).lastrowid


def recent(client: TestClient, **params: Any) -> list[str]:  # noqa: F811
    return [f["original_name"] for f in client.get("/api/inbox/recent", params=params).json()["files"]]


def checked(draft: dict[str, Any], **more: Any) -> dict[str, Any]:
    r = draft["reading"]
    return {"title": draft["title"], "source": draft["source"], "url": draft["url"], **more, "reading": {
        **{k: r[k] for k in ("transcription", "record_type", "record_date", "record_place")},
        "people": [{k: p[k] for k in ("given", "surname", "sex", "age", "birth_date", "birth_place")}
                   | {"id": str(p["id"]), "was": str(p["id"])} for p in r["people"]],
        "relations": [{"a": str(x["a_id"]), "b": str(x["b_id"]), "type": x["type"], "stated": bool(x["stated"])}
                      for x in r["relations"]]}}


def test_the_list_is_latest_first_and_leaves_out_uploads(inside: TestClient) -> None:  # noqa: F811
    for name in ("a.txt", "b.txt", "c.txt"):
        drop(inside, name, name.encode())
    inside.post("/api/artifacts", files=[("files", ("up.txt", b"uploaded", "text/plain"))])
    assert recent(inside) == ["c.txt", "b.txt", "a.txt"]
    drop(inside, "a.txt", b"a.txt")  # put in again, though it was already here
    assert recent(inside) == ["a.txt", "c.txt", "b.txt"]
    assert recent(inside, limit=1) == ["a.txt"] and inside.get("/api/inbox/recent?limit=1").json()["more"]


def test_a_printed_page_from_the_inbox_finishes_the_search(inside: TestClient, thomas: int) -> None:  # noqa: F811
    rid = search(inside, thomas)
    drop(inside, "print.pdf", PRINT)
    did = inside.get("/api/inbox/recent").json()["files"][0]["id"]
    d = inside.get(f"/api/artifact/{did}/draft?request_id={rid}").json()
    assert (d["source"], d["url"], d["reader"]) == ("FamilySearch", ARK, "the app")
    assert [s["id"] for s in d["searches"] if s["fits"]] == [rid]
    r = inside.post(f"/api/artifact/{did}/found", json=checked(d, person_id=thomas, request_id=rid))
    assert r.status_code == 200, r.text
    assert len(inside.get("/api/artifacts").json()) == 1
    saved = inside.get(f"/api/artifact/{did}").json()
    assert [(x["checked"], len(x["people"])) for x in saved["readings"]] == [(1, 3)]
    assert (saved["ai_allowed"], [p["id"] for p in saved["people"]]) == (0, [thomas])
    assert inside.get(f"/api/request/{rid}").json()["status"] == "done"
    assert inside.get("/api/inbox/recent").json()["files"][0]["people"] == ["Thomas Hawthorne"]


def test_a_scan_is_linked_and_left_for_the_agent(inside: TestClient, thomas: int) -> None:  # noqa: F811
    rid = search(inside, thomas, "county-clerk")
    drop(inside, "scan.png", scan())
    did = inside.get("/api/inbox/recent").json()["files"][0]["id"]
    assert "reading" not in inside.get(f"/api/artifact/{did}/draft?request_id={rid}").json()
    assert inside.post(f"/api/artifact/{did}/found", json={}).status_code == 422
    assert inside.post(f"/api/artifact/{did}/found", json={"person_id": 999}).status_code == 404
    inside.post(f"/api/artifact/{did}/found", json={"person_id": thomas, "request_id": rid})
    saved = inside.get(f"/api/artifact/{did}").json()
    assert (saved["status"], saved["ai_allowed"], saved["people"][0]["id"]) == ("new", 1, thomas)
    assert inside.get(f"/api/request/{rid}").json()["status"] == "done"


def test_a_scan_found_on_familysearch_is_typed_in(inside: TestClient, thomas: int) -> None:  # noqa: F811
    rid = search(inside, thomas)
    drop(inside, "scan.png", scan())
    did = inside.get("/api/inbox/recent").json()["files"][0]["id"]
    d = inside.get(f"/api/artifact/{did}/draft?request_id={rid}").json()
    assert (d["reading"], d["source"]) == ({}, "FamilySearch")
    inside.post(f"/api/artifact/{did}/found", json={"person_id": thomas, "request_id": rid})
    saved = inside.get(f"/api/artifact/{did}").json()
    assert (saved["status"], saved["ai_allowed"]) == ("manual", 0)
    # The same goes for one uploaded straight from the search.
    up = inside.post("/api/artifacts", files=[("files", ("x.png", scan("white"), "image/png"))],
                     data={"request_id": str(rid)}).json()["added"][0]
    assert inside.get(f"/api/artifact/{up}").json()["ai_allowed"] == 0


def test_what_a_model_already_read_is_checked_not_doubled(inside: TestClient, thomas: int) -> None:  # noqa: F811
    drop(inside, "obituary.txt", b"Thomas Hawtorne died")
    did = inside.get("/api/inbox/recent").json()["files"][0]["id"]
    db = inside.app.state.services.db  # type: ignore[attr-defined]
    with db.tx() as conn:
        save(conn, did, Reading(transcription="Thomas Hawtorne died", people=[
            ReadPerson(id="p1", given="Thomas", surname="Hawtorne")]), "some-model")
        conn.execute("UPDATE artifact SET status = 'read', pages_read = 1")
    d = inside.get(f"/api/artifact/{did}/draft").json()
    assert d["reader"] == "some-model"
    body = checked(d, person_id=thomas)
    body["reading"]["people"][0]["surname"] = "Hawthorne"
    assert inside.post(f"/api/artifact/{did}/found", json=body).status_code == 200
    saved = inside.get(f"/api/artifact/{did}").json()
    assert [(r["checked"], r["people"][0]["surname"]) for r in saved["readings"]] == [(1, "Hawthorne")]
    assert saved["ai_allowed"] == 1
