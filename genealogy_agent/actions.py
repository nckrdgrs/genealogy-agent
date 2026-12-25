"""The live action log: what the agent is doing and every request it sends, as it happens."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .db import Database, insert, now

KEEP = 3000


class Action:
    """One line of the log. Work can set ``detail``, or call ``fail`` when it copes with a failure itself."""

    def __init__(self) -> None:
        self.detail = ""
        self.failed = False

    def fail(self, reason: object) -> None:
        self.failed, self.detail = True, str(reason)


class ActionLog:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._local = threading.local()
        with db.tx() as conn:
            conn.execute("UPDATE action SET status = 'failed', detail = 'Stopped when the app closed.', "
                         "finished_at = ? WHERE status = 'running'", (now(),))

    @contextmanager
    def run(self, phase: str, label: str, person_id: int | None = None) -> Iterator[Action]:
        """Log some work as running, then as success or failed. Work inside it is listed beneath it."""
        parent = getattr(self._local, "current", None)
        with self.db.tx() as conn:
            row = insert(conn, "action", parent_id=parent, phase=phase, label=label[:600], status="running",
                         person_id=person_id, started_at=now())
            conn.execute("DELETE FROM action WHERE id <= ?", (row - KEEP,))
        action = Action()
        self._local.current = row
        try:
            yield action
        except Exception as exc:
            action.fail(str(exc) or type(exc).__name__)
            raise
        finally:
            self._local.current = parent
            self._finish(row, action)

    def _finish(self, row: int, action: Action) -> None:
        try:
            with self.db.tx() as conn:
                conn.execute("UPDATE action SET status = ?, detail = ?, finished_at = ? WHERE id = ?",
                             ("failed" if action.failed else "success", action.detail[:600], now(), row))
        except sqlite3.Error:  # the log must never break the work it describes
            pass

    def recent(self, limit: int = 80) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.all(
            "SELECT a.*, trim(p.given || ' ' || p.surname) AS person FROM action a "
            "LEFT JOIN person p ON p.id = a.person_id ORDER BY a.id DESC LIMIT ?", limit)]
