from __future__ import annotations

import shutil
import sqlite3
from collections import namedtuple
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import World

from genealogy_agent import backup
from genealogy_agent.artifacts import Library
from genealogy_agent.backup import Backups
from genealogy_agent.db import Database


@pytest.fixture(autouse=True)
def roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests must not depend on how full the disk is."""
    space(monkeypatch, 10**12)


def space(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _: usage(10**13, 0, free))


def add(world: World, text: str) -> str:
    with world.db.change("you", "artifact", "Uploaded") as c:
        doc, _ = world.library.add(c, text.encode(), text)
    return world.db.value("SELECT file FROM artifact WHERE id = ?", doc)


def delete(world: World, file: str) -> None:
    d = world.db.one("SELECT * FROM artifact WHERE file = ?", file)
    with world.db.tx() as conn:
        conn.execute("DELETE FROM artifact WHERE id = ?", (d["id"],))
    world.library.delete(d)


def copies(world: World) -> set[str]:
    folder = world.db.backup_dir
    return {p.relative_to(folder).as_posix() for p in (folder / "originals").rglob("*") if p.is_file()}


def test_each_original_is_copied_once(world: World) -> None:
    first = add(world, "Birth record")
    world.agent._daily_backup()
    copy = world.db.backup_dir / first
    assert copy.read_text() == "Birth record"
    made = copy.stat().st_mtime_ns, copy.stat().st_ino
    second = add(world, "Death record")
    world.agent._daily_backup()  # not due yet
    assert copies(world) == {first}
    world.time += timedelta(days=1)
    world.agent._daily_backup()
    assert copies(world) == {first, second}
    assert made == (copy.stat().st_mtime_ns, copy.stat().st_ino)
    assert world.agent.backups.status() == {"saved": 2, "total": 2, "problem": ""}


def test_a_backup_folder_alone_restores_everything(world: World, tmp_path: Path) -> None:
    kept, deleted = add(world, "Birth record"), add(world, "Deleted later")
    saved = world.agent.backups.run("daily")
    delete(world, deleted)
    world.agent.backups.run("daily")

    new = tmp_path / "new computer"
    shutil.copytree(world.db.backup_dir, new / "backups")
    shutil.copy(saved, new / "genealogy.sqlite3")
    db = Database(new / "genealogy.sqlite3")
    library = Library(db, new / "library")
    assert Backups(db, library).restore_missing() == 2
    assert {library.text(a) for a in db.all("SELECT * FROM artifact")} == {"Birth record", "Deleted later"}
    assert (new / "library" / kept).is_file()
    assert Backups(db, library).restore_missing() == 0


def test_a_deleted_record_leaves_with_the_last_backup_that_mentions_it(world: World) -> None:
    kept, deleted = add(world, "Keep"), add(world, "Delete")
    saved = world.agent.backups.run("daily")
    delete(world, deleted)
    world.agent.backups.run("daily")
    assert copies(world) == {kept, deleted}
    saved.unlink()
    world.agent.backups.run("daily")
    assert copies(world) == {kept}
    assert not [p for p in world.db.backup_dir.iterdir() if p.name.endswith(("-wal", "-shm", ".partial"))]


def test_nothing_is_dropped_while_a_backup_cannot_be_read(world: World) -> None:
    file = add(world, "Delete")
    world.agent.backups.run("daily").write_bytes(b"not a database" * 100)
    delete(world, file)
    world.agent.backups.run("daily")
    assert copies(world) == {file} and world.agent.backups.status()["problem"]


def test_damaged_files_are_neither_backed_up_nor_restored(world: World) -> None:
    good, bad = add(world, "Good"), add(world, "Bad")
    (world.library.folder / bad).write_text("scrambled")
    world.agent.backups.run("daily")
    assert copies(world) == {good} and "Bad" in world.agent.backups.status()["problem"]
    (world.library.folder / good).unlink()
    (world.db.backup_dir / good).write_text("scrambled")
    assert world.agent.backups.restore_missing() == 0
    assert not (world.library.folder / good).exists()


def test_a_full_disk_still_gets_the_database_backup(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    file = add(world, "Birth record")
    space(monkeypatch, 1000)
    saved = world.agent.backups.run("daily")
    assert sqlite3.connect(saved).execute("SELECT count(*) FROM artifact").fetchone()[0] == 1
    assert not copies(world) and "almost full" in world.agent.backups.status()["problem"]
    space(monkeypatch, 10**12)
    world.agent.backups.run("daily")
    assert copies(world) == {file} and not world.agent.backups.status()["problem"]


def test_a_failed_daily_backup_does_not_stop_the_work(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    tries = 0

    def full(self: Database, label: str = "", keep: int = 14) -> Path:
        nonlocal tries
        tries += 1
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(Database, "backup", full)
        world.agent._daily_backup()
        assert "could not be backed up (No space left" in world.agent.backups.status()["problem"]
        world.time += timedelta(minutes=59)
        world.agent._daily_backup()  # too soon for another try
        assert tries == 1 and not world.db.get("last_backup")
        with pytest.raises(OSError):  # whoever presses "Back up now" is told
            world.agent.backups.run("manual")
    world.time += timedelta(minutes=1)
    world.agent._daily_backup()
    assert world.db.get("last_backup") and not world.agent.backups.status()["problem"]
    assert list(world.db.backup_dir.glob("*-daily.sqlite3"))


def test_settings_and_added_sources_are_copied(world: World) -> None:
    data, saved = world.db.backup_dir.parent, world.db.backup_dir / "settings"
    (data / "connectors" / "__pycache__").mkdir(parents=True)
    (data / "connectors" / "parish.py").write_text("# a source")
    world.settings.update({"monthly_limit": 7})
    world.agent.backups.run("daily")
    good = (saved / "config.yaml").read_text()
    assert "monthly_limit: 7" in good and (saved / "connectors" / "parish.py").read_text() == "# a source"
    for broken in ("endpoints: [", "monthly_limit: lots", ""):
        world.settings.path.write_text(broken)
        world.agent.backups.run("daily")
        assert (saved / "config.yaml").read_text() == good
    world.settings.path.write_text("monthly_limit: 8")
    world.agent.backups.run("daily")
    assert (saved / "config.yaml").read_text() == "monthly_limit: 8"
    assert {p.name for p in saved.rglob("*")} == {"config.yaml", "connectors", "parish.py"}
    assert not world.agent.backups.status()["problem"]


def test_settings_that_cannot_be_copied_are_reported(world: World) -> None:
    world.db.backup_dir.mkdir(exist_ok=True)
    (world.db.backup_dir / "settings").write_text("in the way")
    file = add(world, "Birth record")
    world.agent.backups.run("daily")
    assert copies(world) == {file} and "settings could not be backed up" in world.agent.backups.status()["problem"]
