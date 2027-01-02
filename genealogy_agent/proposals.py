"""Claims about who someone's parents were: the testimony, the judge's rulings, and your decisions."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

from . import court, fitting
from .copies import same
from .court import ORDER, Wanted, assess, lacking, same_record
from .dates import day, parse_date, years
from .db import Change, Database, now
from .matching import Match, agrees, birth_years, parent_name
from .names import fold, full, words
from .reading import FACTS, on_page
from .tree import (
    Known,
    find_couple,
    find_partner,
    is_ancestor,
    is_settled,
    known,
    known_beside,
    link_parent,
    parents,
    sought,
)

ROLES = ("father", "mother")
# Why the user may reject a claim. "reading" has the records read again instead of being remembered against them.
REASONS = ("person", "relationship", "reading", "known")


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


def _separate(db: Database, child_id: int) -> bool:
    """Whether the user decides on this person's father and mother one at a time."""
    said = [tuple(bool(names(p)[r][0]) for r in ROLES) for p in db.all(
        "SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn'", child_id)]
    return (True, False) in said and (False, True) in said


def _open_claim(db: Database, child_id: int, wanted: dict[str, tuple[str, str]], sibling: str,
                role: str = "") -> tuple[Any, bool]:
    """The open claim this testimony belongs to, and whether it may be heard at all.

    A sibling's record may back an open claim, or open the first one. It never starts a rival to a claim made by the
    person's own records, nor revives one the user denied, because a same-name sibling is an easy mistake.
    """
    claims = db.all("SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' ORDER BY status, id", child_id)
    if role:  # a claim about the other parent says nothing of this one
        claims = [p for p in claims if names(p)[role][0]]
    fits = [p for p in claims if _compatible(p, wanted) and (not sibling or True in _agreement(p, wanted))]
    live = [p for p in claims if p["status"] != "denied"]
    # One approved for a single parent has nothing more to ask, so a record that names the other opens a new claim.
    claim = next((p for p in fits if p["status"] != "denied" and not (p["status"] == "approved" and any(
        n[0] and not names(p)[role][0] and role not in parents(db, child_id) for role, n in wanted.items()))), None)
    return claim, not sibling or claim is not None or not (live or fits)


def welcome(db: Database, child_id: int, m: Match, sibling: str) -> bool:
    """Whether testimony about a sibling may be heard, asked before a model is troubled with it."""
    return _open_claim(db, child_id, match_names(m), sibling)[1]


def repeats_rejected(db: Database, child_id: int, m: Match, reading: Any, doc: Any) -> bool:
    """Whether a record only repeats one behind parents the user rejected, such as an index entry of it."""
    new = {**dict(reading), "doc_id": doc["id"]}
    return any(_compatible(p, match_names(m)) and True in _agreement(p, match_names(m))
               and any(same(new, r) for r in claim_rows(db, p["id"]) if not r["sibling"])
               for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status = 'denied'", child_id))


def add(db: Database, child: Any, reading: Any, doc: Any, m: Match, verdict: str, opinion: str,
        questions: list[dict[str, str]] | None = None, sibling: str = "") -> int:
    """Hear testimony, for both parents together or for each where the user decides on them one at a time."""
    if not _separate(db, child["id"]):
        return _hear(db, child, reading, doc, m, verdict, opinion, questions, sibling)
    alone = [(role, replace(m, father=m.father if role == "father" else None,
                            mother=m.mother if role == "mother" else None))
             for role, n in match_names(m).items() if n[0]]
    return max((_hear(db, child, reading, doc, one, verdict, opinion, questions, sibling, role)
                for role, one in alone), default=0)


def _hear(db: Database, child: Any, reading: Any, doc: Any, m: Match, verdict: str, opinion: str,
          questions: list[dict[str, str]] | None = None, sibling: str = "", role: str = "") -> int:
    """Hear testimony for an agreeing claim, or open a new claim. The judge rules on it afterwards.

    Returns 0 when a sibling's testimony is not welcome.
    """
    wanted = match_names(m)
    proposal, heard = _open_claim(db, child["id"], wanted, sibling, role)
    if not heard:
        return 0
    who = full(child["given"], child["surname"])
    pair = " and ".join(full(*n) for n in wanted.values() if n[0])
    about = f", about their sibling {sibling}," if sibling else ""
    message = f"{doc['title']}{about} {'also ' if proposal else ''}says the parents of {who} were {pair}"
    with db.change("agent", "evidence" if proposal else "proposal", message, person_id=child["id"],
                   artifact_id=doc["id"], source=doc["source"]) as c:
        if proposal is None:
            earlier = [p for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status = 'denied'",
                                         child["id"]) if _compatible(p, wanted) and True in _agreement(p, wanted)]
            pid = c.insert("proposal", child_id=child["id"], strength="possible", created_at=now(),
                           note="You rejected these parents before. This is a new record." if earlier else "",
                           **{f"{r}_{k}": v for r, n in wanted.items()
                              for k, v in zip(("given", "surname"), n, strict=True)})
        else:
            pid = proposal["id"]
            ours, theirs = names(proposal), dict(wanted)
            # A record that names the mother alone may give her married name, which only the father's surname shows.
            father = ours["father"][1] or theirs["father"][1]
            ours["mother"], theirs["mother"] = (parent_name(father, *x["mother"]) for x in (ours, theirs))
            merged: dict[str, str] = {}
            for r in ROLES:
                given, surname = _fuller(ours[r], theirs[r])
                merged |= {f"{r}_given": given, f"{r}_surname": surname}
            if any(merged[k] != proposal[k] for k in merged) and proposal["status"] == "pending":
                c.update("proposal", pid, **merged)
        c.insert("evidence", proposal_id=pid, reading_id=reading["id"], child_rp=m.child["id"],
                 father_rp=m.father["id"] if m.father else None, mother_rp=m.mother["id"] if m.mother else None,
                 stated=int(m.stated), supports=json.dumps(m.supports), against=json.dumps(m.against),
                 verdict=verdict, opinion=opinion, interrogation=json.dumps(questions or []),
                 sibling=sibling, level=m.level)
        c.conn.execute("UPDATE event SET proposal_id = ? WHERE id = ?", (pid, c.event_id))
        others = [x["id"] for x in db.all("SELECT id FROM proposal WHERE child_id = ? AND id != ? AND status = "
                                          "'pending'", child["id"], pid)]
        # Claims without a record of the person's own go first, so any that must yield leave the tree before this one.
        lesser = [x for x in others if not own_record(claim_rows(db, x))]
        for x in [*lesser, pid, *(x for x in others if x not in lesser)]:
            refresh(db, c, x)
    return pid


