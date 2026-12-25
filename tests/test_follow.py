"""Following the evidence: what the judge says is missing becomes the next lead."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


from genealogy_agent.db import SCHEMA, Database, now
from genealogy_agent.migrations import MIGRATIONS

def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    MIGRATIONS[0][1](old)
    old.execute("PRAGMA user_version = 2")
    old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (1, '', 'you', 'edit', 'Deleted Thomas')")
    ruling = {"id": 4, "proposal_id": 3, "docket": "d", "verdict": "justified", "justification": "j",
              "deductive": "[]", "inductive": "[]", "missing": "", "judge": "m", "created_at": ""}
    old.execute("INSERT INTO change (event_id, tbl, row_id, before) VALUES (1, 'ruling', 4, ?)", (json.dumps(ruling),))
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', ?)", (now(),))
    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (3, 1, 'possible', '')")
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    db.undo(1)
    assert db.one("SELECT * FROM ruling")["leads"] == "[]"
