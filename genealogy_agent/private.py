"""Noticing that a record you add names someone in the tree who may be living, before any model reads it."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

from .artifacts import Library
from .db import Change, Database
from .names import full, words
from .tree import maybe_living

log = logging.getLogger(__name__)

PAGES = 60  # of the text inside a PDF that are looked at
NEAR = 3  # words between a first name and a surname that belong together


def named(db: Database, text: str) -> str:
    """The first person in the tree who may be living and is named in some text, or nothing."""
    said = words(re.sub(r"[_\W]+", " ", text))
    places: dict[str, list[int]] = {}
    for n, word in enumerate(said):
        places.setdefault(word, []).append(n)
    for r in db.all("SELECT p.id, p.given, p.surname FROM person p WHERE p.living != 'no' UNION "
                    "SELECT p.id, n.given, n.surname FROM person_name n JOIN person p ON p.id = n.person_id "
                    "WHERE p.living != 'no'"):
        given, surname = words(r["given"])[:1], words(r["surname"])
        if not given or not surname or len(given[0]) < 2:
            continue
        if any(abs(a - b) <= NEAR for a in places.get(given[0], ()) for b in places.get(surname[-1], ())) and (
                maybe_living(db, r["id"])):
            return full(r["given"], r["surname"])
    return ""


def guard(db: Database, library: Library, c: Change, artifact_id: int, more: Iterable[str] = ()) -> str:
    """Keep a record from hosted models if its title, its file name or its own text names such a person.

    ``more`` is text known to say what the record shows, as where a library gives the words of a scan.
    """
    doc: Any = c.conn.execute("SELECT * FROM artifact WHERE id = ?", (artifact_id,)).fetchone()
    if doc["mentions_living"]:
        return ""
    parts = [doc["title"], doc["original_name"], *more]
    if doc["mime"] == "text/plain":
        parts.append((library.folder / doc["file"]).read_text("utf-8", "replace"))
    else:
        parts += library.page_texts(doc)[:PAGES]
    who = named(db, "\n".join(parts))
    if who:
        log.info("%s may be about someone living, so it is kept from hosted models", doc["title"])
        c.conn.execute("UPDATE artifact SET mentions_living = 1 WHERE id = ?", (artifact_id,))
        c.conn.execute("UPDATE event SET message = message || ? WHERE id = ?",
                       (f". It names {who}, who may be living, so it is kept from hosted models", c.event_id))
    return who