def claim_rows(db: Database, proposal_id: int) -> list[Any]:
    return db.all(
        "SELECT e.*, r.transcription, r.record_type, r.record_date, r.record_place, "
        "r.reader, r.checked, r.version, r.informant, "
        "d.kind, d.title, d.id AS doc_id, d.ai_allowed, "
        + ", ".join(f"(SELECT max(x.stated) FROM record_relation x WHERE x.type = 'parent_of' AND x.a_id = e.{role}_rp "
                    f"AND x.b_id = e.child_rp) AS {role}_stated" for role in ROLES)
        + " FROM evidence e JOIN reading r ON r.id = e.reading_id "
        "JOIN artifact d ON d.id = r.artifact_id WHERE e.proposal_id = ? ORDER BY e.id", proposal_id)


def own_record(rows: list[Any]) -> bool:
    """Whether any record here is about the person, rather than a sibling."""
    return any(r["kind"] != "clue" and not r["sibling"] for r in rows)


def by_role(rows: list[Any], conflicts: list[str]) -> dict[str, str]:
    """Strength for each parent, judged only on the records that name that parent."""
    return {role: assess(found, conflicts) for role in ROLES if (found := _naming(rows, role))}


def _naming(rows: list[Any], role: str) -> list[dict[str, Any]]:
    """The records that name this parent. One can state the father and only suggest the mother."""
    return [{**dict(r), "stated": r[f"{role}_stated"]} for r in rows if r[f"{role}_rp"]]


def claim_strength(rows: list[Any]) -> str:
    """How strong the records of a claim are by themselves, whatever else speaks against it."""
    return _weakest(by_role(rows, []))


def _weakest(strengths: dict[str, str]) -> str:
    return min(strengths.values(), key=ORDER.__getitem__, default="possible")


def _set_strength(db: Database, c: Change, proposal_id: int, strengths: dict[str, str]) -> None:
    for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ? AND status != 'imported'", proposal_id):
        c.update("parent_link", link["id"], strength=strengths.get(link["role"], "possible"))


def other_claims(db: Database, p: Any, rows: list[Any]) -> list[Any]:
    """Other open claims that name different parents."""
    has_record = any(r["kind"] != "clue" for r in rows)
    found = []
    for other in db.all("SELECT * FROM proposal WHERE child_id = ? AND id != ? AND status IN ('pending','approved')",
                        p["child_id"], p["id"]):
        if _compatible(other, names(p)):
            continue
        theirs = claim_rows(db, other["id"])
        if has_record and not any(r["kind"] != "clue" for r in theirs):
            continue  # a clue does not cast doubt on a record
        if own_record(rows) and other["status"] == "pending" and not own_record(theirs):
            continue  # nor does a sibling's record on the person's own
        found.append(other)
    return found


def _beside_tree(db: Database, p: Any) -> dict[str, tuple[Any, bool | None, tuple[str, str]]]:
    """Each parent in the tree, with whether the claim agrees and what the parent is called."""
    found = {}
    ours = names(p)
    for role, link in parents(db, p["child_id"]).items():
        q = db.need("SELECT given, surname FROM person WHERE id = ?", link["parent_id"])
        theirs, named_ = (q["given"], q["surname"]), ours[role]
        if role == "mother":
            named_, theirs = (parent_name(ours["father"][1], *x) for x in (named_, theirs))
        verdict = agrees(named_, theirs)
        if verdict is False and any(agrees(named_, parent_name(ours["father"][1], *x) if role == "mother" else x)
                                    for x in known_beside(db, p["child_id"], role)):
            verdict = True  # a birth parent, say, of someone whose adoptive line is researched
        found[role] = link, verdict, (q["given"], q["surname"])
    return found


def _conflicts(db: Database, p: Any, rows: list[Any]) -> list[str]:
    found = [f"The tree already has {full(*theirs)} as the {role}."
             for role, (link, verdict, theirs) in _beside_tree(db, p).items()
             if verdict is False and link["proposal_id"] != p["id"]]
    return found + [f"Other evidence names different parents: {named(x)}." for x in other_claims(db, p, rows)]


def moot(db: Database, p: Any, check: bool = False) -> str:
    """Why an open claim needs no answer, because the parents are settled, or empty if it does need one.

    A claim that agrees with the tree asks nothing, unless it names a parent or a maiden name the tree lacks. One that
    disagrees is put to the user only if a record of the person's own says so and the judge does not turn it down.
    """
    if p["status"] != "pending":
        return ""
    if p["put_off"] and p["put_off"] == _docket(db, p, claim_rows(db, p["id"])):
        return "You put this off until another record speaks to it."
    if check:
        return ""
    ours, beside = names(p), _beside_tree(db, p)
    said = [role for role in ROLES if ours[role][0]]
    if said and all(any(agrees(parent_name(ours["father"][1], *ours[role]) if role == "mother" else ours[role],
                               parent_name(ours["father"][1], *x) if role == "mother" else x)
                        for x in known_beside(db, p["child_id"], role)) for role in said):
        return "These parents are already in your tree, beside the ones whose line is researched."
    if any(not is_settled(beside[role][0] if role in beside else None) for role in said):
        return ""
    if any(beside[role][1] is False for role in said):
        rows = claim_rows(db, p["id"])
        if not own_record(rows):
            return "The parents are already in your tree. Only secondhand sources or a sibling’s record say otherwise."
        ruling = standing_ruling(db, p, rows)
        return "The parents are already in your tree, and the agent found this not supported." \
            if ruling and ruling["verdict"] == "not justified" else ""
    return "" if any(_maiden(role, ours, beside[role][2]) for role in said) else \
        "This agrees with the parents already in your tree, so there is nothing to decide."


def _maiden(role: str, ours: dict[str, tuple[str, str]], theirs: tuple[str, str]) -> str:
    """The surname a claim gives for a parent whose surname the tree lacks."""
    return "" if theirs[1] else parent_name(ours["father"][1], *ours[role])[1] if role == "mother" else ours[role][1]


def open_claims(db: Database, child_id: int, check: bool = False) -> list[Any]:
    """The claims about someone's parents that still need an answer."""
    return [p for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status = 'pending' ORDER BY id", child_id)
            if not moot(db, p, check)]


