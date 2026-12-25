"""Parent links the agent proposes: gathering evidence, judging strength, and your decisions."""

from __future__ import annotations

import json
import re
from typing import Any

from .db import Change, Database, now
from .matching import NAMES_PARENTS, Match, agrees, birth_years, independent, parent_name
from .names import fold, full, words
from .tree import find_partner, is_ancestor, link_parent, parents

ROLES = ("father", "mother")
ORDER = {"possible": 0, "probable": 1, "proven": 2}


class DecisionError(ValueError):
    """A decision cannot be carried out, with a reason fit for the screen."""


def names(proposal: Any) -> dict[str, tuple[str, str]]:
    return {r: (proposal[f"{r}_given"], proposal[f"{r}_surname"]) for r in ROLES}


def named(proposal: Any) -> str:
    return " and ".join(full(*n) for n in names(proposal).values() if n[0]) or "no one"


def match_names(m: Match) -> dict[str, tuple[str, str]]:
    father = (m.father["given"], m.father["surname"]) if m.father else ("", "")
    mother = parent_name(father[1], m.mother["given"], m.mother["surname"]) if m.mother else ("", "")
    return {"father": father, "mother": mother}


def _fuller(a: tuple[str, str], b: tuple[str, str]) -> tuple[str, str]:
    """The more complete of two agreeing names."""
    def size(given: str) -> int:
        return sum(len(w) for w in words(given))
    return (a[0] if size(a[0]) >= size(b[0]) else b[0]), a[1] or b[1]


def _compatible(p: Any, wanted: dict[str, tuple[str, str]]) -> bool:
    """No parent disagrees by name. One side may name only the father and the other only the mother."""
    return False not in _agreement(p, wanted)


def _agreement(p: Any, wanted: dict[str, tuple[str, str]]) -> list[bool | None]:
    ours = names(p)
    father = ours["father"][1] or wanted["father"][1]
    return [agrees(ours["father"], wanted["father"]),
            agrees(parent_name(father, *ours["mother"]), parent_name(father, *wanted["mother"]))]


def evidence_for(db: Database, child_id: int, reading_id: int) -> Any:
    return db.one("SELECT e.* FROM evidence e JOIN proposal p ON p.id = e.proposal_id "
                  "WHERE p.child_id = ? AND e.reading_id = ? AND p.status != 'withdrawn'", child_id, reading_id)


def add(db: Database, child: Any, reading: Any, doc: Any, m: Match, verdict: str, opinion: str) -> int:
    """Attach evidence to an agreeing proposal, or start a new one, then place it if it is strong enough."""
    wanted = match_names(m)
    existing = db.all("SELECT * FROM proposal WHERE child_id = ? AND status IN ('approved', 'pending') "
                      "ORDER BY status, id", child["id"])
    proposal = next((p for p in existing if _compatible(p, wanted)), None)
    who = full(child["given"], child["surname"])
    pair = " and ".join(full(*n) for n in wanted.values() if n[0])
    message = (f"More evidence that the parents of {who} were {pair}: {doc['title']}" if proposal
               else f"Proposed parents for {who}: {pair}, from {doc['title']}")
    with db.change("agent", "evidence" if proposal else "proposal", message, person_id=child["id"],
                   document_id=doc["id"], source=doc["source"]) as c:
        if proposal is None:
            earlier = [p for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status = 'denied'",
                                         child["id"]) if _compatible(p, wanted) and True in _agreement(p, wanted)]
            pid = c.insert("proposal", child_id=child["id"], strength="possible", created_at=now(),
                           note="You denied these parents before. This is new evidence." if earlier else "",
                           **{f"{r}_{k}": v for r, n in wanted.items()
                              for k, v in zip(("given", "surname"), n, strict=True)})
        else:
            pid = proposal["id"]
            ours = names(proposal)
            merged = {}
            for r in ROLES:
                given, surname = _fuller(ours[r], wanted[r])
                merged |= {f"{r}_given": given, f"{r}_surname": surname}
            if any(merged[k] != proposal[k] for k in merged) and proposal["status"] == "pending":
                c.update("proposal", pid, **merged)
        c.insert("evidence", proposal_id=pid, reading_id=reading["id"], child_rp=m.child["id"],
                 father_rp=m.father["id"] if m.father else None, mother_rp=m.mother["id"] if m.mother else None,
                 stated=int(m.stated), supports=json.dumps(m.supports), against=json.dumps(m.against),
                 verdict=verdict, opinion=opinion)
        c.conn.execute("UPDATE event SET proposal_id = ? WHERE id = ?", (pid, c.event_id))
        refresh(db, c, pid)
        for other in db.all("SELECT id FROM proposal WHERE child_id = ? AND id != ? AND status = 'pending'",
                            child["id"], pid):
            refresh(db, c, other["id"])
    return pid


