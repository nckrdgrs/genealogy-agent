"""A family report to read, print or share: everyone in a line, generation by generation, with numbered sources."""

from __future__ import annotations

from typing import Any

from . import families, photos, stated, tree
from .db import Database
from .names import full

ORDER = {"birth": 0, "baptism": 1, "death": 8, "burial": 9, "probate": 10}
MOST = 12  # generations


class _Sources:
    """Each source once, numbered in the order it is first used."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.numbers: dict[tuple[str, Any], int] = {}
        self.listed: list[dict[str, Any]] = []

    def number(self, title: str, artifact_id: int | None = None) -> int | None:
        if not artifact_id and title in ("", "Entered by you"):
            return None
        key = ("record", artifact_id) if artifact_id else ("text", title)
        if key not in self.numbers:
            a = self.db.one("SELECT title, source, url FROM artifact WHERE id = ?", artifact_id)
            self.numbers[key] = len(self.listed) + 1
            self.listed.append({"number": len(self.listed) + 1, "title": a["title"] if a else title,
                                "from": a["source"] if a else "", "url": a["url"] if a else ""})
        return self.numbers[key]


def ancestors(db: Database, root: int, generations: int) -> list[list[tuple[int, int]]]:
    """Each generation as numbers and people. A father has twice his child's number, and a mother one more."""
    rows: list[list[tuple[int, int]]] = []
    current = [(1, root)]
    while current and len(rows) <= generations:
        rows.append(current)
        current = [(2 * n + (role == "mother"), link["parent_id"]) for n, person in current
                   for role, link in sorted(tree.parents(db, person).items()) if link["status"] != "provisional"]
    return rows


def build(db: Database, root: int, *, generations: int = 5, living: bool = False) -> dict[str, Any]:
    """The report on someone and their ancestors. Suggestions are left out, and the living named only if asked."""
    sources, pictures = _Sources(db), photos.portraits(db)
    seen: dict[int, int] = {}
    rows: list[list[dict[str, Any]]] = []
    for row in ancestors(db, root, min(generations, MOST)):
        rows.append([])
        for number, person in row:
            if person in seen:  # cousins who married share ancestors
                rows[-1].append({"number": number, "name": _name(db, person, living), "same_as": seen[person]})
                continue
            seen[person] = number
            rows[-1].append(_person(db, sources, person, number, living, pictures))
    return {"name": _name(db, root, living), "generations": rows, "sources": sources.listed}


def _hidden(db: Database, person: int, living: bool) -> bool:
    return not living and tree.maybe_living(db, person)


def _name(db: Database, person: int, living: bool) -> str:
    p = db.need("SELECT given, surname FROM person WHERE id = ?", person)
    return "Living" if _hidden(db, person, living) else full(p["given"], p["surname"]) or "No name"


def _person(db: Database, sources: _Sources, person: int, number: int, living: bool,
            pictures: dict[int, str]) -> dict[str, Any]:
    if _hidden(db, person, living):
        return {"number": number, "name": "Living", "hidden": True}
    p = db.need("SELECT * FROM person WHERE id = ?", person)
    facts = [f for f in db.all(
        "SELECT f.*, r.artifact_id FROM fact f LEFT JOIN record_person rp ON rp.id = f.record_person_id LEFT JOIN "
        "reading r ON r.id = rp.reading_id WHERE f.person_id = ? AND f.set_aside = 0 AND f.status != 'provisional' "
        "ORDER BY f.id", person)]
    shown = [{"type": f["type"], "date": f["date"], "place": f["place"], "value": f["value"], "note": f["note"],
              "year": tree.years(f["date"])[0], "stated": stated.spoken(f["type"]) if f["type"] in stated.KINDS else "",
              "source": sources.number(f["source"], f["artifact_id"])} for f in facts]
    shown.sort(key=lambda f: (ORDER.get(f["type"], 5) if f["type"] in ORDER or not f["year"] else 5,
                              f["year"] or 9999))
    couples = db.all("SELECT *, CASE WHEN a_id = ?1 THEN b_id ELSE a_id END AS other FROM couple WHERE a_id = ?1 OR "
                     "b_id = ?1 ORDER BY id", person)
    children = db.all("SELECT child_id FROM parent_link WHERE parent_id = ? AND status != 'provisional' ORDER BY id",
                      person)
    links = tree.parents(db, person)
    return {
        "number": number, "name": full(p["given"], p["surname"]) or "No name", "sex": p["sex"],
        "photo": pictures.get(person, ""), "facts": shown, "notes": p["notes"],
        "names": [full(n["given"], n["surname"]) for n in db.all(
            "SELECT * FROM person_name WHERE person_id = ? ORDER BY id", person)],
        "marriages": [{"name": _name(db, k["other"], living),
                       **({x: "" for x in ("date", "place", "note")} | {"source": None}
                          if _hidden(db, k["other"], living) else
                          {"date": k["date"], "place": k["place"], "note": k["note"],
                           "source": sources.number(k["source"])})} for k in couples],
        "children": [_name(db, r["child_id"], living) for r in children],
        "parents": [{"word": families.word(k["kind"], k["role"]), "name": _name(db, k["parent_id"], living),
                     "strength": k["strength"]} for k in (*links.values(), *families.others(db, person))
                    if k["status"] != "provisional"]}