def undecided(db: Database, people: set[int], check: bool = False) -> list[Any]:
    """The same for all of these people."""
    return [p for p in db.all("SELECT * FROM proposal WHERE status = 'pending' ORDER BY id")
            if p["child_id"] in people and not moot(db, p, check)]


def refresh(db: Database, c: Change, proposal_id: int) -> None:
    """Work out strength again after evidence changes, and keep the tree in step."""
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None or p["status"] not in ("pending", "approved"):
        return
    rows = claim_rows(db, proposal_id)
    if not rows and p["status"] == "pending":
        _remove_from_tree(db, c, proposal_id)
        c.update("proposal", proposal_id, status="withdrawn", placed=0)
        return
    conflicts = _conflicts(db, p, rows)
    strengths = by_role(rows, conflicts)
    ruling = standing_ruling(db, p, rows) if p["status"] == "pending" else None  # your approval outranks the judge
    if ruling:
        strengths = {role: court.capped(x, ruling["verdict"]) for role, x in strengths.items()}
    strength = _weakest(strengths)
    c.update("proposal", proposal_id, strength=strength, conflicts=json.dumps(conflicts),
             argument=_argument(db, p, rows, strength))
    yields = p["status"] == "pending" and any(r["sibling"] for r in rows) and not own_record(rows) and any(
        own_record(claim_rows(db, x["id"])) for x in other_claims(db, p, rows))
    vague = p["status"] == "pending" and own_record(rows) and claim_strength(rows) == "possible"
    if p["placed"] and (yields or vague or (ruling and ruling["verdict"] == "not justified")):
        _remove_from_tree(db, c, proposal_id)
        c.update("proposal", proposal_id, placed=0)
    elif p["status"] == "approved" or p["placed"]:
        if p["status"] == "pending":
            _place(db, c, proposal_id)  # new evidence may name the other parent
        _set_strength(db, c, proposal_id, strengths)
    elif ruling and strength != "possible" and not p["note"]:
        _place(db, c, proposal_id)
        _set_strength(db, c, proposal_id, strengths)


# Rulings ---------------------------------------------------------------------------------


def _docket(db: Database, p: Any, rows: list[Any]) -> str:
    return court.docket(p, rows, [r["id"] for r in other_claims(db, p, rows)])


def standing_ruling(db: Database, p: Any, rows: list[Any] | None = None) -> Any:
    """The latest ruling, unless the testimony has changed since."""
    rows = claim_rows(db, p["id"]) if rows is None else rows
    ruling = db.one("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1", p["id"])
    return ruling if ruling and ruling["docket"] == _docket(db, p, rows) else None


def awaiting_judge(db: Database, child_id: int, check: bool = False) -> list[Any]:
    return [p for p in open_claims(db, child_id, check) if standing_ruling(db, p) is None]


def any_open(db: Database) -> bool:
    return bool(db.one("SELECT 1 FROM proposal WHERE status = 'pending'"))


def judged_by_others(db: Database, child_id: int, trusted: set[str], check: bool = False) -> list[Any]:
    """Open claims found well supported by a model that is not among those trusted to decide."""
    return [p for p in open_claims(db, child_id, check) if (ruling := standing_ruling(db, p))
            and ruling["verdict"] == "justified" and ruling["judge"] not in trusted | {court.BY_RULES}]


def heard_by_rules(db: Database, child_id: int, check: bool = False) -> list[Any]:
    """Open claims the rules of evidence decided alone, although a judge could hear them."""
    found = []
    for p in open_claims(db, child_id, check):
        rows = claim_rows(db, p["id"])
        ruling = standing_ruling(db, p, rows)
        if ruling and ruling["judge"] == court.BY_RULES and court.records(rows) and all(r["ai_allowed"] for r in rows):
            found.append(p)
    return found


def never_interrogated(db: Database, child_id: int) -> list[Any]:
    """Testimony on open claims that no model questioned, such as while none was set up."""
    return db.all("SELECT e.* FROM evidence e JOIN proposal p ON p.id = e.proposal_id JOIN reading r ON r.id = "
                  "e.reading_id JOIN artifact a ON a.id = r.artifact_id WHERE p.child_id = ? AND p.status = 'pending' "
                  "AND e.verdict = 'not asked' AND r.checked = 0 AND a.ai_allowed = 1 AND a.kind != 'clue' "
                  "ORDER BY e.id", child_id)


def interrogated(db: Database, evidence: Any, version: int, child_id: int, title: str, verdict: str, opinion: str,
                 against: list[str], questions: list[dict[str, str]]) -> None:
    """Enter an interrogation that came after the testimony. The judge then hears the claim again."""
    with db.tx() as conn:
        if db.one("SELECT 1 FROM evidence e JOIN reading r ON r.id = e.reading_id WHERE e.id = ? AND r.version = ? "
                  "AND e.verdict = 'not asked'", evidence["id"], version) is None:
            return  # corrected or withdrawn while the model was thinking
        said = {"yes": "it holds up", "no": "it is about someone else"}.get(verdict, "it is not certain")
        with db.change("agent", "different" if verdict == "no" else "evidence",
                       f"Double-checked {title}, which had been used without it: {said}", person_id=child_id) as c:
            if verdict == "no":
                c.delete("evidence", evidence["id"])
                conn.execute("INSERT OR REPLACE INTO comparison VALUES (?,?,'different',?)",
                             (evidence["reading_id"], child_id, opinion))
            else:
                c.update("evidence", evidence["id"], verdict=verdict, opinion=opinion,
                         against=json.dumps(json.loads(evidence["against"]) + against),
                         interrogation=json.dumps(questions))
            refresh(db, c, evidence["proposal_id"])


def hearing(db: Database, p: Any) -> dict[str, Any]:
    """Everything put before the judge."""
    rows = claim_rows(db, p["id"])
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    who, conflicts = full(child["given"], child["surname"]), _conflicts(db, p, rows)
    rivals = [named(x) for x in other_claims(db, p, rows)]
    heard = []
    for r in rows:
        said = [db.value("SELECT quote FROM record_person WHERE id = ?", r["child_rp"])]
        said += [db.value("SELECT quote FROM record_relation WHERE type = 'parent_of' AND a_id = ? AND b_id = ?",
                          r[f"{x}_rp"], r["child_rp"])
                 for x in ROLES if r[f"{x}_rp"]]
        heard.append({**dict(r), "quotes": list(dict.fromkeys(said))})
    return {"docket": _docket(db, p, rows), "rows": heard, "child": who, "claim": named(p), "rivals": rivals,
            "strength": _weakest(by_role(rows, conflicts)), "steps": court.reasoning(rows, conflicts, named(p), who),
            # What the model may see: parents already in the tree are left out, so it cannot simply agree with them.
            "open_steps": court.reasoning(rows, [f"Another claim names {x}." for x in rivals], named(p), who)}


