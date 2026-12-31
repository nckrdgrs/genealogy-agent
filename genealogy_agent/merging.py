"""Making one person of two entries that turn out to be the same, and finding entries that may be.

Nothing either entry says is lost. Facts that disagree are both kept, and so become a conflict for the user to settle.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import stated
from .dates import years
from .db import Change, Database, now
from .names import fold, full, same_name
from .proposals import DecisionError
from .relatives import SYMMETRIC
from .tree import is_ancestor, known, parents

# What the app keeps on each person for its own use. It follows the person who stays, and is left there by an undo.
FOLLOWS = ("search", "lead", "request", "artifact_link")
YEARS_APART = 3  # that two births may differ for a pair to be offered
ROUGHLY = 13  # the same for the first year of a date, which for "about 1870" comes some years before it


def _name(p: Any) -> str:
    return full(p["given"], p["surname"]) or "No name"


def problem(db: Database, keep: int, drop: int) -> str:
    """Why two entries cannot be one person as things stand, or empty."""
    if keep == drop:
        return "Choose someone else."
    a, b = (db.need("SELECT * FROM person WHERE id = ?", x) for x in (keep, drop))
    if a["sex"] and b["sex"] and a["sex"] != b["sex"]:
        return "One is marked as male and the other as female. Correct that first."
    if "provisional" in (a["status"], b["status"]):
        return "One of them is only suggested. Approve or reject that first."
    if is_ancestor(db, keep, drop) or is_ancestor(db, drop, keep):
        return "One is an ancestor of the other in the tree."
    if db.one("SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", keep, drop):
        return "They are married to each other in the tree."
    if db.one("SELECT 1 FROM parent_link x JOIN parent_link y ON y.child_id = x.child_id WHERE x.parent_id = ? AND "
              "y.parent_id = ?", keep, drop):
        return "They are both parents of the same child."
    ours, theirs = parents(db, keep), parents(db, drop)
    for role in ("father", "mother"):
        x, y = ours.get(role), theirs.get(role)
        if any(k and k["status"] == "provisional" for k in (x, y)):
            return f"The agent suggests a {role} for one of them. Approve or reject that first."
        if x and y and x["parent_id"] != y["parent_id"]:
            names = [_name(db.need("SELECT * FROM person WHERE id = ?", k["parent_id"])) for k in (x, y)]
            return (f"They have a different {role} in the tree: {names[0]} and {names[1]}. If those two are the same "
                    f"person, merge them first. Otherwise remove the {role} who is wrong.")
    return ""


def merge(db: Database, c: Change, keep: int, drop: int) -> None:
    """Move all that is known of one person to another, and take the emptied entry away."""
    if why := problem(db, keep, drop):
        raise DecisionError(why)
    a, b = (db.need("SELECT * FROM person WHERE id = ?", x) for x in (keep, drop))
    _person(db, c, a, b)
    _facts(db, c, keep, drop)
    _family(db, c, keep, drop)
    for table, others in (("record_link", ()), ("question", ("kind",)), ("refusal", ("kind", "record_person_id")),
                          ("passed_over", ("name",))):
        for r in db.all(f"SELECT * FROM {table} WHERE person_id = ?", drop):
            same = " AND ".join(f"{k} = ?" for k in others)
            if others and db.one(f"SELECT 1 FROM {table} WHERE person_id = ? AND {same}", keep,
                                 *(r[k] for k in others)):
                c.delete(table, r["id"])
            else:
                c.update(table, r["id"], person_id=keep)
    portrait = db.one("SELECT 1 FROM photo WHERE person_id = ? AND portrait = 1", keep)
    for r in db.all("SELECT * FROM photo WHERE person_id = ?", drop):
        c.update("photo", r["id"], person_id=keep, **({"portrait": 0} if portrait else {}))
    for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status IN ('approved', 'denied')", drop):
        c.update("proposal", p["id"], child_id=keep)
    for table in FOLLOWS:
        c.conn.execute(f"UPDATE OR IGNORE {table} SET person_id = ? WHERE person_id = ?", (keep, drop))
    c.conn.execute("UPDATE tree SET root_id = ? WHERE root_id = ?", (keep, drop))
    c.delete_person(drop)  # with what is left: claims still open, which the agent makes again from the records


def _person(db: Database, c: Change, a: Any, b: Any) -> None:
    new = {k: b[k] for k in ("given", "surname", "sex") if not a[k] and b[k]}
    if a["living"] == "unknown" and b["living"] != "unknown":
        new["living"] = b["living"]
    if b["research_living"] and not a["research_living"]:
        new["research_living"] = 1
    if b["notes"].strip() and b["notes"].strip() not in a["notes"]:
        new["notes"] = "\n\n".join(x for x in (a["notes"].strip(), b["notes"].strip()) if x)
    if new:
        c.update("person", a["id"], **new)
    ours = db.all("SELECT * FROM person_name WHERE person_id = ?", a["id"])
    had = {(fold(a["given"] or b["given"]), fold(a["surname"] or b["surname"])),
           *((fold(n["given"]), fold(n["surname"])) for n in ours)}
    if (fold(b["given"]), fold(b["surname"])) not in had and (b["given"] or b["surname"]):
        had.add((fold(b["given"]), fold(b["surname"])))
        c.insert("person_name", person_id=a["id"], given=b["given"] or a["given"],
                 surname=b["surname"] or a["surname"], kind="other")
    for n in db.all("SELECT * FROM person_name WHERE person_id = ?", b["id"]):
        if (fold(n["given"]), fold(n["surname"])) in had:
            c.delete("person_name", n["id"])
        else:
            c.update("person_name", n["id"], person_id=a["id"])


def _facts(db: Database, c: Change, keep: int, drop: int) -> None:
    def said(f: Any) -> tuple[Any, ...]:
        return f["type"], f["set_aside"], *(fold(f[k]) for k in ("date", "place", "value", "note"))

    ours = db.all("SELECT * FROM fact WHERE person_id = ?", keep)
    topics = {stated.TOPIC[f["type"]].id for f in ours if f["type"] in stated.KINDS and not f["set_aside"]}
    for f in db.all("SELECT * FROM fact WHERE person_id = ?", drop):
        same = [x for x in ours if said(x) == said(f)]
        repeated = any(x["source"] == f["source"] and x["record_person_id"] == f["record_person_id"] for x in same) or (
            same and not f["record_person_id"] and f["source"] in ("", "Entered by you"))
        if repeated or (f["type"] in stated.KINDS and stated.TOPIC[f["type"]].id in topics):
            c.delete("fact", f["id"])  # the same again, or another answer to what you already said of the one who stays
        else:
            c.update("fact", f["id"], person_id=keep)


def _family(db: Database, c: Change, keep: int, drop: int) -> None:
    held = {k["parent_id"] for k in parents(db, keep).values()}
    for k in db.all("SELECT * FROM parent_link WHERE child_id = ? OR parent_id = ?", drop, drop):
        if k["child_id"] == drop and k["parent_id"] in held:
            c.delete("parent_link", k["id"])
        else:
            c.update("parent_link", k["id"], **{"child_id" if k["child_id"] == drop else "parent_id": keep})
    for k in db.all("SELECT * FROM other_parent WHERE child_id = ? OR parent_id = ?", drop, drop):
        child, parent = (keep if k[x] == drop else k[x] for x in ("child_id", "parent_id"))
        if child == parent or db.one("SELECT 1 FROM other_parent WHERE child_id = ?1 AND parent_id = ?2 UNION SELECT 1 "
                                     "FROM parent_link WHERE child_id = ?1 AND parent_id = ?2", child, parent):
            c.delete("other_parent", k["id"])
        else:
            c.update("other_parent", k["id"], child_id=child, parent_id=parent)
    # Someone who is now a parent in the line that is followed need not stand beside it as well.
    for k in db.all("SELECT o.id FROM other_parent o JOIN parent_link l ON l.child_id = o.child_id AND l.parent_id = "
                    "o.parent_id WHERE o.child_id = ?1 OR o.parent_id = ?1", keep):
        c.delete("other_parent", k["id"])
    for k in db.all("SELECT * FROM couple WHERE a_id = ? OR b_id = ?", drop, drop):
        other = k["b_id"] if k["a_id"] == drop else k["a_id"]
        same = db.one("SELECT * FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", keep, other)
        if same is None:
            c.update("couple", k["id"], **{"a_id" if k["a_id"] == drop else "b_id": keep})
            continue
        # One marriage. What the other entry says of it goes into the gaps, and what disagrees into the note.
        more = {x: k[x] for x in ("date", "place", "source") if k[x] and not same[x]}
        differs = ", ".join(k[x] for x in ("date", "place") if k[x] and same[x] and fold(k[x]) != fold(same[x]))
        notes = [same["note"], k["note"], f"The other entry said {differs}." if differs else ""]
        c.delete("couple", k["id"])
        c.update("couple", same["id"], **more, note="\n".join(dict.fromkeys(x for x in notes if x)))
    for k in db.all("SELECT * FROM kin WHERE a_id = ? OR b_id = ?", drop, drop):
        x, y = (keep if k[i] == drop else k[i] for i in ("a_id", "b_id"))
        if x == y or db.one("SELECT 1 FROM kin WHERE type = ?2 AND ((a_id = ?1 AND b_id = ?3) OR (?4 AND a_id = ?3 "
                            "AND b_id = ?1))", x, k["type"], y, k["type"] in SYMMETRIC):
            c.delete("kin", k["id"])
        else:
            c.update("kin", k["id"], a_id=x, b_id=y)


# Finding them ---------------------------------------------------------------------------


def _pair(a: str, b: str) -> str:
    return "twins|" + "|".join(sorted((a, b)))


def alike(db: Database) -> list[tuple[int, int]]:
    """Pairs of entries that may be one person: names that fit, and nothing known of them that speaks against it."""
    told_apart = {r["key"] for r in db.all("SELECT key FROM settled WHERE key LIKE 'twins|%'")}
    born: dict[int, int] = {}
    for f in db.all("SELECT person_id, date FROM fact WHERE type IN ('birth', 'baptism') AND set_aside = 0 ORDER BY "
                    "type DESC, id"):
        if year := years(f["date"])[0]:
            born.setdefault(f["person_id"], year)
    groups: dict[str, list[Any]] = defaultdict(list)
    for p in db.all("SELECT * FROM person WHERE given != '' AND surname != '' AND status = 'confirmed' ORDER BY id"):
        if p["id"] in born:  # a shared name alone is common within a family
            groups[fold(p["surname"])[:1]].append(p)  # spellings of one surname nearly always begin alike
    found = []
    for group in groups.values():
        group.sort(key=lambda p: (born[p["id"]], p["id"]))
        for n, a in enumerate(group):
            for b in group[n + 1:]:
                if born[b["id"]] - born[a["id"]] > ROUGHLY:
                    break
                if a["sex"] and b["sex"] and a["sex"] != b["sex"] or _pair(a["uid"], b["uid"]) in told_apart or \
                        not same_name((a["given"], a["surname"]), (b["given"], b["surname"])):
                    continue
                x, y = known(db, a["id"]), known(db, b["id"])
                if not x.birth_year or not y.birth_year or abs(x.birth_year - y.birth_year) > YEARS_APART:
                    continue
                if x.death_year and y.death_year and abs(x.death_year - y.death_year) > YEARS_APART:
                    continue
                if not (is_ancestor(db, a["id"], b["id"]) or is_ancestor(db, b["id"], a["id"])):
                    found.append((min(a["id"], b["id"]), max(a["id"], b["id"])))
    return sorted(found)


def tell_apart(db: Database, c: Change, a: int, b: int) -> None:
    """Remember that these are two people, so they are not offered again."""
    x, y = (db.need("SELECT * FROM person WHERE id = ?", i) for i in (a, b))
    c.insert("settled", key=_pair(x["uid"], y["uid"]), text=f"{_name(x)} and {_name(y)} may be the same person.",
             reason="They are two people", created_at=now())
