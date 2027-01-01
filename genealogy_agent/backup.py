"""Backups of the database, of every original record, and of the settings and added sources.

The database is copied whole each time. Originals never change once stored, so each is copied once and then left alone:

    backups/genealogy-<time>-daily.sqlite3
    backups/originals/ab/cd/<assetId>.jpg
    backups/settings/config.yaml, and connectors/ with the sources the user added

A copy stays for as long as the library or any kept database backup mentions it, so every backup listed can be restored
in full. Previews are left out because the app makes them again. Of the settings and added sources, only the newest is
kept.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import yaml

from .artifacts import Library
from .db import Database
from .settings import Settings

log = logging.getLogger(__name__)
# Every file to keep
KEPT = ("(SELECT file, sha256 FROM artifact UNION ALL SELECT file, sha256 FROM attachment "
        "UNION ALL SELECT file, sha256 FROM photo)")
SPARE = 1024**3  # copying stops before the disk has less than this left, because a full disk would stop the app


class Backups:
    def __init__(self, db: Database, library: Library) -> None:
        self.db, self.library = db, library
        self.folder = db.backup_dir
        self._busy = threading.Lock()  # the daily backup and "Back up now" may meet

    def run(self, label: str) -> Path:
        """Back up everything. A problem with the files is noted, never allowed to cost the database backup.

        A database that cannot be copied is noted as well, and then raised.
        """
        with self._busy:
            try:
                target = self.db.backup(label)
            except (OSError, sqlite3.Error) as exc:
                self._note(f"The database could not be backed up ({getattr(exc, 'strerror', None) or exc}).")
                raise
            try:
                problem = self._save_originals()
                self._prune()
            except (OSError, sqlite3.Error) as exc:
                log.exception("Could not back up the records")
                problem = f"Some records could not be backed up ({getattr(exc, 'strerror', None) or exc})."
            try:
                self._save_settings()
            except OSError as exc:
                log.exception("Could not back up the settings")
                problem = f"{problem} The settings could not be backed up ({exc.strerror or exc}).".strip()
            log.info("The backup is done. %s", problem or "All went well.")
            self._note(problem)
            return target

    def status(self) -> dict[str, Any]:
        """How many originals have a copy, and what went wrong last time."""
        files = [a["file"] for a in self.db.all("SELECT file FROM artifact")]
        return {"saved": sum((self.folder / f).is_file() for f in files), "total": len(files),
                "problem": self.db.get("backup_problem", "")}

    def restore_missing(self) -> int:
        """Put back any original the library has lost, such as after a database backup was restored."""
        restored = 0
        for a in self.db.all(f"SELECT * FROM {KEPT}"):
            original, copy = self.library.folder / a["file"], self.folder / a["file"]
            if original.exists() or not copy.is_file():
                continue
            try:
                if _copy(copy, original, a["sha256"]):
                    restored += 1
                    log.info("Restored %s from its backup", a["file"])
                else:
                    log.error("The backup of %s is damaged, so it was not restored", a["file"])
            except OSError:
                log.exception("Could not restore %s", a["file"])
        if restored:
            self.db.log("app", "backup", f"Restored {restored} original record{'s' * (restored != 1)} from the backups")
        return restored

    def _save_originals(self) -> str:
        """Copy the originals that have no copy yet. Returns what went wrong, or nothing."""
        lost: list[str] = []
        for a in self.db.all(
                "SELECT id, title, file, sha256 FROM artifact UNION ALL SELECT a.id, a.title, x.file, x.sha256 "
                "FROM attachment x JOIN artifact a ON a.id = x.artifact_id UNION ALL SELECT -h.id, 'a photo of ' || "
                "p.given || ' ' || p.surname, h.file, h.sha256 FROM photo h JOIN person p ON p.id = h.person_id "
                "ORDER BY 1"):
            original, copy = self.library.folder / a["file"], self.folder / a["file"]
            if copy.is_file():
                continue
            try:
                copy.parent.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(copy.parent).free - original.stat().st_size < SPARE:
                    return "The disk is almost full, so some records are not backed up. Free some space."
                good = _copy(original, copy, a["sha256"])
                log.debug("Backed up %s", a["file"]) if good else log.warning("%s is damaged", a["file"])
            except FileNotFoundError:
                good = False
            # It may have been deleted on purpose while this was running.
            if not good and self.db.value("SELECT 1 FROM artifact WHERE id = ?1 UNION SELECT 1 FROM photo "
                                          "WHERE id = -?1", a["id"]):
                lost.append(a["title"])
        if not lost:
            return ""
        more = f" and {len(lost) - 3} more" if len(lost) > 3 else ""
        return f"These records are missing or damaged, so they could not be backed up: {', '.join(lost[:3])}{more}."

    def _save_settings(self) -> None:
        """Copy config.yaml and the sources the user added, from the folder that holds the backups."""
        data, target = self.folder.parent, self.folder / "settings"
        config = data / "config.yaml"
        if config.is_file():
            content = config.read_bytes()
            try:
                Settings.model_validate(yaml.safe_load(content))
            except (ValueError, yaml.YAMLError):
                log.warning("config.yaml has a mistake in it, so its last good copy was kept")
            else:
                _put(target / "config.yaml", content)
        for path in sorted((data / "connectors").glob("*")):
            if path.is_file():
                _put(target / "connectors" / path.name, path.read_bytes())

    def _prune(self) -> None:
        """Drop copies of deleted records once no kept database backup mentions them."""
        wanted = {a["file"] for a in self.db.all(f"SELECT file FROM {KEPT}")}
        extra = [p for p in (self.folder / "originals").rglob("*")
                 if p.is_file() and p.relative_to(self.folder).as_posix() not in wanted]
        if not extra:
            return
        for path in self.folder.glob("*.sqlite3"):
            # A backup never changes, and "immutable" keeps SQLite from leaving helper files beside it.
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as old:
                # Backups from version 2 have no artifact table. Their files were never copied here.
                # The files beside a record came later still, so a backup may lack that table too.
                for table in ("artifact", "attachment"):
                    if old.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                        wanted |= {r[0] for r in old.execute(f"SELECT file FROM {table}")}
        for path in extra:
            if path.relative_to(self.folder).as_posix() not in wanted:
                path.unlink(missing_ok=True)
                log.debug("Deleted the copy of %s, which no backup mentions", path.name)

    def _note(self, problem: str) -> None:
        if problem and problem != self.db.get("backup_problem", ""):
            self.db.log("app", "error", problem)
        self.db.set("backup_problem", problem)


def _put(target: Path, content: bytes) -> None:
    """Write a file under another name first, so that a failure leaves the earlier copy whole."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    try:
        partial.write_bytes(content)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _copy(source: Path, target: Path, sha256: str) -> bool:
    """Copy a file into place only if its content is what the database expects."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as src, partial.open("wb") as dst:
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        if digest.hexdigest() != sha256:
            return False
        partial.replace(target)
        return True
    finally:
        partial.unlink(missing_ok=True)
