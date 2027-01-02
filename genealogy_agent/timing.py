"""When details were true: putting dates to facts that older versions took from records without one."""

from __future__ import annotations

import logging
from typing import Any

from .db import Database
from .names import fold
from .proposals import as_fact

log = logging.getLogger(__name__)

DONE = "facts_dated"  # set once this has run, so that undoing it is final


def date_old_facts(db: Database) -> int:
    """Date the facts that came from a record, once. What the user typed in is left alone. Returns how many."""
    if db.get(DONE):
        return 0
    found = []
    for f in db.all("SELECT * FROM fact WHERE date = '' AND record_person_id IS NOT NULL ORDER BY id"):
        for d in db.all("SELECT d.*, r.record_date, r.record_type FROM record_detail d JOIN reading r "
                        "ON r.id = d.reading_id WHERE d.record_person_id = ? AND d.type = ? AND d.quote_ok = 1 "
                        "ORDER BY d.id", f["record_person_id"], f["type"]):
            new = as_fact(d, d["record_date"], d["record_type"]) if _same(f, d) else None
            if new and new[1]:
                found.append((f["id"], new))
                break
    if found:
        n = len(found)
        with db.change("app", "edit", f"Dated {n} fact{'' if n == 1 else 's'} by the record{'' if n == 1 else 's'} "
                                      f"{'it' if n == 1 else 'they'} came from") as c:
            for fact_id, (_, date, _, value) in found:
                c.update("fact", fact_id, date=date, value=value)
        log.info("Dated %d facts by the records they came from", n)
    db.set(DONE, True)
    return len(found)


def _same(f: Any, d: Any) -> bool:
    """Whether a fact is what an older version made of a detail. The user may have changed it since."""
    told = {fold(d["value"]), fold(f"{d['label']}: yes")}
    return not d["date"] and fold(f["place"]) == fold(d["place"]) and fold(f["value"]) in told
