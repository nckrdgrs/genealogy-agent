"""Files dropped into the inbox folder."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from fastapi.testclient import TestClient
from test_app import client, inside  # noqa: F401
from test_pasted import ARK, DEATH

from genealogy_agent import inbox as inbox_module
from genealogy_agent.app import create_app


def bring(world: World) -> dict[str, Any]:
    """Look twice, because a file must hold still between two looks."""
    world.intake.look()
    world.intake.look()
    return {x.name: x for x in world.intake.files}


def artifacts(world: World) -> list[Any]:
    return world.db.all("SELECT * FROM artifact ORDER BY id")


def test_a_dropped_file_is_stored_and_then_deposed(world: World) -> None:
    text, reading = certificate()
    (world.inbox / "papers").mkdir()
    (world.inbox / "papers" / "death.txt").write_text(text)
    assert bring(world)["papers/death.txt"].state == "added"
    doc = artifacts(world)[0]
    assert (doc["title"], doc["original_name"], doc["source"], doc["status"]) == ("death", "death.txt", "Inbox", "new")
    assert doc["file"].startswith("originals/") and (world.library.folder / doc["file"]).read_text() == text
    assert (world.inbox / "papers" / "death.txt").read_text() == text
    world.model.readings.append({"transcription": text, **reading})
    world.run()
    assert artifacts(world)[0]["status"] == "read"
    assert world.db.one("SELECT 1 FROM action WHERE phase = 'Inbox' AND status = 'success'")


def test_it_waits_for_a_file_to_finish_copying(world: World) -> None:
    (world.inbox / "death.txt").write_text("DEATH REC")
    assert world.intake.look() == 0 and world.intake.files[0].state == "waiting"
    (world.inbox / "death.txt").write_text("DEATH RECORD in full")
    assert world.intake.look() == 0
    assert world.intake.look() == 1
    assert world.intake.look() == 0


def test_a_second_copy_is_kept_once_and_a_changed_file_is_new(world: World) -> None:
    for name in ("a.txt", "b.txt"):
        (world.inbox / name).write_text("one record")
    files = bring(world)
    assert files["a.txt"].artifact_id == files["b.txt"].artifact_id and len(artifacts(world)) == 1
    (world.inbox / "a.txt").write_text("another record")
    bring(world)
    assert len(artifacts(world)) == 2


def test_a_deleted_artifact_does_not_come_back(world: World) -> None:
    (world.inbox / "a.txt").write_text("one record")
    bring(world)
    with world.db.tx() as conn:
        conn.execute("DELETE FROM artifact")
    bring(world)
    assert not artifacts(world)


def test_a_bad_file_is_explained_once_and_holds_up_nothing(world: World) -> None:
    (world.inbox / "a.docx").write_bytes(b"PK\x03\x04\0\0")
    (world.inbox / "b.ged").write_text("0 HEAD\n1 CHAR UTF-8")
    (world.inbox / "c.txt").write_text("a record")
    for litter in (".DS_Store", "Thumbs.db", "scan.pdf.part", "~$letter.docx"):
        (world.inbox / litter).write_text("x")
    bring(world)
    files = bring(world)
    assert set(files) == {"a.docx", "b.ged", "c.txt"}
    assert "not supported" in files["a.docx"].problem and "Trees page" in files["b.ged"].problem
    assert files["c.txt"].state == "added"
    assert world.db.value("SELECT count(*) FROM event WHERE kind = 'error'") == 2


def test_a_file_that_cannot_be_opened_is_tried_again(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox_module, "RETRY", 0)
    (world.inbox / "a.txt").write_text("a record")
    (world.inbox / "b.txt").write_text("b record")
    real = Path.open

    def refuse(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == "a.txt":
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", refuse)
        bring(world)
        files = bring(world)
    assert "not allowed" in files["a.txt"].problem and files["b.txt"].state == "added"
    assert world.db.value("SELECT count(*) FROM event WHERE kind = 'error'") == 1
    assert bring(world)["a.txt"].state == "added"


def test_what_earlier_versions_noted_is_understood(world: World) -> None:
    for name in ("done.txt", "failed.txt"):
        path = world.inbox / name
        path.write_text(name)
        world.db.set(f"inbox:{name}", [path.stat().st_size, path.stat().st_mtime_ns])
    world.db.log("app", "error", "failed.txt in the inbox could not be added: [Errno 13] Permission denied")
    bring(world)
    assert [a["title"] for a in artifacts(world)] == ["failed"]


def test_a_printed_or_copied_familysearch_page_never_reaches_a_model(world: World) -> None:
    pdf = (Path(__file__).parent / "files" / "printed-census.pdf").read_bytes()
    (world.inbox / "census.pdf").write_bytes(pdf)
    (world.inbox / "death.txt").write_text(DEATH)
    (world.inbox / "note.txt").write_text(f"Look at {ARK} again")
    bring(world)
    docs = {a["original_name"]: a for a in artifacts(world)}
    assert {n: (a["ai_allowed"], a["status"]) for n, a in docs.items()} == {
        "census.pdf": (0, "read"), "death.txt": (0, "read"), "note.txt": (0, "manual")}
    assert docs["death.txt"]["source"] == "FamilySearch" and docs["death.txt"]["url"] == ARK
    assert world.db.value("SELECT count(*) FROM reading WHERE checked = 0") == 2
    world.run()
    assert not world.model.prompts


def test_the_app_shows_what_became_of_each_file(inside: TestClient) -> None:  # noqa: F811
    intake = inside.app.state.services.inbox  # type: ignore[attr-defined]
    intake.folder.mkdir()
    (intake.folder / "a.txt").write_text("a record")
    (intake.folder / "b.bin").write_bytes(b"\0")
    intake.look()
    intake.look()
    a, b = inside.get("/api/inbox").json()
    assert (a["state"], a["status"], b["state"]) == ("added", "new", "problem")
    assert any("1 item in the inbox" in w for w in inside.get("/api/home").json()["warnings"])
    inside.delete(f"/api/artifact/{a['artifact_id']}")
    assert inside.get("/api/inbox").json()[0]["status"] == "deleted"


def test_files_are_added_while_the_agent_is_paused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox_module, "EVERY", 0.05)
    (tmp_path / "inbox").mkdir()
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", hosts=["testserver"])
    app.state.services.db.set("paused", True)
    with TestClient(app):
        (tmp_path / "inbox" / "a.txt").write_text("a record")
        deadline = time.monotonic() + 10
        while not app.state.services.db.one("SELECT 1 FROM artifact") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert app.state.services.db.one("SELECT 1 FROM artifact")


def test_files_an_earlier_version_added_are_listed_with_their_artifact(inside: TestClient) -> None:  # noqa: F811
    s = inside.app.state.services  # type: ignore[attr-defined]
    s.inbox.folder.mkdir()
    for name in ("kept.txt", "gone.txt"):
        path = s.inbox.folder / name
        path.write_text(name)
        s.db.set(f"inbox:{name}", [path.stat().st_size, path.stat().st_mtime_ns])
    with s.db.change("app", "artifact", "Added kept.txt from the inbox") as c:
        kept, _ = s.library.add(c, b"kept.txt", "kept", source="Inbox")
    for _ in range(3):
        assert s.inbox.look() == 0
    assert [(x["name"], x["state"], x["artifact_id"], x["status"]) for x in inside.get("/api/inbox").json()] == [
        ("gone.txt", "added", None, "deleted"), ("kept.txt", "added", kept, "new")]
