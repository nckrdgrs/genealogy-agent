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
    assert not bring(world)
    doc = artifacts(world)[0]
    assert (doc["title"], doc["original_name"]) == ("death", "papers/death.txt")
    assert (doc["source"], doc["status"]) == ("Inbox", "new")
    assert doc["file"].startswith("originals/") and (world.library.folder / doc["file"]).read_text() == text
    assert not (world.inbox / "papers" / "death.txt").exists()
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


def test_a_second_copy_is_kept_once_and_leaves_the_inbox_too(world: World) -> None:
    for name in ("a.txt", "b.txt"):
        (world.inbox / name).write_text("one record")
    assert not bring(world) and not list(world.inbox.iterdir())
    assert len(artifacts(world)) == 1
    (world.inbox / "a.txt").write_text("one record")  # dropped in again later
    assert not bring(world) and not list(world.inbox.iterdir())
    assert len(artifacts(world)) == 1


def test_a_file_stays_unless_the_stored_copy_is_the_same(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox_module, "RETRY", 0)
    real = world.library._write
    with monkeypatch.context() as m:
        m.setattr(world.library, "_write", lambda path, data: real(path, data[:-1]))
        (world.inbox / "a.txt").write_text("one record")
        file = bring(world)["a.txt"]
    assert file.state == "stuck" and "damaged" in file.problem
    assert (world.inbox / "a.txt").read_text() == "one record"
    world.intake.look()
    assert world.db.value("SELECT count(*) FROM event WHERE kind = 'error'") == 1
    real(world.library.folder / artifacts(world)[0]["file"], b"one record")
    assert not bring(world) and not (world.inbox / "a.txt").exists()


def test_a_file_in_a_folder_the_app_may_not_change_is_added_and_explained(world: World,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    (world.inbox / "a.txt").write_text("one record")
    monkeypatch.setattr(inbox_module.os, "access", lambda *_: False)
    file = bring(world)["a.txt"]
    assert file.state == "stuck" and "compose.yaml" in file.problem and len(artifacts(world)) == 1
    assert (world.inbox / "a.txt").exists()


def test_a_file_changed_while_it_was_added_is_not_lost(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    path = world.inbox / "a.txt"
    path.write_text("first version")
    world.intake.look()
    store = world.intake._store

    def slow(*args: Any) -> Any:
        done = store(*args)
        path.write_text("second, longer version")
        return done

    with monkeypatch.context() as m:
        m.setattr(world.intake, "_store", slow)
        world.intake.look()
    assert path.exists()
    bring(world)
    assert not path.exists()
    assert [world.library.text(a) for a in artifacts(world)] == ["first version", "second, longer version"]


def test_emptied_subfolders_go_and_others_stay(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    (world.inbox / "box" / "letters").mkdir(parents=True)
    (world.inbox / "mine").mkdir()
    (world.inbox / "box" / "letters" / "a.txt").write_text("one record")
    (world.inbox / "box" / "letters" / ".DS_Store").write_text("x")
    bring(world)
    assert (world.inbox / "box" / "letters").exists()  # more may still be on its way
    monkeypatch.setattr(inbox_module, "SETTLED", -1)
    bring(world)
    assert [x.name for x in world.inbox.iterdir()] == ["mine"]


def test_a_bad_file_is_explained_once_and_holds_up_nothing(world: World) -> None:
    (world.inbox / "a.docx").write_bytes(b"PK\x03\x04\0\0")
    (world.inbox / "b.ged").write_text("0 HEAD\n1 CHAR UTF-8")
    (world.inbox / "c.txt").write_text("a record")
    for litter in (".DS_Store", "Thumbs.db", "scan.pdf.part", "~$letter.docx"):
        (world.inbox / litter).write_text("x")
    bring(world)
    files = bring(world)
    assert set(files) == {"a.docx", "b.ged"} and len(artifacts(world)) == 1
    assert "not supported" in files["a.docx"].problem and "Trees page" in files["b.ged"].problem
    assert (world.inbox / "a.docx").exists() and (world.inbox / "b.ged").exists()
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
    assert "not allowed" in files["a.txt"].problem and "b.txt" not in files
    assert world.db.value("SELECT count(*) FROM event WHERE kind = 'error'") == 1
    assert not bring(world) and len(artifacts(world)) == 2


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


def test_the_app_shows_what_is_left_in_the_inbox(inside: TestClient) -> None:  # noqa: F811
    intake = inside.app.state.services.inbox  # type: ignore[attr-defined]
    intake.folder.mkdir()
    (intake.folder / "a.txt").write_text("a record")
    (intake.folder / "b.bin").write_bytes(b"\0")
    intake.look()
    intake.look()
    assert [(x["name"], x["state"]) for x in inside.get("/api/inbox").json()] == [("b.bin", "problem")]
    assert any("1 item in the inbox" in w for w in inside.get("/api/home").json()["warnings"])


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


@pytest.mark.parametrize("version", ["3.12", "3.14"])
def test_files_an_earlier_version_left_behind_are_cleared(world: World, version: str) -> None:
    with world.db.change("app", "artifact", "Added kept.txt from the inbox") as c:
        kept, _ = world.library.add(c, b"kept.txt", "kept", source="Inbox")
    for name, artifact in (("kept.txt", kept), ("gone.txt", None)):
        path = world.inbox / name
        path.write_text(name)
        stamp = [path.stat().st_size, path.stat().st_mtime_ns]
        world.db.set(f"inbox:{name}", stamp if version == "3.12" else {
            "stamp": stamp, "artifact": artifact, "problem": "", "again": False})
    files = bring(world)
    assert [x.name for x in world.inbox.iterdir()] == ["gone.txt"]  # the only copy, as its artifact was deleted
    assert files["gone.txt"].state == "deleted" and len(artifacts(world)) == 1
    assert world.db.one("SELECT 1 FROM event WHERE message LIKE 'Removed kept.txt%' AND artifact_id = ?", kept)
