"""What came of running the scripts of pages in the browser container, and trying failed pages again."""

from __future__ import annotations

from typing import Any

from .db import Database, now

OUTCOMES = ("helped", "lacking", "stopped", "down")
SITES = 20  # shown at most
_COUNTS = "count(*) - sum(outcome = 'down') AS pages, " + ", ".join(
    f"sum(outcome = '{x}') AS {x}" for x in OUTCOMES)


def note(db: Database, host: str, outcome: str) -> None:
    """Count one page. Only its site is kept, because an address may hold a name."""
    with db.tx() as conn:
        conn.execute("INSERT INTO script_run (at, host, outcome) VALUES (?,?,?)", (now(), host, outcome))


def waiting(db: Database) -> int:
    """Pages of web searches that did not name the person, and whose scripts were not run."""
    return db.value("SELECT count(*) FROM lead WHERE status = 'failed' AND unrun = 1")


def summary(db: Database) -> dict[str, Any]:
    """What came of it so far. ``pages`` leaves out those the container failed on, which say nothing of the page."""
    [total] = db.all(f"SELECT {_COUNTS}, min(at) AS since FROM script_run")
    sites = db.all(f"SELECT host, {_COUNTS} FROM script_run GROUP BY host ORDER BY pages DESC, host LIMIT ?", SITES)
    return {**{k: total[k] or 0 for k in ("pages", *OUTCOMES)}, "since": total["since"] or "", "waiting": waiting(db),
            "sites": [dict(r) for r in sites]}


def retry(db: Database) -> int:
    """Have the agent open those pages again, in their turn."""
    found = waiting(db)
    if found:
        with db.change("you", "source", f"Asked the agent to open {found} web page{'' if found == 1 else 's'} again, "
                                        "with their scripts run") as c:
            c.conn.execute("UPDATE lead SET status = 'new', attempts = 0, unrun = 0 "
                           "WHERE status = 'failed' AND unrun = 1")
    return found