def _rows(db: Database, proposal_id: int) -> list[Any]:
    return db.all(
        "SELECT e.*, r.transcription, r.record_type, r.record_date, r.record_place, r.reader, r.checked, "
        "d.kind, d.title, d.id AS doc_id, d.ai_allowed FROM evidence e JOIN reading r ON r.id = e.reading_id "
        "JOIN document d ON d.id = r.document_id WHERE e.proposal_id = ? ORDER BY e.id", proposal_id)


def assess(rows: list[Any], conflicts: list[str]) -> str:
    """Proven needs two independent records, or one that names the parents outright, and no open conflict."""
    records = [r for r in rows if r["kind"] != "clue" and r["record_type"] != "family tree"]
    if not records or conflicts:
        return "possible"
    # A model's own reading needs a second look, by a model or by a person, before it can prove anything.
    solid = [r for r in records if r["verdict"] == "yes" or r["checked"]]
    clear = [r for r in solid if not json.loads(r["against"])]
    direct = [r for r in clear if r["stated"] and r["kind"] == "record" and r["record_type"] in NAMES_PARENTS
              and len(json.loads(r["supports"])) >= 2]
    if direct:
        return "proven"
    for i, a in enumerate(clear):
        if any(a["doc_id"] != b["doc_id"] and independent(a["transcription"], b["transcription"])
               for b in clear[i + 1:]):
            return "proven"
    if any(not json.loads(r["against"]) or len(json.loads(r["supports"])) > 1 for r in records):
        return "probable"
    return "possible"


def by_role(rows: list[Any], conflicts: list[str]) -> dict[str, str]:
    """Strength for each parent, judged only on the records that name that parent."""
    return {role: assess(found, conflicts) for role in ROLES if (found := [r for r in rows if r[f"{role}_rp"]])}


def _weakest(strengths: dict[str, str]) -> str:
    return min(strengths.values(), key=ORDER.__getitem__, default="possible")


def _set_strength(db: Database, c: Change, proposal_id: int, strengths: dict[str, str]) -> None:
    for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ? AND status != 'imported'", proposal_id):
        c.update("parent_link", link["id"], strength=strengths.get(link["role"], "possible"))


def _conflicts(db: Database, p: Any, rows: list[Any]) -> list[str]:
    found = []
    links = parents(db, p["child_id"])
    ours = names(p)
    for role in ROLES:
        link = links.get(role)
        if link and link["proposal_id"] != p["id"]:
            q = db.one("SELECT given, surname FROM person WHERE id = ?", link["parent_id"])
            theirs = (q["given"], q["surname"])
            if role == "mother":
                father = ours["father"][1]
                verdict = agrees(parent_name(father, *ours[role]), parent_name(father, *theirs))
            else:
                verdict = agrees(ours[role], theirs)
            if verdict is False:
                found.append(f"The tree already has {full(*theirs)} as the {role}.")
    has_record = any(r["kind"] != "clue" for r in rows)
    for other in db.all("SELECT * FROM proposal WHERE child_id = ? AND id != ? AND status IN ('pending','approved')",
                        p["child_id"], p["id"]):
        if _compatible(other, ours):
            continue
        clue_only = not any(r["kind"] != "clue" for r in _rows(db, other["id"]))
        if clue_only and has_record:
            continue  # a clue does not cast doubt on a record
        found.append(f"Other evidence names different parents: {named(other)}.")
    return found


