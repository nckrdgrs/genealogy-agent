"""Moving the files dropped into the inbox folder into the library.

It runs beside the research, so a file is stored within seconds even while the agent is paused, resting or busy with
a slow model. A file may be the only copy there is, so it leaves the inbox only once the stored one has been read back
and found to be the same. Whatever could not be stored stays where it is.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import private
from .actions import ActionLog
from .artifacts import MAX_BYTES, ArtifactError, Library, sniff
from .connectors import Registry
from .db import Database
from .pasted import ARK, Draft, PasteError, read_page
from .printed import Printed, read_print
from .reading import save

EVERY = 5.0  # seconds between looks. Folders shared into Docker do not reliably announce new files.
RETRY = 60.0  # seconds before trying a file again that could not be opened, stored or removed
SETTLED = 60.0  # seconds a folder must stay empty before it is removed, as more may be on its way into it
LITTER = {".ds_store", "thumbs.db", "desktop.ini"}
UNFINISHED = (".part", ".partial", ".crdownload", ".download", ".tmp")
log = logging.getLogger(__name__)


@dataclass
class Dropped:
    """A file still in the inbox, and why."""

    name: str
    state: str  # waiting, problem (not added), stuck (added but not removed) or deleted (its artifact was)
    problem: str = ""
    artifact_id: int | None = None


def _reason(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "The app is not allowed to open it. Make it readable for everyone, and the app will try again."
    if isinstance(exc, OSError):
        return f"It could not be opened or stored ({exc.strerror or type(exc).__name__}). The app will try again."
    if isinstance(exc, sqlite3.Error):
        return "The database could not store it. The app will try again."
    if isinstance(exc, ArtifactError):
        return str(exc)
    return f"It could not be read ({type(exc).__name__})."


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


class Inbox:
    def __init__(self, db: Database, library: Library, registry: Registry, actions: ActionLog, folder: Path | None,
                 added: Callable[[], None] = lambda: None) -> None:
        self.db, self.library, self.registry, self.actions = db, library, registry, actions
        self.folder, self.added = folder, added
        self.files: list[Dropped] = []  # as of the last look
        self._sizes: dict[str, tuple[int, int]] = {}
        self._again: dict[str, float] = {}  # when to try a file again
        self._emptied: set[Path] = set()  # folders that files were moved out of
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        log.info("Watching the inbox at %s", self.folder)
        self._thread = threading.Thread(target=self._run, name="inbox", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 8) -> None:
        self._closing.set()
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._closing.is_set():
            try:
                self.look()
            except Exception:  # the next look may go better
                log.exception("Could not look through the inbox")
            self._closing.wait(EVERY)

    def look(self) -> int:
        """Go through the folder once. Returns how many files were brought in."""
        found, new = [], 0
        for path, trouble in self._walk():
            if self._closing.is_set():
                return new
            # Names that are not valid text are legal on Linux, but cannot be stored or shown.
            name = str(path.relative_to(self.folder)).encode(errors="replace").decode()  # type: ignore[arg-type]
            if trouble:
                found.append(self._trouble(name, trouble))
                continue
            file, fresh = self._file(path, name)
            if file:
                found.append(file)
            new += fresh
        self.files = found
        self._tidy()
        if new:
            self.added()
        return new

    def _walk(self) -> list[tuple[Path, OSError | None]]:
        """Every file worth a look, and every folder that cannot be opened."""
        if not self.folder or not self.folder.is_dir():
            return []
        found: list[tuple[Path, OSError | None]] = []

        def closed(exc: OSError) -> None:
            found.append((Path(exc.filename), exc))

        for top, folders, names in os.walk(self.folder, onerror=closed):
            folders[:] = [x for x in folders if not x.startswith(".")]
            found += [(Path(top) / x, None) for x in names if not x.startswith((".", "~$"))
                      and x.lower() not in LITTER and not x.lower().endswith(UNFINISHED)]
        return sorted(found, key=lambda x: x[0])

    def _file(self, path: Path, name: str) -> tuple[Dropped | None, bool]:
        """Why a file is still here, or nothing once it has moved, and whether it was brought in just now."""
        if path.is_symlink():
            return Dropped(name, "problem", "It is a link to another place. Put the file itself here."), False
        try:
            stat = path.stat()
        except FileNotFoundError:
            return Dropped(name, "waiting"), False
        except OSError as exc:
            return self._trouble(name, exc), False
        stamp = (stat.st_size, stat.st_mtime_ns)
        seen = self.db.get(f"inbox:{name}")
        if isinstance(seen, list):  # noted by version 3.12 or earlier, which gave up after any failure
            seen = self._from_before(path, seen, stamp)
            self.db.set(f"inbox:{name}", seen)
        if seen and seen["stamp"] == list(stamp):
            if not seen["problem"]:
                return self._move_out(path, name, stamp, seen["artifact"], told=True), False
            if not seen["again"] or time.monotonic() < self._again.get(name, 0):
                return Dropped(name, "problem", seen["problem"]), False
        elif self._sizes.get(name) != stamp:  # still being copied; look again next time round
            self._sizes[name] = stamp
            log.info("Saw %s in the inbox, %s KB. It is taken in once it stops changing", name,
                     f"{stat.st_size / 1024:,.0f}")
            return Dropped(name, "waiting"), False
        now = self._bring_in(path, name, seen["problem"] if seen else "")
        self.db.set(f"inbox:{name}", {"stamp": stamp, **now})
        if now["problem"]:
            return Dropped(name, "problem", now["problem"]), False
        return self._move_out(path, name, stamp, now["artifact"]), True

    def _move_out(self, path: Path, name: str, stamp: tuple[int, int], artifact: int | None,
                  told: bool = False) -> Dropped | None:
        """Remove a file that was added, if the library holds the very same bytes."""
        doc = self.db.one("SELECT sha256, file FROM artifact WHERE id = ?", artifact)
        if not doc:
            return Dropped(name, "deleted", "You deleted its record, so it is not added again. Delete this file too, "
                                            "or rename it to add it once more.", artifact)
        before = next((x for x in self.files if x.name == name and x.state == "stuck"), None)
        if before and time.monotonic() < self._again.get(name, 0):
            return before
        problem = ""
        if not os.access(path.parent, os.W_OK):
            problem = ("It was added, but the app is not allowed to remove files from this folder. Check that the "
                       "inbox line in compose.yaml does not end in :ro, and that the folder can be written to.")
        else:
            try:
                if _digest(self.library.folder / doc["file"]) != doc["sha256"]:
                    problem = "It was added, but the stored copy is damaged, so this one was left in place."
                elif _digest(path) != doc["sha256"] or _stamp(path) != stamp:
                    return Dropped(name, "waiting")  # it changed just now, and the next look adds the new version
                else:
                    path.unlink()
                    log.info("Took %s out of the inbox, now that it is stored", name)
            except OSError as exc:
                problem = ("It was added, but the stored copy could not be compared or this one not removed "
                           f"({exc.strerror or type(exc).__name__}).")
        if problem:
            self._again[name] = time.monotonic() + RETRY
            if not before or before.problem != problem:
                self.db.log("app", "error", f"{name} is still in the inbox. {problem}", artifact_id=artifact)
            return Dropped(name, "stuck", problem, artifact)
        self._emptied.add(path.parent)
        self._sizes.pop(name, None)
        with self.db.tx() as conn:  # so that the same file can be dropped in again
            conn.execute("DELETE FROM kv WHERE key = ?", (f"inbox:{name}",))
        if told:
            self.db.log("app", "artifact", f"Removed {name} from the inbox, because the app holds the same file",
                        artifact_id=artifact)
        return None

    def _tidy(self) -> None:
        """Remove the subfolders that files were moved out of, once nothing is left in them."""
        for folder in sorted(self._emptied, reverse=True):  # the deepest first
            try:
                if folder == self.folder or not folder.exists():
                    self._emptied.discard(folder)
                    continue
                inside = list(folder.iterdir())
                if any(x.name.lower() not in LITTER for x in inside) or time.time() - folder.stat().st_mtime < SETTLED:
                    continue
                for x in inside:
                    x.unlink()
                folder.rmdir()
                log.debug("Removed the empty folder %s from the inbox", folder.name)
                self._emptied.discard(folder)
                self._emptied.add(folder.parent)
            except OSError:  # an empty folder does no harm
                self._emptied.discard(folder)

    def _bring_in(self, path: Path, name: str, before: str) -> dict[str, Any]:
        try:
            with path.open("rb") as file:
                data = file.read(MAX_BYTES + 1)
            with self.actions.run("Inbox", f"Adding {name}") as action:
                doc_id, action.detail = self._store(path, name, data)
            return {"artifact": doc_id, "problem": "", "again": False}
        except Exception as exc:  # one bad file must not hold up the others
            again = isinstance(exc, (OSError, sqlite3.Error))
            if not isinstance(exc, (ArtifactError, OSError)):
                log.exception("Could not add a file from the inbox")
            if again:
                self._again[name] = time.monotonic() + RETRY
            problem = _reason(exc)
            if problem != before:
                self.db.log("app", "error", f"{name} in the inbox could not be added: {problem}")
            return {"artifact": None, "problem": problem, "again": again}

    def _store(self, path: Path, name: str, data: bytes) -> tuple[int, str]:
        url, draft, barred = self._page(data)
        with self.db.change("app", "artifact", f"Added {name} from the inbox", source="Inbox") as c:
            doc_id, fresh = self.library.add(
                c, data, draft.title if draft else path.stem, source=draft.source if draft else "Inbox",
                url=draft.url if draft else url,
                ai_allowed=not barred, original_name=name)
            c.conn.execute("UPDATE event SET artifact_id = ?, message = ? WHERE id = ?", (
                doc_id, f"Added {name} from the inbox" if fresh else f"{name} in the inbox was already here",
                c.event_id))
            if fresh:
                private.guard(self.db, self.library, c, doc_id)
            if fresh and draft:
                pages = c.conn.execute("SELECT pages FROM artifact WHERE id = ?", (doc_id,)).fetchone()[0]
                save(c.conn, doc_id, draft.reading, "the app", pages=(1, pages))
                c.conn.execute("UPDATE artifact SET status = 'read', pages_read = pages WHERE id = ?", (doc_id,))
        if not fresh:
            return doc_id, "It was already here"
        if draft:
            return doc_id, "Stored and read without a model, as its source requires"
        return doc_id, "Stored. Its source bars models, so type in what it says" if barred \
            else "Stored, waiting to be read"

    def _page(self, data: bytes) -> tuple[str, Draft | None, bool]:
        """The address a printed or copied web page came from, and whether its source bars models.

        The page of a source that bars them, such as FamilySearch, is read by plain code, as when it is pasted.
        """
        if len(data) > MAX_BYTES:
            return "", None, False
        mime = sniff(data)
        try:
            if mime == "application/pdf":
                page = read_print(data)
            elif mime == "text/plain":
                page = Printed(data.decode(), "", "")
            else:
                return "", None, False
        except PasteError:
            return "", None, False
        cited = ARK.search(page.text)
        url = page.url or (cited[0] if cited else "")
        if not url or self.registry.page_ai_allowed(url):
            return url, None, False
        try:
            draft = read_page(page.text, url, page.title)
        except PasteError:
            return url, None, True
        return url, draft if draft.details >= 3 else None, True

    def _trouble(self, name: str, exc: OSError) -> Dropped:
        """A folder or file that cannot even be looked at. It is noted in the trail once."""
        name = "The inbox folder" if name == "." else name
        problem = _reason(exc)
        if not any(x.name == name and x.problem == problem for x in self.files):
            self.db.log("app", "error", f"{name} could not be opened in the inbox: {problem}")
        return Dropped(name, "problem", problem)

    def _from_before(self, path: Path, seen: list[int], stamp: tuple[int, int]) -> dict[str, Any]:
        """The note of an earlier version, filled in with the artifact the file became, if it is still kept."""
        problem, artifact = self._failed_before(path.name), None
        if not problem and seen == list(stamp):
            try:
                artifact = self.db.value("SELECT id FROM artifact WHERE sha256 = ?", _digest(path))
            except OSError as exc:
                problem = _reason(exc)
        return {"stamp": seen, "artifact": artifact, "problem": problem, "again": bool(problem)}

    def _failed_before(self, file_name: str) -> str:
        start = f"{file_name} in the inbox could not be added: "
        message = self.db.value("SELECT message FROM event WHERE kind = 'error' AND substr(message, 1, ?) = ? "
                                "ORDER BY id DESC", len(start), start)
        return message.removeprefix(start) if message else ""
