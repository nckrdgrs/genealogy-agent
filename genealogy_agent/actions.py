"""The live action log: what the agent is doing and every request it sends, as it happens."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .db import Database, insert, now

log = logging.getLogger(__name__)

KEEP = 10000
EXCHANGES = 1000  # how many requests to models are kept word for word, because each can fill many pages
LONGEST = 200_000  # characters kept of one prompt or answer


class Action:
    """One line of the log. Work can set ``detail``, or call ``fail`` when it copes with a failure itself."""

    def __init__(self, row: int = 0) -> None:
        self.id = row
        self.detail = ""
        self.failed = False

    def fail(self, reason: object) -> None:
        self.failed, self.detail = True, str(reason)


class ActionLog:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._local = threading.local()
        with db.tx() as conn:
            cut = conn.execute("UPDATE action SET status = 'failed', detail = 'Stopped when the app closed.', "
                               "finished_at = ? WHERE status = 'running'", (now(),)).rowcount
        if cut:
            log.warning("%d jobs were cut short when the app last closed", cut)

    @contextmanager
    def run(self, phase: str, label: str, person_id: int | None = None,
            artifact_id: int | None = None) -> Iterator[Action]:
        """Log some work as running, then as success or failed. Work inside it is listed beneath it."""
        parent, about = getattr(self._local, "current", None), self.about()
        with self.db.tx() as conn:
            row = insert(conn, "action", parent_id=parent, phase=phase, label=label[:600], status="running",
                         person_id=person_id, started_at=now())
            conn.execute("DELETE FROM action WHERE id <= ?", (row - KEEP,))
        action, began = Action(row), time.monotonic()
        log.debug("Began %s: %s", phase, label)
        self._local.current = row
        self._local.about = person_id or about[0], artifact_id or about[1]
        try:
            yield action
        except Exception as exc:
            action.fail(str(exc) or type(exc).__name__)
            raise
        finally:
            self._local.current, self._local.about = parent, about
            self._finish(row, action)
            log.log(logging.WARNING if action.failed else logging.INFO, "%s %s: %s, in %.1f s%s",
                    "Failed" if action.failed else "Finished", phase, label, time.monotonic() - began,
                    f". {action.detail}" if action.detail else "")

    def about(self) -> tuple[int | None, int | None]:
        """The person and the artifact that the work under way in this thread is about."""
        return getattr(self._local, "about", (None, None))

    def sent(self, action: Action, purpose: str, model: str, system: str, prompt: str, images: int) -> None:
        """Keep what a request sends to a model, before it is sent, so a running one can be read too."""
        with self.db.tx() as conn:
            conn.execute("INSERT INTO exchange (action_id, artifact_id, purpose, model, system, prompt, images) "
                         "VALUES (?,?,?,?,?,?,?)", (action.id, self.about()[1], purpose, model, system[:LONGEST],
                                                    prompt[:LONGEST], images))
            conn.execute("DELETE FROM exchange WHERE action_id <= (SELECT action_id FROM exchange "
                         "ORDER BY action_id DESC LIMIT 1 OFFSET ?)", (EXCHANGES,))

    def answered(self, action: Action, reply: str, tokens_in: int, tokens_out: int) -> None:
        with self.db.tx() as conn:
            conn.execute("UPDATE exchange SET reply = ?, tokens_in = ?, tokens_out = ? WHERE action_id = ?",
                         (reply[:LONGEST], tokens_in, tokens_out, action.id))

    def exchange(self, action_id: int) -> dict[str, Any] | None:
        """What one request sent to a model and what came back, word for word."""
        found = self.db.one("SELECT * FROM exchange WHERE action_id = ?", action_id)
        return dict(found) if found else None

    def forget(self, artifact_id: int) -> None:
        """Drop what was said about a deleted artifact, in requests about it or about anyone it is tied to."""
        with self.db.tx() as conn:
            conn.execute("DELETE FROM exchange WHERE artifact_id = ? OR action_id IN (SELECT r.id FROM action r "
                         "JOIN action s ON s.id = r.parent_id WHERE s.person_id IS NOT NULL AND (s.person_id IN "
                         "(SELECT person_id FROM artifact_person WHERE artifact_id = ?) OR s.person_id IN "
                         "(SELECT c.person_id FROM comparison c JOIN reading d ON d.id = c.reading_id "
                         "WHERE d.artifact_id = ?)))", (artifact_id,) * 3)

    def _finish(self, row: int, action: Action) -> None:
        try:
            with self.db.tx() as conn:
                conn.execute("UPDATE action SET status = ?, detail = ?, finished_at = ? WHERE id = ?",
                             ("failed" if action.failed else "success", action.detail[:600], now(), row))
        except sqlite3.Error as exc:  # the log must never break the work it describes
            log.warning("The end of a job could not be saved: %s", exc)

    def page(self, *, status: str = "", phase: str = "", person_id: int = 0, text: str = "", before: int = 0,
             limit: int = 60) -> dict[str, Any]:
        """Steps, newest first, each with the requests it sent.

        A step matches some words if one of its requests does, and counts as failed or running if one of them is.
        ``counts`` covers every kept step that matches the rest of what was asked.
        """
        # A request sent outside any step, such as a connection test, is a step of its own.
        own = "(a.parent_id IS NULL OR a.parent_id NOT IN (SELECT id FROM action))"
        where = [own]
        args: list[Any] = []
        if phase:
            where.append("a.phase = ?")
            args.append(phase)
        if person_id:
            where.append("a.person_id = ?")
            args.append(person_id)
        if words := text.strip():
            like = "%" + words.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
            match = r"(label LIKE ? ESCAPE '\' OR detail LIKE ? ESCAPE '\')"
            where.append(f"a.id IN (SELECT id FROM action WHERE {match} UNION "
                         f"SELECT parent_id FROM action WHERE parent_id NOT NULL AND {match})")
            args += [like] * 4
        having = {"success": "a.status = 'success'"} | {
            x: f"a.id IN (SELECT coalesce(parent_id, id) FROM action WHERE status = '{x}' UNION "
               f"SELECT id FROM action WHERE status = '{x}')" for x in ("running", "failed")}
        base = " AND ".join(where)
        counts = {s: self.db.value(f"SELECT count(*) FROM action a WHERE {base} AND {test}", *args)
                  for s, test in having.items()}
        counts["all"] = self.db.value(f"SELECT count(*) FROM action a WHERE {base}", *args)
        if status:
            where.append(having[status])
        if before:
            where.append("a.id < ?")
            args.append(before)
        rows = [dict(r) for r in self.db.all(
            "SELECT a.*, trim(p.given || ' ' || p.surname) AS person FROM action a "
            f"LEFT JOIN person p ON p.id = a.person_id WHERE {' AND '.join(where)} ORDER BY a.id DESC LIMIT ?",
            *args, limit + 1)]
        steps = rows[:limit]
        beneath: dict[int, list[dict[str, Any]]] = {x["id"]: [] for x in steps}
        marks = ",".join("?" for _ in beneath)
        for r in self.db.all(
                "SELECT a.*, x.purpose, x.model, x.images, x.tokens_in, x.tokens_out FROM action a "
                f"LEFT JOIN exchange x ON x.action_id = a.id WHERE a.parent_id IN ({marks}) ORDER BY a.id", *beneath):
            beneath[r["parent_id"]].append(dict(r))
        return {"steps": [{**x, "requests": beneath[x["id"]]} for x in steps], "more": len(rows) > limit,
                "counts": counts}

    def choices(self) -> dict[str, Any]:
        """The kinds of step and the people the kept log mentions."""
        return {"phases": [r["phase"] for r in self.db.all("SELECT DISTINCT phase FROM action ORDER BY phase")],
                "people": [{"personId": r["uid"], "name": r["name"]} for r in self.db.all(
                    "SELECT p.uid, trim(p.given || ' ' || p.surname) AS name FROM person p WHERE p.id IN "
                    "(SELECT person_id FROM action) ORDER BY p.surname, p.given")]}

    def recent(self, limit: int = 80) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.all(
            "SELECT a.*, trim(p.given || ' ' || p.surname) AS person FROM action a "
            "LEFT JOIN person p ON p.id = a.person_id ORDER BY a.id DESC LIMIT ?", limit)]