def refresh(db: Database, c: Change, proposal_id: int) -> None:
    """Work out strength again after evidence changes, and keep the tree in step."""
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None or p["status"] not in ("pending", "approved"):
        return
    rows = _rows(db, proposal_id)
    if not rows and p["status"] == "pending":
        _remove_from_tree(db, c, proposal_id)
        c.update("proposal", proposal_id, status="withdrawn", placed=0)
        return
    conflicts = _conflicts(db, p, rows)
    strengths = by_role(rows, conflicts)
    strength = _weakest(strengths)
    c.update("proposal", proposal_id, strength=strength, conflicts=json.dumps(conflicts),
             argument=_argument(db, p, rows, strength))
    if p["status"] == "approved" or p["placed"]:
        if p["status"] == "pending":
            _place(db, c, proposal_id)  # new evidence may name the other parent
        _set_strength(db, c, proposal_id, strengths)
    elif strength != "possible" and not p["note"]:
        _place(db, c, proposal_id)
        _set_strength(db, c, proposal_id, strengths)


def _argument(db: Database, p: Any, rows: list[Any], strength: str) -> str:
    child = db.one("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    records = [r for r in rows if r["kind"] != "clue"]
    lines = [f"The parents of {full(child['given'], child['surname'])} appear to be {named(p)}."]
    if not records:
        lines.append("So far this rests only on clues from family trees or books, which are not proof.")
    elif len(records) == 1:
        lines.append(f"This rests on one record, {records[0]['title']}.")
    else:
        lines.append(f"{len(records)} records agree.")
    if any(not r["stated"] for r in records):
        lines.append("At least one relationship is inferred from the household, not stated.")
    if records and strength == "probable":
        lines.append("A second independent record, or one made to state the parents, would settle it.")
    return " ".join(lines)


def _new_person(db: Database, c: Change, role: str, name: tuple[str, str], married: str) -> int:
    pid = c.insert("person", given=name[0], surname=name[1], sex="M" if role == "father" else "F",
                   status="provisional", origin="agent", created_at=now())
    if role == "mother" and not name[1] and married:
        c.insert("person_name", person_id=pid, given=name[0], surname=married, kind="married")
    return pid


def _place(db: Database, c: Change, proposal_id: int) -> None:
    """Put the proposed parents and their facts in the tree, marked provisional."""
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    ours = names(p)
    links = parents(db, p["child_id"])
    placed: dict[str, int] = {}
    for role in ROLES:
        if role in links:
            placed[role] = links[role]["parent_id"]
            if links[role]["proposal_id"] is None and ours[role][0]:
                c.update("parent_link", links[role]["id"], proposal_id=proposal_id)
    for role in ROLES:
        if role in placed or not ours[role][0]:
            continue
        other = placed.get("mother" if role == "father" else "father")
        pid = find_partner(db, other, ours[role]) if other else None
        if pid is None or is_ancestor(db, p["child_id"], pid):
            pid = _new_person(db, c, role, ours[role], ours["father"][1])
        link_parent(db, c, p["child_id"], pid, role, status="provisional", strength=p["strength"],
                    proposal_id=proposal_id)
        placed[role] = pid
    for row in _rows(db, proposal_id):
        _add_facts(db, c, p["child_id"], row, row["child_rp"], proposal_id)
        for role in ROLES:
            if row[f"{role}_rp"] and role in placed:
                _add_facts(db, c, placed[role], row, row[f"{role}_rp"], proposal_id)
    c.update("proposal", proposal_id, placed=1)


def _add_facts(db: Database, c: Change, person_id: int, row: Any, rp_id: int, proposal_id: int) -> None:
    rp = db.one("SELECT * FROM record_person WHERE id = ?", rp_id)
    have = {(f["type"], fold(f["date"]), fold(f["place"]), fold(f["value"]))
            for f in db.all("SELECT * FROM fact WHERE person_id = ?", person_id)}
    birth = rp["birth_date"]
    if not birth and rp["age"]:
        low, high, _ = birth_years(rp, row["record_date"])
        birth = f"abt {high}" if low else ""
    facts = [("birth", birth, rp["birth_place"], ""), ("death", rp["death_date"], rp["death_place"], ""),
             ("occupation", row["record_date"] if rp["occupation"] else "", "", rp["occupation"])]
    if rp["residence"] or row["record_type"] == "census":
        facts.append(("residence", row["record_date"], rp["residence"] or row["record_place"], ""))
    added = False
    for kind, date, place, value in facts:
        if not (date or place or value) or (kind, fold(date), fold(place), fold(value)) in have:
            continue
        c.insert("fact", person_id=person_id, type=kind, date=date, place=place, value=value,
                 source=row["title"], status="provisional", record_person_id=rp_id, proposal_id=proposal_id)
        added = True
    if added:  # records once too vague to match may match now that more is known
        c.conn.execute("DELETE FROM comparison WHERE person_id = ? AND outcome = 'weak'", (person_id,))


def _remove_from_tree(db: Database, c: Change, proposal_id: int) -> None:
    """Take out everything this proposal added, and anything built on top of it."""
    for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ?", proposal_id):
        if link["status"] == "provisional":
            c.delete("parent_link", link["id"])
            _prune(db, c, link["parent_id"])
        else:
            c.update("parent_link", link["id"], proposal_id=None, strength="")
    for fact in db.all("SELECT id FROM fact WHERE proposal_id = ? AND status = 'provisional'", proposal_id):
        c.delete("fact", fact["id"])


def _prune(db: Database, c: Change, person_id: int) -> None:
    """Remove a provisional person nobody else needs, then their own provisional parents."""
    p = db.one("SELECT * FROM person WHERE id = ?", person_id)
    if p is None or p["status"] != "provisional" or db.one(
        "SELECT 1 FROM parent_link WHERE parent_id = ?", person_id
    ):
        return
    above = [r["parent_id"] for r in db.all("SELECT parent_id FROM parent_link WHERE child_id = ?", person_id)]
    c.delete_person(person_id)
    for parent in above:
        _prune(db, c, parent)


def approve(db: Database, proposal_id: int, corrections: dict[str, str] | None = None, *,
            replace: bool = False) -> None:
    p = _pending(db, proposal_id)
    below = db.one("SELECT l.*, x.given, x.surname FROM parent_link l JOIN person x ON x.id = l.child_id "
                   "WHERE l.parent_id = ? AND l.status = 'provisional'", p["child_id"])
    if below:
        child = db.one("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
        raise DecisionError(f"First decide whether {full(child['given'], child['surname'])} is a parent of "
                            f"{full(below['given'], below['surname'])}. This link builds on that one.")
    fixed = {k: v.strip() for k, v in (corrections or {}).items() if k in p.keys() and re.match("father_|mother_", k)}
    if not any((fixed.get(f"{r}_given", p[f"{r}_given"])) for r in ROLES):
        raise DecisionError("Give at least one parent a first name.")
    changed = {k: v for k, v in fixed.items() if v != p[k]}
    child = db.one("SELECT * FROM person WHERE id = ?", p["child_id"])
    who = full(child["given"], child["surname"])
    with db.change("you", "approve", "", person_id=p["child_id"], proposal_id=proposal_id) as c:
        if changed:
            c.update("proposal", proposal_id, **changed)
        p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
        ours = names(p)
        for role, link in parents(db, p["child_id"]).items():
            if not ours[role][0]:
                continue
            current = db.one("SELECT * FROM person WHERE id = ?", link["parent_id"])
            theirs = (current["given"], current["surname"])
            if link["proposal_id"] == proposal_id:
                if link["status"] == "provisional" and theirs != ours[role]:
                    c.update("person", current["id"], given=ours[role][0], surname=ours[role][1])
                continue
            father = ours["father"][1]
            ok = agrees(parent_name(father, *ours[role]), parent_name(father, *theirs)) if role == "mother" \
                else agrees(ours[role], theirs)
            if ok is False:
                if not replace:
                    raise DecisionError(f"The tree already has {full(*theirs)} as the {role}. "
                                        "Approve with “replace” to change it, or deny this evidence.")
                c.delete("parent_link", link["id"])
                _prune(db, c, link["parent_id"])
        _place(db, c, proposal_id)
        # Your approval settles any rival; the strength still reflects the evidence itself.
        for rival in db.all("SELECT * FROM proposal WHERE child_id = ? AND id != ? AND status IN "
                            "('pending', 'approved')", p["child_id"], proposal_id):
            if not _compatible(rival, ours):
                _remove_from_tree(db, c, rival["id"])
                c.update("proposal", rival["id"], status="denied", placed=0, decided_at=now())
        strengths = by_role(_rows(db, proposal_id), [])
        strength = _weakest(strengths)
        for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ?", proposal_id):
            c.update("parent_link", link["id"], status="confirmed",
                     strength=strengths.get(link["role"], "possible"))
            c.update("person", link["parent_id"], status="confirmed")
        for fact in db.all("SELECT id FROM fact WHERE proposal_id = ? AND status = 'provisional'", proposal_id):
            c.update("fact", fact["id"], status="confirmed")
        c.update("proposal", proposal_id, status="approved", decided_at=now(), strength=strength, conflicts="[]")
        note = " (names corrected)" if changed else ""
        c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                       (f"Approved {named(p)} as parents of {who}{note}", c.event_id))


def deny(db: Database, proposal_id: int, reason: str = "") -> None:
    p = _pending(db, proposal_id)
    child = db.one("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    message = f"Denied {named(p)} as parents of {full(child['given'], child['surname'])}"
    with db.change("you", "deny", message + (f": {reason.strip()}" if reason.strip() else ""),
                   person_id=p["child_id"], proposal_id=proposal_id) as c:
        _remove_from_tree(db, c, proposal_id)
        c.update("proposal", proposal_id, status="denied", placed=0, decided_at=now(), note=reason.strip())
        for other in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", p["child_id"]):
            refresh(db, c, other["id"])


def _pending(db: Database, proposal_id: int) -> Any:
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None:
        raise DecisionError("This proposal no longer exists.")
    if p["status"] != "pending":
        raise DecisionError(f"This was already {p['status']}.")
    return p


def withdraw_reading(db: Database, c: Change, reading_id: int) -> None:
    """Remove a reading's evidence before it is corrected or deleted. It is compared again afterwards."""
    for e in db.all("SELECT * FROM evidence WHERE reading_id = ?", reading_id):
        c.delete("evidence", e["id"])
        refresh(db, c, e["proposal_id"])


def details(db: Database, proposal_id: int) -> dict[str, Any]:
    """Everything the Review screen shows for one proposal."""
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None:
        raise DecisionError("This proposal no longer exists.")
    child = db.one("SELECT * FROM person WHERE id = ?", p["child_id"])
    items = []
    for r in _rows(db, proposal_id):
        def quote(rp_id: int | None, child_rp: int = r["child_rp"]) -> dict[str, Any] | None:
            if not rp_id:
                return None
            rp = dict(db.one("SELECT * FROM record_person WHERE id = ?", rp_id))
            relation = db.one("SELECT quote, stated FROM record_relation WHERE a_id = ? AND b_id = ?", rp_id, child_rp)
            return {**rp, "flags": json.loads(rp["flags"]), "relation": relation["quote"] if relation else ""}
        reading = db.one("SELECT * FROM reading WHERE id = ?", r["reading_id"])
        doc = db.one("SELECT * FROM document WHERE id = ?", r["doc_id"])
        items.append({"id": r["id"], "stated": bool(r["stated"]), "supports": json.loads(r["supports"]),
                      "against": json.loads(r["against"]), "verdict": r["verdict"], "opinion": r["opinion"],
                      "reading": dict(reading), "document": dict(doc), "child": quote(r["child_rp"]),
                      "father": quote(r["father_rp"]), "mother": quote(r["mother_rp"])})
    rivals = [o["detail"] for o in db.all(
        "SELECT c.detail FROM comparison c WHERE c.person_id = ? AND c.outcome = 'different' AND c.detail != '' "
        "LIMIT 10", p["child_id"])]
    replaces = [x for x in json.loads(p["conflicts"]) if x.startswith("The tree already has")]
    return {**dict(p), "conflicts": json.loads(p["conflicts"]), "child": dict(child), "evidence": items,
            "ruled_out": rivals, "replaces": bool(replaces)}


__all__ = ["DecisionError", "add", "approve", "deny", "details", "evidence_for", "withdraw_reading"]
