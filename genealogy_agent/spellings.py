"""Spellings of a surname that good records of the family really used, so that they are searched for as well."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from .db import Database
from .names import fold, same_surname
from .tree import Known

MOST = 2


def learned(db: Database, person: Known) -> list[Known]:
    """The person under each spelling found on a record in a claim that is at least probable, most frequent first.

    The records may be about the person, a parent or a child, because clerks spelled a family's name the same way.
    """
    family = [person.id, *(r[0] for r in db.all(
        "SELECT parent_id FROM parent_link WHERE child_id = ?1 UNION SELECT child_id FROM parent_link "
        "WHERE parent_id = ?1", person.id))]
    marks = ",".join("?" * len(family))
    found: Counter[str] = Counter()
    for r in db.all(
        "SELECT rp.surname FROM proposal p JOIN evidence e ON e.proposal_id = p.id "
        "JOIN record_person rp ON rp.id IN (e.child_rp, e.father_rp, e.mother_rp) "
        f"WHERE p.child_id IN ({marks}) AND p.status IN ('pending', 'approved') "
        "AND p.strength IN ('probable', 'proven') AND rp.surname != '' ORDER BY e.id", *family):
        found[r["surname"].strip()] += 1
    for r in db.all("SELECT surname FROM person_name WHERE person_id = ? AND surname != ''", person.id):
        found[r["surname"].strip()] += 1
    used = [person.surname, *person.married]
    result: dict[str, Known] = {}
    for surname, _ in found.most_common():
        # Only another way to write a name already searched for, never another name.
        if fold(surname) not in {fold(x) for x in used} and any(same_surname(surname, x) for x in used if x):
            result.setdefault(fold(surname), replace(
                person, surname=surname, names=[(person.given, surname), *person.names], married=[], hints=[]))
    return list(result.values())[:MOST]
