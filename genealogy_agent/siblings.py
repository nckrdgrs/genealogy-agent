"""Brothers and sisters, whose records often name the parents when the person's own do not."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from . import stated
from .dates import years
from .db import Database
from .matching import birth_years
from .names import fold, full, same_name
from .reading import on_page
from .tree import LIVING_SPAN, Known, known, maybe_living, off_limits


@dataclass
class Sibling:
    key: str  # stays the same however often the record is read
    known: Known
    living: bool  # may be living, so kept from hosted models
    off_limits: bool  # may be living and not cleared by the user, so never searched for
    because: str  # why they are thought to be a sibling


def find(db: Database, person: Known) -> list[Sibling]:
    """Siblings already in the tree, then those a record lists beside this person under the same parent."""
    if "no brothers or sisters" in person.stated:
        return []
    found: list[Sibling] = []
    for r in db.all("SELECT o.child_id, min(l.parent_id) AS parent_id FROM parent_link l "
                    "JOIN parent_link o ON o.parent_id = l.parent_id AND o.child_id != l.child_id "
                    "WHERE l.child_id = ? AND l.status != 'provisional' AND o.status != 'provisional' "
                    "GROUP BY o.child_id ORDER BY o.child_id", person.id):
        parent = db.need("SELECT given, surname FROM person WHERE id = ?", r["parent_id"])
        found.append(Sibling(f"p{r['child_id']}", known(db, r["child_id"]), maybe_living(db, r["child_id"]),
                             off_limits(db, r["child_id"]),
                             f"The tree has both as children of {full(parent['given'], parent['surname'])}."))
    for r in db.all("SELECT DISTINCT CASE a_id WHEN ?1 THEN b_id ELSE a_id END AS other FROM kin "
                    "WHERE type = 'sibling_of' AND (a_id = ?1 OR b_id = ?1) ORDER BY other", person.id):
        if all(s.key != f"p{r['other']}" for s in found):
            found.append(Sibling(f"p{r['other']}", known(db, r["other"]), maybe_living(db, r["other"]),
                                 off_limits(db, r["other"]), "You recorded them as brother or sister."))
    if stated.COMPLETE["siblings"] in person.stated:
        return found  # anyone else a record lists is not one
    for r in db.all(
        "SELECT DISTINCT rp.*, r.record_date, r.record_place, a.title FROM evidence e "
        "JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved') "
        "JOIN reading r ON r.id = e.reading_id JOIN artifact a ON a.id = r.artifact_id AND a.kind != 'clue' "
        "JOIN record_relation me ON me.reading_id = r.id AND me.type = 'parent_of' AND me.b_id = e.child_rp "
        "AND me.quote_ok = 1 AND me.a_id IN (e.father_rp, e.mother_rp) "
        "JOIN record_relation other ON other.reading_id = r.id AND other.type = 'parent_of' AND other.a_id = me.a_id "
        "AND other.b_id != e.child_rp AND other.quote_ok = 1 JOIN record_person rp ON rp.id = other.b_id "
        "WHERE p.child_id = ? AND e.sibling = '' ORDER BY rp.id", person.id
    ):
        name = (r["given"], r["surname"] or person.surname)
        if not all(name) or same_name(name, (person.given, person.surname)):
            continue
        low, high, exact = birth_years(r, r["record_date"])
        if any(same_name(name, (s.known.given, s.known.surname)) for s in found):
            continue
        died = years(on_page(r, "death_date"))
        places = list(dict.fromkeys(x for x in (r["birth_place"], r["residence"], r["record_place"]) if x))
        living = died == (None, None) and (high is None or high > datetime.now(UTC).year - LIVING_SPAN)
        found.append(Sibling(f"{fold(full(*name))}|{high or ''}",
                             Known(person.id, *name, r["sex"], [name], (low, high), exact and low == high, died, places,
                                   birth_guess=high),
                             living, living, f"{r['title']} lists both as children of the same parent."))
    return found


def outline(found: list[Sibling]) -> str:
    """Everything a comparison depends on, so a change in any of it is noticed."""
    return json.dumps([[s.key, s.known.name, s.known.birth, s.known.death, s.known.places, s.known.spouses]
                       for s in found])


__all__ = ["Sibling", "find", "outline"]