def rule(db: Database, proposal_id: int, heard: dict[str, Any], ruling: dict[str, Any], judge: str,
         appeal: Any = None) -> bool:
    """Enter a ruling and act on it. False if the testimony or the appeal changed while the judge was thinking.

    An approved claim can be ruled on only by appeal. Its place in the tree is the user's decision, so it stays.
    """
    with db.tx():
        p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
        if p is None or p["status"] not in (("pending", "approved") if appeal else ("pending",)):
            return False
        if _docket(db, p, claim_rows(db, proposal_id)) != heard["docket"]:
            return False
        if appeal and not db.one("SELECT 1 FROM appeal WHERE id = ? AND status = 'open'", appeal["id"]):
            return False
        again = " on a second look" if appeal else ""
        message = (f"Answered “{court.PLAIN[ruling['verdict']]}”{again} on {heard['claim']} as the parents of "
                   f"{heard['child']}")
        with db.change("agent", "ruling", message, person_id=p["child_id"], proposal_id=proposal_id) as c:
            made = c.insert(
                "ruling", proposal_id=proposal_id, docket=heard["docket"], verdict=ruling["verdict"],
                justification=ruling["justification"], deductive=json.dumps(ruling["deductive"]),
                inductive=json.dumps(ruling["inductive"]), missing=ruling["missing"],
                leads=json.dumps(ruling["leads"]), judge=judge, edition=court.EDITION, created_at=now(),
                second=json.dumps(ruling["second"]) if ruling.get("second") else "")
            if appeal:
                c.update("appeal", appeal["id"], status="heard", ruling_id=made, closed_at=now())
            for claim in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending' "
                                "ORDER BY id != ?, id", p["child_id"], proposal_id):
                refresh(db, c, claim["id"])
    return True


# Appeals ---------------------------------------------------------------------------------


def open_appeal(db: Database, proposal_id: int) -> Any:
    return db.one("SELECT * FROM appeal WHERE proposal_id = ? AND status = 'open'", proposal_id)


def appealed(db: Database) -> list[Any]:
    """Claims with an appeal waiting, oldest appeal first. A claim you denied is closed, so it is not heard."""
    return db.all("SELECT p.* FROM proposal p JOIN appeal a ON a.proposal_id = p.id AND a.status = 'open' "
                  "WHERE p.status IN ('pending', 'approved') ORDER BY a.id")


def cannot_appeal(db: Database, p: Any) -> str:
    """Why a claim's ruling cannot be appealed, or empty if it can."""
    rows = claim_rows(db, p["id"])
    if p["status"] not in ("pending", "approved"):
        return "You have already decided this. Undo your decision in History first."
    if not db.one("SELECT 1 FROM ruling WHERE proposal_id = ?", p["id"]):
        return "There is no answer to look at again yet."
    if p["status"] == "pending" and standing_ruling(db, p, rows) is None:
        return "The records have changed, so the agent will answer again by itself."
    if not court.records(rows):
        return "This rests only on secondhand sources, so no model is asked."
    if not all(r["ai_allowed"] for r in rows):
        return "No model may see some of these records, so none can be asked."
    return ""


def appeal(db: Database, proposal_id: int, grounds: str = "") -> None:
    """Ask for a claim to be heard again on the same testimony."""
    with db.tx():
        p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
        if p is None:
            raise DecisionError("This suggestion no longer exists.")
        if open_appeal(db, proposal_id):
            raise DecisionError("A second look is already waiting.")
        if why := cannot_appeal(db, p):
            raise DecisionError(why)
        child, grounds = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"]), grounds.strip()
        message = f"Asked for a second look at {named(p)} as the parents of {full(child['given'], child['surname'])}"
        with db.change("you", "appeal", message + (f": {grounds}" if grounds else ""), person_id=p["child_id"],
                       proposal_id=proposal_id) as c:
            c.insert("appeal", proposal_id=proposal_id, grounds=grounds, created_at=now())


def older(db: Database, people: set[int] | None = None, check: bool = False) -> list[Any]:
    """Unsettled claims last ruled on under earlier instructions, which a judge could hear again."""
    return [p for p in db.all(
        "SELECT p.* FROM proposal p JOIN ruling r ON r.id = (SELECT max(id) FROM ruling WHERE proposal_id = p.id) "
        "WHERE r.edition < ? AND p.status IN ('pending', 'approved') AND p.strength != 'proven' AND NOT EXISTS "
        "(SELECT 1 FROM appeal a WHERE a.proposal_id = p.id AND a.status = 'open') ORDER BY p.id", court.EDITION)
        if (people is None or p["child_id"] in people) and not cannot_appeal(db, p) and not moot(db, p, check)]


def appeal_older(db: Database, people: set[int] | None = None, check: bool = False) -> int:
    with db.tx():
        claims = older(db, people, check)
        if claims:
            count = "1 older answer" if len(claims) == 1 else f"{len(claims)} older answers"
            with db.change("you", "appeal", f"Asked for a second look at {count}") as c:
                for p in claims:
                    c.insert("appeal", proposal_id=p["id"], created_at=now())
    return len(claims)


def withdraw_appeals(db: Database, claims: list[Any]) -> int:
    """Call off the appeals waiting on these claims. Their rulings stand."""
    with db.tx():
        waiting = [a for p in claims if (a := open_appeal(db, p["id"]))]
        if waiting:
            one = claims[0] if len(claims) == 1 else None
            message = f"Called off {f'the second look at {named(one)}' if one else f'{len(waiting)} second looks'}"
            refs = {"person_id": one["child_id"], "proposal_id": one["id"]} if one else {}
            with db.change("you", "appeal", message, **refs) as c:
                for a in waiting:
                    c.update("appeal", a["id"], status="withdrawn", closed_at=now())
    return len(waiting)


def dismiss(db: Database, p: Any, appeal: Any, why: str) -> None:
    """Close an appeal no judge could hear. The earlier ruling stands."""
    with db.change("agent", "appeal", f"Did not take a second look at {named(p)}: {why}", person_id=p["child_id"],
                   proposal_id=p["id"]) as c:
        if db.one("SELECT 1 FROM appeal WHERE id = ? AND status = 'open'", appeal["id"]):
            c.update("appeal", appeal["id"], status="dismissed", outcome=why, closed_at=now())


