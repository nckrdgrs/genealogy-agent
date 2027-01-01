"""The one local database, with an undo journal for every change to the tree."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .migrations import MIGRATIONS

SCHEMA_VERSION = MIGRATIONS[-1][0]
SLOW = 0.5  # seconds after which a question or a change is worth a line in the log

log = logging.getLogger(__name__)

# Format 1, kept as it was. New databases start here too and run every step in migrations.py, so there is one path.
# AUTOINCREMENT matters: undo relies on a deleted row's id never being used again.
SCHEMA = """
CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE secret (key TEXT PRIMARY KEY, value BLOB NOT NULL);
CREATE TABLE session (token_hash TEXT PRIMARY KEY, expires_at TEXT NOT NULL);

-- The tree -----------------------------------------------------------------
CREATE TABLE person (
  id INTEGER PRIMARY KEY AUTOINCREMENT, given TEXT NOT NULL DEFAULT '', surname TEXT NOT NULL DEFAULT '',
  sex TEXT NOT NULL DEFAULT '' CHECK (sex IN ('', 'M', 'F')),
  living TEXT NOT NULL DEFAULT 'unknown' CHECK (living IN ('yes', 'no', 'unknown')),
  status TEXT NOT NULL CHECK (status IN ('confirmed', 'provisional')),
  origin TEXT NOT NULL CHECK (origin IN ('you', 'import', 'agent')),
  notes TEXT NOT NULL DEFAULT '', xref TEXT, created_at TEXT NOT NULL);
CREATE TABLE person_name (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  given TEXT NOT NULL, surname TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'other');
CREATE TABLE fact (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  type TEXT NOT NULL, date TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '',
  value TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('confirmed', 'provisional', 'imported')),
  record_person_id INTEGER REFERENCES record_person(id) ON DELETE SET NULL,
  proposal_id INTEGER REFERENCES proposal(id));
CREATE TABLE parent_link (
  id INTEGER PRIMARY KEY AUTOINCREMENT, child_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  parent_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('father', 'mother')),
  status TEXT NOT NULL CHECK (status IN ('confirmed', 'provisional', 'imported')),
  strength TEXT NOT NULL DEFAULT '' CHECK (strength IN ('', 'possible', 'probable', 'proven')),
  proposal_id INTEGER REFERENCES proposal(id), UNIQUE (child_id, role));
CREATE TABLE couple (
  id INTEGER PRIMARY KEY AUTOINCREMENT, a_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  b_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  date TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '', UNIQUE (a_id, b_id));

-- What the records say. People here are names on a page, not tree people. ---
CREATE TABLE document (
  id INTEGER PRIMARY KEY AUTOINCREMENT, sha256 TEXT NOT NULL UNIQUE, file TEXT NOT NULL, mime TEXT NOT NULL,
  title TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL CHECK (kind IN ('record', 'newspaper', 'clue')),
  ai_allowed INTEGER NOT NULL DEFAULT 1, mentions_living INTEGER NOT NULL DEFAULT 0,
  pages INTEGER NOT NULL DEFAULT 1, pages_read INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL CHECK (status IN ('new', 'read', 'failed', 'manual')),
  attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE reading (
  id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL REFERENCES document(id) ON DELETE CASCADE,
  page_from INTEGER NOT NULL DEFAULT 1, page_to INTEGER NOT NULL DEFAULT 1,
  reader TEXT NOT NULL, transcription TEXT NOT NULL DEFAULT '', record_type TEXT NOT NULL DEFAULT 'other',
  record_date TEXT NOT NULL DEFAULT '', record_place TEXT NOT NULL DEFAULT '',
  checked INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE record_person (
  id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  given TEXT NOT NULL DEFAULT '', surname TEXT NOT NULL DEFAULT '', sex TEXT NOT NULL DEFAULT '',
  age TEXT NOT NULL DEFAULT '', birth_date TEXT NOT NULL DEFAULT '', birth_place TEXT NOT NULL DEFAULT '',
  death_date TEXT NOT NULL DEFAULT '', death_place TEXT NOT NULL DEFAULT '', residence TEXT NOT NULL DEFAULT '',
  occupation TEXT NOT NULL DEFAULT '', quote TEXT NOT NULL DEFAULT '', flags TEXT NOT NULL DEFAULT '[]');
CREATE TABLE record_relation (
  id INTEGER PRIMARY KEY AUTOINCREMENT, reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  a_id INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN ('parent_of', 'spouse_of')),
  b_id INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  stated INTEGER NOT NULL DEFAULT 1, quote TEXT NOT NULL DEFAULT '', quote_ok INTEGER NOT NULL DEFAULT 0);

-- Research -------------------------------------------------------------------
CREATE TABLE comparison (
  reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  outcome TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', PRIMARY KEY (reading_id, person_id));
CREATE TABLE proposal (
  id INTEGER PRIMARY KEY AUTOINCREMENT, child_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  father_given TEXT NOT NULL DEFAULT '', father_surname TEXT NOT NULL DEFAULT '',
  mother_given TEXT NOT NULL DEFAULT '', mother_surname TEXT NOT NULL DEFAULT '',
  strength TEXT NOT NULL, argument TEXT NOT NULL DEFAULT '', conflicts TEXT NOT NULL DEFAULT '[]',
  placed INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied', 'withdrawn')),
  note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, decided_at TEXT);
CREATE TABLE evidence (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id INTEGER NOT NULL REFERENCES proposal(id) ON DELETE CASCADE,
  reading_id INTEGER NOT NULL REFERENCES reading(id) ON DELETE CASCADE,
  child_rp INTEGER NOT NULL REFERENCES record_person(id) ON DELETE CASCADE,
  father_rp INTEGER REFERENCES record_person(id) ON DELETE CASCADE,
  mother_rp INTEGER REFERENCES record_person(id) ON DELETE CASCADE,
  stated INTEGER NOT NULL, supports TEXT NOT NULL, against TEXT NOT NULL,
  verdict TEXT NOT NULL DEFAULT 'not asked', opinion TEXT NOT NULL DEFAULT '',
  UNIQUE (proposal_id, reading_id));
CREATE TABLE search (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  source TEXT NOT NULL, key TEXT NOT NULL, description TEXT NOT NULL, results INTEGER NOT NULL DEFAULT 0,
  searched_at TEXT NOT NULL, UNIQUE (person_id, source, key));
CREATE TABLE lead (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  search_id INTEGER REFERENCES search(id) ON DELETE SET NULL,
  source TEXT NOT NULL, external_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'fetched', 'open', 'dismissed', 'failed')),
  attempts INTEGER NOT NULL DEFAULT 0, UNIQUE (person_id, source, external_id));
