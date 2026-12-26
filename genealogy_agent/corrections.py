"""What your corrections teach the reader: letters it confuses and fields it often gets wrong.

Only single letters and the names of fields are kept, never a name or a date, and nothing at all from records that
mention someone who may be living.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from .db import Database, now
from .names import fold
from .reading import Reading

FIELDS = {"given": "first name", "surname": "surname", "age": "age", "birth_date": "birth date",
          "death_date": "death date", "birth_place": "birthplace", "residence": "residence"}
TWICE = 2  # a slip seen once may be chance
MOST = 6


def letters(was: str, now: str) -> list[tuple[str, str]]:
    """The letters read for others, when the word was otherwise read right. Two at most, so no name can be told."""
    a, b = fold(was), fold(now)
    if not a or not b or SequenceMatcher(None, a, b).ratio() < 0.6:
        return []
    return [(a[i:j], b[k:m]) for op, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
            if op == "replace" and j - i <= 2 and m - k <= 2 and " " not in a[i:j] + b[k:m]]


def note(conn: sqlite3.Connection, reading_id: int, new: Reading) -> None:
    """Compare a correction with what the reader had. Call this before the correction is saved."""
    old = conn.execute("SELECT r.record_type, r.reader, r.checked, a.mentions_living, a.mime FROM reading r JOIN "
                       "artifact a ON a.id = r.artifact_id WHERE r.id = ?", (reading_id,)).fetchone()
    # Only the first correction is of the reader's own work.
    if old is None or old["checked"] or old["mentions_living"] or old["reader"] == "you" or old["mime"] == "text/plain":
        return
    before = {str(r["id"]): r for r in conn.execute("SELECT * FROM record_person WHERE reading_id = ?", (reading_id,))}
    for p in new.people:
        was = before.get(p.was)
        if was is None:
            continue
        for field in FIELDS:
            if fold(was[field]) != fold(now_ := getattr(p, field)):
                conn.execute("INSERT INTO correction (at, record_type, field, letters) VALUES (?,?,?,?)",
                             (now(), new.record_type, field, json.dumps(letters(was[field], now_))))


def lessons(db: Database, record_type: str) -> str:
    """What to tell the reader before a record of this kind, or an empty string."""
    rows = db.all("SELECT * FROM correction ORDER BY id DESC LIMIT 500")
    confused: Counter[tuple[str, str]] = Counter()
    for r in rows:
        if not r["field"].endswith("place"):
            confused.update((x[0], x[1]) for x in json.loads(r["letters"]))
    lines = [f"- “{b}” was read as “{a}”" for (a, b), n in confused.most_common(MOST) if n >= TWICE]
    wrong = Counter(r["field"] for r in rows if record_type and r["record_type"] == record_type)
    lines += [f"- the {FIELDS[field]} in {record_type} records" for field, n in wrong.most_common(3) if n > TWICE]
    if not lines:
        return ""
    return ("\n\nA person who checked your earlier work found these slips. Look twice at such places, but copy only "
            "what the page shows:\n" + "\n".join(lines))


def count(db: Database) -> dict[str, Any]:
    """For the Results page: how many corrections, and what was told to the reader."""
    return {"corrections": db.value("SELECT count(*) FROM correction"), "lessons": [
        x[2:] for x in lessons(db, "").splitlines() if x.startswith("- ")]}