def wanted(db: Database, person: Known, check: bool = False) -> list[Wanted]:
    """The records that would settle this person's open claims, named so a source can look them up."""
    found: list[Wanted] = []
    missing = sought(db, person.id, check)
    if not missing:
        return []
    for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status IN ('pending', 'approved') "
                    "AND strength != 'proven' ORDER BY id", person.id):
        ruling = db.one("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1", p["id"])
        if ruling is None:
            continue
        for x in json.loads(ruling["leads"]):
            if x["who"] in ROLES and x["who"] not in missing:
                continue
            if ruling["verdict"] == "not justified" and x["who"] != "person":
                continue  # nobody should spend searches on parents the judge has turned away
            given, surname = filed_under(person, p, x["who"], x["record"])
            if fold(given) and surname:
                w = Wanted(x["record"], x["who"], given, surname, x["from"], x["to"], x["place"], x["why"])
                if not any(same_record(w.key, other.key) for other in found):
                    found.append(w)
    return found


def filed_under(person: Known, p: Any, who: str, record: str) -> tuple[str, str]:
    """The name a record would carry. A claim is needed only for a parent.

    Women are usually filed under a husband's surname once married.
    """
    if who == "person":
        given, surname = person.given, person.surname
        husband = next(iter(person.married), "")
    else:
        given, surname = names(p)[who]
        husband = p["father_surname"] if who == "mother" else ""
    return given, surname if record in ("birth", "baptism", "marriage") else husband or surname


def _argument(db: Database, p: Any, rows: list[Any], strength: str) -> str:
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    records = [r for r in rows if r["kind"] != "clue"]
    who = full(child["given"], child["surname"])
    lines = [f"The parents of {who} appear to be {named(p)}." if all(n[0] for n in names(p).values()) else
             f"{named(p)} appears to be a parent of {who}."]
    if not records:
        lines.append("So far this rests only on family trees or books, "
                     "which are secondhand and prove nothing by themselves.")
    elif len(records) == 1:
        lines.append(f"This rests on one record, {records[0]['title']}.")
    else:
        lines.append(f"{len(records)} records agree.")
    if any(not r["stated"] for r in records):
        lines.append("At least one relationship is inferred from the household, not stated.")
    if more := next((x for role in ROLES if (x := lacking(_naming(rows, role)))), ""):
        lines.append(more)
    return " ".join(lines)


def _new_person(db: Database, c: Change, role: str, name: tuple[str, str], married: str) -> int:
    pid = c.insert("person", given=name[0], surname=name[1], sex="M" if role == "father" else "F",
                   status="provisional", origin="agent", created_at=now())
    if role == "mother" and not name[1] and married:
        c.insert("person_name", person_id=pid, given=name[0], surname=married, kind="married")
    return pid


def _place(db: Database, c: Change, proposal_id: int) -> None:
    """Put the proposed parents and their facts in the tree, marked provisional."""
    p = db.need("SELECT * FROM proposal WHERE id = ?", proposal_id)
    ours = names(p)
    links = parents(db, p["child_id"])
    placed: dict[str, int] = {}
    for role in ROLES:
        if role in links:
            placed[role] = links[role]["parent_id"]
            if links[role]["proposal_id"] is None and ours[role][0]:
                c.update("parent_link", links[role]["id"], proposal_id=proposal_id)
    if not placed:
        # The same couple may already be here from another tree. Joining them brings their own ancestors along.
        couple = find_couple(db, known(db, p["child_id"]), ours["father"], ours["mother"])
        if couple and not any(is_ancestor(db, p["child_id"], x) for x in couple):
            for role, pid in zip(ROLES, couple, strict=True):
                link_parent(db, c, p["child_id"], pid, role, status="provisional", strength=p["strength"],
                            proposal_id=proposal_id)
                placed[role] = pid
    for role in ROLES:
        if role in placed or not ours[role][0]:
            continue
        other = placed.get("mother" if role == "father" else "father")
        partner = find_partner(db, other, ours[role]) if other else None
        if partner is None or is_ancestor(db, p["child_id"], partner):
            partner = _new_person(db, c, role, ours[role], ours["father"][1])
        link_parent(db, c, p["child_id"], partner, role, status="provisional", strength=p["strength"],
                    proposal_id=proposal_id)
        placed[role] = partner
    for row in claim_rows(db, proposal_id):
        if not row["sibling"]:  # a sibling's dates are not this person's
            _add_facts(db, c, p["child_id"], row, row["child_rp"], proposal_id)
        for role in ROLES:
            if row[f"{role}_rp"] and role in placed:
                _add_facts(db, c, placed[role], row, row[f"{role}_rp"], proposal_id)
    c.update("proposal", proposal_id, placed=1)


def record_facts(rp: Any, row: Any) -> list[tuple[str, str, str, str]]:
    """What a record says about one person it names, as kind, date, place and detail."""
    birth = on_page(rp, "birth_date")
    if not birth and rp["age"]:
        low, high, _ = birth_years(rp, row["record_date"])
        birth = f"abt {high}" if low else ""
    facts = [("birth", birth, rp["birth_place"], ""), ("death", on_page(rp, "death_date"), rp["death_place"], ""),
             ("occupation", row["record_date"] if rp["occupation"] else "", "", rp["occupation"])]
    if rp["residence"] or row["record_type"] == "census":
        facts.append(("residence", row["record_date"], rp["residence"] or row["record_place"], ""))
    return [f for f in facts if any(f[1:])]


def detail_facts(db: Database, rp_id: int, record_date: str, record_type: str) -> list[tuple[str, str, str, str]]:
    """The other details a record gives about someone, where they are a kind of fact. Only what its words bear out."""
    facts = []
    for d in db.all("SELECT * FROM record_detail WHERE record_person_id = ? AND quote_ok = 1 ORDER BY id", rp_id):
        if fact := as_fact(d, record_date, record_type):
            facts.append(fact)
    return facts


# What a form has where something did not happen or nobody knew, such as "No" beside "Veteran".
_DENIED = re.compile(r"(no|n|none|nil|n/?a|unknown|no[,;:(].*|no (military )?(service|record)|never served"
                     r"|did not serve|(is |was )?not? (a )?veteran"
                     r"|not (stated|given|known|recorded|reported|applicable))\W*", re.I)