CREATE TABLE request (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  source TEXT NOT NULL, title TEXT NOT NULL, why TEXT NOT NULL, terms TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'nothing')),
  created_at TEXT NOT NULL, closed_at TEXT, UNIQUE (person_id, source));
CREATE TABLE research (
  person_id INTEGER PRIMARY KEY REFERENCES person(id) ON DELETE CASCADE,
  state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', worked_at TEXT NOT NULL);
CREATE TABLE source_state (
  source TEXT PRIMARY KEY, next_at TEXT NOT NULL DEFAULT '', failures INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '', month TEXT NOT NULL DEFAULT '', calls INTEGER NOT NULL DEFAULT 0);
CREATE TABLE usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, endpoint TEXT NOT NULL, model TEXT NOT NULL,
  purpose TEXT NOT NULL, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cost REAL NOT NULL);

-- The research trail ---------------------------------------------------------
CREATE TABLE event (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL CHECK (actor IN ('agent', 'you', 'app')),
  kind TEXT NOT NULL, message TEXT NOT NULL, person_id INTEGER, source TEXT NOT NULL DEFAULT '',
  document_id INTEGER, proposal_id INTEGER, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE change (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  tbl TEXT NOT NULL, row_id INTEGER NOT NULL, before TEXT, after TEXT);

CREATE INDEX idx_fact_person ON fact(person_id);
CREATE INDEX idx_rp_reading ON record_person(reading_id);
CREATE INDEX idx_rr_reading ON record_relation(reading_id);
CREATE INDEX idx_event_person ON event(person_id);
CREATE INDEX idx_change_event ON change(event_id);
CREATE INDEX idx_proposal_child ON proposal(child_id);
"""

TRACKED = {"person", "person_name", "fact", "parent_link", "couple", "proposal", "evidence", "ruling", "appeal", "kin",
           "record_link", "deduction", "settled", "question", "refusal", "passed_over", "other_parent", "photo"}
# Ids that outlive any one database. Addresses use these, never row numbers.
PUBLIC_ID = {"person": "uid", "artifact": "asset_id", "tree": "uid", "request": "uid", "photo": "uid"}

UNDOABLE = {"approve", "deny", "edit", "conflict", "deduction", "answer", "question", "reopen", "later"}


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class UndoError(Exception):
    """The change cannot be undone, with a reason fit for the screen."""


class Change:
    """Writes made for one trail event. Tree rows are journalled so they can be undone."""

    def __init__(self, conn: sqlite3.Connection, event_id: int) -> None:
        self.conn = conn
        self.event_id = event_id

    def _row(self, table: str, row_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def _log(self, table: str, row_id: int, before: Any, after: Any) -> None:
        if before != after:
            done = "Added" if before is None else "Deleted" if after is None else "Changed"
            fields = [k for k in after if before[k] != after[k]] if before and after else []
            log.debug("%s %s %d%s", done, table, row_id, f": {', '.join(fields)}" if fields else "")
        if table in TRACKED and before != after:
            self.conn.execute(
                "INSERT INTO change (event_id, tbl, row_id, before, after) VALUES (?,?,?,?,?)",
                (self.event_id, table, row_id,
                 json.dumps(before) if before else None, json.dumps(after) if after else None),
            )

    def insert(self, table: str, **values: Any) -> int:
        row_id = insert(self.conn, table, **values)
        self._log(table, row_id, None, self._row(table, row_id))
        return row_id

    def update(self, table: str, row_id: int, **values: Any) -> None:
        before = self._row(table, row_id)
        if before is None:
            raise KeyError(f"{table} {row_id}")
        sets = ", ".join(f"{k} = ?" for k in values)
        self.conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row_id))
        self._log(table, row_id, before, self._row(table, row_id))

    def delete(self, table: str, row_id: int) -> None:
        before = self._row(table, row_id)
        if before:
            self.conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
            self._log(table, row_id, before, None)

    def delete_person(self, person_id: int) -> None:
        """Delete a person and everything hanging off them, journalling each row."""
        for table, where in (
            ("parent_link", "child_id = :p OR parent_id = :p"),
            ("other_parent", "child_id = :p OR parent_id = :p"),
            ("photo", "person_id = :p"),
            ("passed_over", "person_id = :p"),
            ("couple", "a_id = :p OR b_id = :p"),
            ("kin", "a_id = :p OR b_id = :p"),
            ("deduction", "a_id = :p OR b_id = :p"),
            ("record_link", "person_id = :p"),
            ("question", "person_id = :p"),
            ("refusal", "person_id = :p"),
            ("fact", "person_id = :p"),
            ("person_name", "person_id = :p"),
            ("proposal", "child_id = :p"),
        ):
            for row in self.conn.execute(
                f"SELECT id FROM {table} WHERE {where}", {"p": person_id}
            ).fetchall():
                if table == "proposal":
                    # Facts elsewhere may cite this proposal.
                    for t in ("fact", "parent_link", "other_parent"):
                        for ref in self.conn.execute(
                            f"SELECT id FROM {t} WHERE proposal_id = ?", (row["id"],)
                        ).fetchall():
                            self.update(t, ref["id"], proposal_id=None)
                    for t in ("appeal", "ruling", "evidence"):
                        for part in self.conn.execute(
                            f"SELECT id FROM {t} WHERE proposal_id = ?", (row["id"],)
                        ).fetchall():
                            self.delete(t, part["id"])
                self.delete(table, row["id"])
        self.delete("person", person_id)


def insert(conn: sqlite3.Connection, table: str, **values: Any) -> int:
    if table in PUBLIC_ID:
        values.setdefault(PUBLIC_ID[table], str(uuid4()))
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    cur = conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))
    return int(cur.lastrowid or 0)


class Database:
    """Opens one connection per thread; writes run in short immediate transactions."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.backup_dir = path.parent / "backups"
        self._local = threading.local()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._prepare()

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
            self._local.conn = conn
        return conn

    def _prepare(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"This database was written by a newer version (format {version}). "
                "Update the app instead of opening it with this one."
            )
        log.debug("Opened %s, format %d", self.path, version)
        if version == 0:
            self.conn.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version = 1; COMMIT;")
        elif version < SCHEMA_VERSION:
            self.backup(f"before-format-{SCHEMA_VERSION}")
        for number, upgrade in MIGRATIONS:
            if number > version:
                with self.tx() as conn:
                    upgrade(conn)
                    conn.execute(f"PRAGMA user_version = {number}")
                log.info("Brought the database to format %d", number)

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        began = time.monotonic()
        rows = self.conn.execute(sql, args).fetchall()
        self._slow(began, sql)
        return rows

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        began = time.monotonic()
        row = self.conn.execute(sql, args).fetchone()
        self._slow(began, sql)
        return row

    @staticmethod
    def _slow(began: float, what: str) -> None:
        if (took := time.monotonic() - began) >= SLOW:
            log.info("The database took %.1f s over: %s", took, what)

    def need(self, sql: str, *args: Any) -> sqlite3.Row:
        """The same for a row that must be there."""
        row = self.one(sql, *args)
        if row is None:
            raise LookupError(f"Nothing was found by: {sql}")
        return row

    def value(self, sql: str, *args: Any) -> Any:
        row = self.one(sql, *args)
        return row[0] if row else None

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        if conn.in_transaction:  # nested: join the outer transaction
            yield conn
            return
        began = time.monotonic()
        conn.execute("BEGIN IMMEDIATE")
        self._slow(began, "waiting for its turn to write")
        began = time.monotonic()
        try:
            yield conn
        except BaseException as exc:
            conn.execute("ROLLBACK")
            log.info("A change was taken back before it was saved (%s: %s)", type(exc).__name__, exc)
            raise
        conn.execute("COMMIT")
        self._slow(began, "one change")

    @contextmanager
    def change(self, actor: str, kind: str, message: str, **refs: Any) -> Iterator[Change]:
        """Record a trail event and run the writes that belong to it."""
        with self.tx() as conn:
            event_id = insert(conn, "event", at=now(), actor=actor, kind=kind, message=message, **refs)
            yield Change(conn, event_id)
            # The work may have put the message in other words, or taken the entry out again.
            said = conn.execute("SELECT kind, message FROM event WHERE id = ?", (event_id,)).fetchone()
        if said:
            log.log(logging.WARNING if said["kind"] == "error" else logging.INFO, "History, %s, %s: %s", actor,
                    said["kind"], said["message"])

    def log(self, actor: str, kind: str, message: str, **refs: Any) -> None:
        with self.change(actor, kind, message, **refs):
            pass

    def get(self, key: str, default: Any = None) -> Any:
        value = self.value("SELECT value FROM kv WHERE key = ?", key)
        return default if value is None else json.loads(value)

    def set(self, key: str, value: Any) -> None:
        with self.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, json.dumps(value)))
        log.debug("Noted %s", key)

    def undo(self, event_id: int) -> None:
        """Reverse one event's changes, refusing if anything later depends on them."""
        event = self.one("SELECT * FROM event WHERE id = ?", event_id)
        changes = self.all("SELECT * FROM change WHERE event_id = ? ORDER BY id DESC", event_id)
        if event is None or not changes:
            raise UndoError("There is nothing to undo here.")
        if event["kind"] not in UNDOABLE:
            raise UndoError("This kind of change cannot be undone.")
        if event["undone"]:
            raise UndoError("This was already undone.")
        blocked = UndoError("Something later was built on this change. Undo the later change first.")
        try:
            with self.change("you", "undo", f"Undid: {event['message']}", person_id=event["person_id"]) as c:
                touched: set[int] = set()
                for ch in changes:
                    row = json.loads(ch["after"] or ch["before"])
                    touched |= {row[k] for k in ("person_id", "child_id") if row.get(k)}
                    before = json.loads(ch["before"]) if ch["before"] else None
                    after = json.loads(ch["after"]) if ch["after"] else None
                    if c._row(ch["tbl"], ch["row_id"]) != after:
                        raise blocked
                    if before is None:
                        if ch["tbl"] == "person" and self._person_in_use(ch["row_id"]):
                            raise blocked
                        c.delete(ch["tbl"], ch["row_id"])
                    elif after is None:
                        c.insert(ch["tbl"], **before)
                    else:
                        c.update(ch["tbl"], ch["row_id"], **{k: v for k, v in before.items() if k != "id"})
                c.conn.execute("UPDATE event SET undone = 1 WHERE id = ?", (event_id,))
                for person_id in touched:
                    c.conn.execute("DELETE FROM comparison WHERE person_id = ?", (person_id,))
        except sqlite3.IntegrityError as exc:
            raise blocked from exc

    def _person_in_use(self, person_id: int) -> bool:
        return bool(self.value(
            "SELECT (SELECT count(*) FROM parent_link WHERE child_id = ?1 OR parent_id = ?1)"
            " + (SELECT count(*) FROM other_parent WHERE child_id = ?1 OR parent_id = ?1)"
            " + (SELECT count(*) FROM photo WHERE person_id = ?1)"
            " + (SELECT count(*) FROM fact WHERE person_id = ?1)"
            " + (SELECT count(*) FROM couple WHERE a_id = ?1 OR b_id = ?1)"
            " + (SELECT count(*) FROM kin WHERE a_id = ?1 OR b_id = ?1)"
            " + (SELECT count(*) FROM record_link WHERE person_id = ?1)"
            " + (SELECT count(*) FROM proposal WHERE child_id = ?1 AND status != 'withdrawn')", person_id))

    def backup(self, label: str = "", keep: int = 14) -> Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        target = self.backup_dir / f"genealogy-{stamp}{'-' + label if label else ''}.sqlite3"
        partial = target.with_suffix(".partial")
        dest = sqlite3.connect(partial)
        try:
            self.conn.backup(dest)
            dest.close()
            partial.rename(target)
        finally:  # a full disk must not leave half a backup behind
            dest.close()
            partial.unlink(missing_ok=True)
        routine = sorted(self.backup_dir.glob("genealogy-*-daily.sqlite3"))
        log.info("Backed up the database to %s, %.1f MB", target.name, target.stat().st_size / 1e6)
        for old in routine[:-keep]:
            old.unlink()
            log.debug("Deleted the old backup %s", old.name)
        return target