_AGREED = re.compile(r"(yes|y)\W*", re.I)
# How a census marks someone who has not become a citizen, or who was one from birth.
_NO_CITIZEN = re.compile(r"(al(ien)?|pa(pers)?|(has |having )?first papers|not naturali[sz]ed|native([ -]born)?"
                         r"|am\.? ?cit|american citizen born abroad)\W*", re.I)
LOOKED_BACK_ON = ("military", "immigration", "naturalization", "divorce")  # what other records often only mention
EARLIEST = 1500


def _as_date(value: str) -> bool:
    """Whether a detail is nothing but a date, such as the 1925 beside "Immigration year"."""
    try:
        found = parse_date(value)
    except ValueError:
        return False
    first = found.start_year or found.end_year
    return bool(first and first >= EARLIEST)


def known_by(record_date: str) -> str:
    """The time before which something had happened that a record of this date looks back on."""
    if day(record_date):
        return f"bef {record_date}"
    last = years(record_date)[1]
    return f"bef {last + 1}" if last else ""


def as_fact(d: Any, record_date: str, record_type: str) -> tuple[str, str, str, str] | None:
    """A detail as kind, date, place and detail of a fact, or None if it is not one.

    A "No" says that something did not happen, so it is no fact about when or where it did. A "Yes" tells nothing
    without what was asked, so that is given instead. The date is the one the record gives for the event, or else
    "before" the record, unless that is from the event itself.
    """
    citizen = d["type"] == "naturalization" and fold(d["value"]) == "na"  # naturalized, and not "not applicable"
    if d["type"] not in FACTS or _DENIED.fullmatch(d["value"].strip()) and not citizen:
        return None
    date, place, value = d["date"], d["place"], d["value"]
    if _AGREED.fullmatch(value.strip()):
        value = f"{d['label']}: yes" if d["label"] else ""
    if d["type"] == "naturalization" and _NO_CITIZEN.fullmatch(value.strip()):
        return None
    if not date and d["type"] not in ("residence", "occupation") and _as_date(value):
        date, value = value.strip(), ""
    if d["type"] == "residence" and not place:
        place, value = value, ""
    if d["type"] == "occupation":
        date, value = date or record_date, value or d["label"]
    elif d["type"] == "residence" and value == place:
        value = ""
    elif d["type"] not in ("residence", "occupation") and value in (date, place):
        value = ""
    if not date and (place or value) and d["type"] in LOOKED_BACK_ON and record_type != d["type"]:
        date = known_by(record_date)
    return (d["type"], date, place, value) if date or place or value else None


def _add_facts(db: Database, c: Change, person_id: int, row: Any, rp_id: int, proposal_id: int) -> None:
    rp = db.one("SELECT * FROM record_person WHERE id = ?", rp_id)
    have = {(f["type"], fold(f["date"]), fold(f["place"]), fold(f["value"]))
            for f in db.all("SELECT * FROM fact WHERE person_id = ?", person_id)}
    added = False
    for kind, date, place, value in record_facts(rp, row) + detail_facts(
            db, rp_id, row["record_date"], row["record_type"]):
        if (kind, fold(date), fold(place), fold(value)) in have:
            continue
        c.insert("fact", person_id=person_id, type=kind, date=date, place=place, value=value,
                 source=row["title"], status="provisional", record_person_id=rp_id, proposal_id=proposal_id)
        have.add((kind, fold(date), fold(place), fold(value)))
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


def _let_go(db: Database, c: Change, p: Any, role: str) -> None:
    """Take out what a claim added about one of its two parents."""
    link = parents(db, p["child_id"]).get(role)
    if link is None or link["proposal_id"] != p["id"]:
        return
    for fact in db.all("SELECT id FROM fact WHERE proposal_id = ? AND person_id = ? AND status = 'provisional'",
                       p["id"], link["parent_id"]):
        c.delete("fact", fact["id"])
    if link["status"] == "provisional":
        c.delete("parent_link", link["id"])
        _prune(db, c, link["parent_id"])
    else:
        c.update("parent_link", link["id"], proposal_id=None, strength="")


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
        child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
        raise DecisionError(f"First decide whether {full(child['given'], child['surname'])} is a parent of "
                            f"{full(below['given'], below['surname'])}. This link builds on that one.")
    fixed = {k: v.strip() for k, v in (corrections or {}).items() if k in p.keys() and re.match("father_|mother_", k)}
    if not any((fixed.get(f"{r}_given", p[f"{r}_given"])) for r in ROLES):
        raise DecisionError("Give at least one parent a first name.")
    # A parent whose first name was cleared is not approved, whatever is left of the surname.
    cleared = [r for r in ROLES if p[f"{r}_given"] and fixed.get(f"{r}_given") == ""]
    fixed |= {f"{r}_{k}": "" for r in cleared for k in ("given", "surname")}
    changed = {k: v for k, v in fixed.items() if v != p[k]}
    child = db.need("SELECT * FROM person WHERE id = ?", p["child_id"])
    who = full(child["given"], child["surname"])
    with db.change("you", "approve", "", person_id=p["child_id"], proposal_id=proposal_id) as c:
        if changed:
            c.update("proposal", proposal_id, **changed)
        for role in cleared:
            _let_go(db, c, p, role)
        p = db.need("SELECT * FROM proposal WHERE id = ?", proposal_id)
        ours = names(p)
        for role, link in parents(db, p["child_id"]).items():
            if not ours[role][0]:
                continue
            current = db.need("SELECT * FROM person WHERE id = ?", link["parent_id"])
            theirs = (current["given"], current["surname"])
            if (surname := _maiden(role, ours, theirs)) and agrees((ours[role][0], ""), (theirs[0], "")) is not False:
                c.update("person", current["id"], surname=surname)  # the one thing missing from a parent you entered
                theirs = theirs[0], surname
            if link["proposal_id"] == proposal_id:
                # Someone other lines rely on keeps their name unless you typed a new one.
                renamed = current["status"] == "provisional" or any(k.startswith(role) for k in changed)
                if link["status"] == "provisional" and theirs != ours[role] and renamed:
                    c.update("person", current["id"], given=ours[role][0], surname=ours[role][1])
                continue
            father = ours["father"][1]
            ok = agrees(parent_name(father, *ours[role]), parent_name(father, *theirs)) if role == "mother" \
                else agrees(ours[role], theirs)
            if ok is False:
                if not replace:
                    raise DecisionError(f"The tree already has {full(*theirs)} as the {role}. "
                                        "Approve with “replace” to change it, or reject this.")
                c.delete("parent_link", link["id"])
                _prune(db, c, link["parent_id"])
            elif link["status"] == "provisional" and link["proposal_id"] is not None:
                # Another open claim suggested the same parent. They are this one's now, and stay when that goes.
                c.update("parent_link", link["id"], proposal_id=proposal_id)
                if current["status"] == "provisional" and any(k.startswith(role) for k in changed):
                    c.update("person", current["id"], given=ours[role][0], surname=ours[role][1])
        # Your approval settles any rival; the strength still reflects the evidence itself. Rivals go first, because
        # what they added would keep the same facts from being added for this claim.
        for rival in db.all("SELECT * FROM proposal WHERE child_id = ? AND id != ? AND status IN "
                            "('pending', 'approved')", p["child_id"], proposal_id):
            if not _compatible(rival, ours):
                _remove_from_tree(db, c, rival["id"])
                c.update("proposal", rival["id"], status="denied", placed=0, decided_at=now())
        _place(db, c, proposal_id)
        strengths = by_role(claim_rows(db, proposal_id), [])
        strength = _weakest(strengths)
        for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ?", proposal_id):
            c.update("parent_link", link["id"], status="confirmed",
                     strength=strengths.get(link["role"], "possible"))
            c.update("person", link["parent_id"], status="confirmed")
        for fact in db.all("SELECT id FROM fact WHERE proposal_id = ? AND status = 'provisional'", proposal_id):
            c.update("fact", fact["id"], status="confirmed")
        c.update("proposal", proposal_id, status="approved", decided_at=now(), strength=strength, conflicts="[]")
        # More is known of them now, so records once too vague or ruled out are looked at again.
        c.conn.execute("DELETE FROM comparison WHERE person_id = ? AND outcome IN ('weak', 'different')",
                       (p["child_id"],))
        note = " (names corrected)" if changed else ""
        c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                       (f"Approved {named(p)} as parents of {who}{note}", c.event_id))


def split(db: Database, proposal_id: int) -> dict[str, int]:
    """Make two claims of one, so that the user can decide on each parent. Returns the claim about each."""
    p = _pending(db, proposal_id)
    if not all(p[f"{r}_given"] for r in ROLES):
        return {r: proposal_id for r in ROLES if p[f"{r}_given"]}
    rows, ruling = claim_rows(db, proposal_id), standing_ruling(db, p)
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    with db.change("you", "split", f"Took {named(p)} apart, as the parents of "
                   f"{full(child['given'], child['surname'])}, to decide on each", person_id=p["child_id"],
                   proposal_id=proposal_id) as c:
        link = parents(db, p["child_id"]).get("mother")
        mine = link is not None and link["proposal_id"] == proposal_id
        other = c.insert("proposal", child_id=p["child_id"], strength=p["strength"], created_at=now(), note=p["note"],
                         mother_given=p["mother_given"], mother_surname=p["mother_surname"],
                         placed=int(bool(mine and p["placed"])))
        for r in rows:
            kept = {k: v for k, v in dict(db.need("SELECT * FROM evidence WHERE id = ?", r["id"])).items() if k != "id"}
            if r["mother_rp"]:
                c.insert("evidence", **{**kept, "proposal_id": other, "father_rp": None,
                                        "stated": int(r["mother_stated"] or 0)})
            if r["father_rp"]:
                c.update("evidence", r["id"], mother_rp=None, stated=int(r["father_stated"] or 0))
            else:
                c.delete("evidence", r["id"])
        c.update("proposal", proposal_id, mother_given="", mother_surname="")
        if mine and link is not None:
            c.update("parent_link", link["id"], proposal_id=other)
            for f in db.all("SELECT id FROM fact WHERE proposal_id = ? AND person_id = ?", proposal_id,
                            link["parent_id"]):
                c.update("fact", f["id"], proposal_id=other)
        halves = {"father": proposal_id, "mother": other}
        for pid in halves.values():
            if ruling and ruling["verdict"] == "justified":  # what supports both supports each
                half = db.need("SELECT * FROM proposal WHERE id = ?", pid)
                c.insert("ruling", **{**{k: v for k, v in dict(ruling).items() if k != "id"}, "proposal_id": pid,
                                      "docket": _docket(db, half, claim_rows(db, pid)), "leads": "[]"})
        for pid in halves.values():
            refresh(db, c, pid)
    return halves


def about(db: Database, proposal_id: int, role: str) -> int:
    """The claim to decide on: the one given, or the part of it about one parent."""
    if not role:
        return proposal_id
    found = split(db, proposal_id).get(role)
    if found is None:
        raise DecisionError(f"This names no {role}.")
    return found


def put_off(db: Database, proposal_id: int) -> None:
    """Leave a claim undecided and out of the lists until its testimony changes. The search for more goes on."""
    p = _pending(db, proposal_id)
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    with db.change("you", "later", f"Not sure yet about {named(p)} as parents of "
                   f"{full(child['given'], child['surname'])}", person_id=p["child_id"], proposal_id=proposal_id) as c:
        c.update("proposal", proposal_id, put_off=_docket(db, p, claim_rows(db, proposal_id)))


def read_afresh(db: Database, c: Change, artifact_id: int) -> None:
    """Drop what was read in a record, with what rests on it, and have it read again."""
    for r in db.all("SELECT id FROM reading WHERE artifact_id = ?", artifact_id):
        withdraw_reading(db, c, r["id"])
        c.conn.execute("DELETE FROM reading WHERE id = ?", (r["id"],))
    c.conn.execute("UPDATE artifact SET status = 'new', pages_read = 0, attempts = 0, error = '' WHERE id = ?",
                   (artifact_id,))


def misread(db: Database, proposal_id: int, reason: str = "") -> None:
    """Have the records behind a claim read again, because what was read is wrong. The parents are not held against."""
    p = _pending(db, proposal_id)
    rows = claim_rows(db, proposal_id)
    if closed := [r["title"] for r in rows if not r["ai_allowed"]]:
        raise DecisionError(f"No model may read {closed[0]}. Open the record and correct what it says instead.")
    with db.change("you", "artifact", f"Asked for the records that name {named(p)} to be read again, because they were "
                   "misread" + (f": {reason.strip()}" if reason.strip() else ""), person_id=p["child_id"]) as c:
        for doc_id in dict.fromkeys(r["doc_id"] for r in rows):
            read_afresh(db, c, doc_id)


def deny(db: Database, proposal_id: int, reason: str = "", code: str = "") -> None:
    p = _pending(db, proposal_id)
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    message = f"Rejected {named(p)} as parents of {full(child['given'], child['surname'])}"
    with db.change("you", "deny", message + (f": {reason.strip()}" if reason.strip() else ""),
                   person_id=p["child_id"], proposal_id=proposal_id) as c:
        _remove_from_tree(db, c, proposal_id)
        c.update("proposal", proposal_id, status="denied", placed=0, decided_at=now(), note=reason.strip(),
                 reason=code)
        for other in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", p["child_id"]):
            refresh(db, c, other["id"])


def _pending(db: Database, proposal_id: int) -> Any:
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None:
        raise DecisionError("This suggestion no longer exists.")
    if p["status"] != "pending":
        raise DecisionError(f"This was already {p['status']}.")
    return p


def remove_link(db: Database, c: Change, link: Any) -> None:
    """Take a settled parent out of the tree. The claim it came from counts as denied once nothing of it is left."""
    if link["status"] == "provisional":
        raise DecisionError("This parent is only suggested. Reject it on the question instead.")
    c.delete("parent_link", link["id"])
    if link["proposal_id"] and not db.one("SELECT 1 FROM parent_link WHERE proposal_id = ?", link["proposal_id"]):
        c.update("proposal", link["proposal_id"], status="denied", placed=0, decided_at=now())
    for p in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", link["child_id"]):
        refresh(db, c, p["id"])


def withdraw_reading(db: Database, c: Change, reading_id: int) -> None:
    """Remove a reading's evidence before it is corrected or deleted. It is compared again afterwards."""
    for e in db.all("SELECT * FROM evidence WHERE reading_id = ?", reading_id):
        c.delete("evidence", e["id"])
        refresh(db, c, e["proposal_id"])


def siblings_changed(db: Database, child_id: int, siblings: set[str]) -> None:
    """Drop testimony about anyone no longer known as a sibling, and give silent records another hearing."""
    gone = [e for e in db.all("SELECT e.*, p.child_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id WHERE "
                              "p.child_id = ? AND e.sibling != '' AND p.status IN ('pending', 'approved')", child_id)
            if e["sibling"] not in siblings]
    if gone:
        who = db.need("SELECT given, surname FROM person WHERE id = ?", child_id)
        lost = " and ".join(dict.fromkeys(e["sibling"] for e in gone))
        with db.change("agent", "evidence", f"Set aside a record about {lost}, who is no longer known as a sibling of "
                                            f"{full(who['given'], who['surname'])}", person_id=child_id) as c:
            for e in gone:
                c.delete("evidence", e["id"])
                c.conn.execute("DELETE FROM comparison WHERE reading_id = ? AND person_id = ?",
                               (e["reading_id"], child_id))
                refresh(db, c, e["proposal_id"])
    with db.tx() as conn:
        conn.execute("DELETE FROM comparison WHERE person_id = ? AND outcome IN ('silent', 'unnamed')", (child_id,))


def details(db: Database, proposal_id: int) -> dict[str, Any]:
    """Everything the Cases screen shows for one claim."""
    p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
    if p is None:
        raise DecisionError("This suggestion no longer exists.")
    child = db.need("SELECT * FROM person WHERE id = ?", p["child_id"])
    items = []
    for r in claim_rows(db, proposal_id):
        def quote(rp_id: int | None, child_rp: int = r["child_rp"]) -> dict[str, Any] | None:
            if not rp_id:
                return None
            rp = dict(db.need("SELECT * FROM record_person WHERE id = ?", rp_id))
            relation = db.one("SELECT quote, stated FROM record_relation WHERE type = 'parent_of' AND a_id = ? "
                              "AND b_id = ?", rp_id, child_rp)
            return {**rp, "flags": json.loads(rp["flags"]), "relation": relation["quote"] if relation else ""}
        reading = db.need("SELECT * FROM reading WHERE id = ?", r["reading_id"])
        doc = db.need("SELECT * FROM artifact WHERE id = ?", r["doc_id"])
        items.append({"id": r["id"], "stated": bool(r["stated"]), "supports": json.loads(r["supports"]),
                      "against": json.loads(r["against"]), "verdict": r["verdict"], "opinion": r["opinion"],
                      "sibling": r["sibling"],
                      "interrogation": json.loads(r["interrogation"]),
                      "reading": dict(reading), "artifact": dict(doc), "child": quote(r["child_rp"]),
                      "father": quote(r["father_rp"]), "mother": quote(r["mother_rp"])})
    rivals = [o["detail"] for o in db.all(
        "SELECT c.detail FROM comparison c WHERE c.person_id = ? AND c.outcome = 'different' AND c.detail != '' "
        "LIMIT 10", p["child_id"])]
    replaces = [x for x in json.loads(p["conflicts"]) if x.startswith("The tree already has")]
    rows = claim_rows(db, proposal_id)
    standing = standing_ruling(db, p, rows)
    appeals = db.all("SELECT * FROM appeal WHERE proposal_id = ? ORDER BY id DESC", proposal_id)
    heard = {a["ruling_id"]: a["grounds"] for a in appeals if a["status"] == "heard"}
    rulings = [{**dict(x), "on_appeal": x["id"] in heard, "grounds": heard.get(x["id"], ""),
                "deductive": json.loads(x["deductive"]), "inductive": json.loads(x["inductive"]),
                "leads": fitting.named(db, known(db, p["child_id"]), json.loads(x["leads"]), names(p)),
                "second": json.loads(x["second"] or "null"),
                "standing": bool(standing and standing["id"] == x["id"])}
               for x in db.all("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC", proposal_id)]
    shared = [full(x["given"], x["surname"]) for x in db.all(
        "SELECT DISTINCT q.given, q.surname FROM parent_link l JOIN parent_link o ON o.parent_id = l.parent_id "
        "AND o.child_id != l.child_id JOIN person q ON q.id = o.child_id WHERE l.proposal_id = ? AND l.child_id = ?",
        proposal_id, p["child_id"])]
    return {**dict(p), "conflicts": json.loads(p["conflicts"]), "child": dict(child), "evidence": items,
            "rulings": rulings, "names": named(p), "shared": shared,
            "reasoning": court.reasoning(rows, json.loads(p["conflicts"]), named(p),
                                         full(child["given"], child["surname"])),
            "appeal": dict(appeals[0]) if appeals and appeals[0]["status"] in ("open", "dismissed") else None,
            "cannot_appeal": cannot_appeal(db, p), "ruled_out": rivals, "replaces": bool(replaces)}


__all__ = ["DecisionError", "add", "appeal", "approve", "deny", "details", "evidence_for", "withdraw_reading"]
