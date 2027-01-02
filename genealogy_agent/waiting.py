"""Everything that waits for your decision, each told the same way: one sentence, how sure it is, and what is new.

Nothing here is an opinion of a model. The sentence, the label and the comparison are worked out from the records, the
agent's answer and the tree, so that the lists, the page for one decision and approving several at once all agree.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from . import advice, proposals, questions, relatives, reopen, tree
from .conflicts import Conflict, dates_differ, places_differ
from .court import BY_RULES
from .dates import years
from .db import Database
from .deductions import FILLS, Conclusion
from .names import fold, full, same_name, same_surname, split_full
from .review import Review

MATTERS = ("Different", "New", "More detail")  # what the page opens with. The rest is folded.
FAR = 999  # steps from the starting person, for someone nothing ties to them

CLASH = {"facts": "Sources disagree", "order": "Dates out of order", "family": "Ages do not fit",
         "claims": "Different parents", "related": "Relationships clash", "role": "Relationships clash",
         "rejected": "You rejected this", "living": "Living or not", "never": "Not what you entered",
         "status": "Marriages do not fit", "homes": "Two homes at once"}
SAID = {"birth": "was born", "death": "died", "residence": "lived", "divorce": "was divorced", "military": "served",
        "immigration": "arrived", "naturalization": "became a citizen", "baptism": "was baptized",
        "burial": "was buried"}
RELATIVE = {"sibling_of": ("a brother", "a sister", "a brother or sister"),
            "half_sibling_of": ("a half-brother", "a half-sister", "a half-brother or half-sister"),
            "spouse_of": ("the husband", "the wife", "the husband or wife"),
            "child_of": ("a son", "a daughter", "a child")}


@dataclass
class Item:
    """One decision. ``quick`` ones may be made from a list, because the agent is sure and nothing disagrees."""

    page: str  # which Review page it is on: cases, conflicts, deductions or leads
    kind: str
    key: str
    person_id: int  # whom it is about, and under whom it is grouped
    title: str
    summary: str
    level: str = ""
    why: str = ""
    quick: bool = False
    parts: list[tuple[str, str]] = field(default_factory=list)  # the summary under headings, where it has several
    distance: int = FAR
    lines: list[dict[str, Any]] = field(default_factory=list)
    more: dict[str, Any] = field(default_factory=dict)  # what the page needs to show and decide it

    @property
    def told(self) -> dict[str, Any]:
        found = {k: v for k, v in vars(self).items() if k != "more"}
        return {**found, **self.more}


def key(*parts: Any) -> str:
    """A full ID for something that has none of its own, made from the full IDs it is about."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:20]


# Comparing the tree with a record -------------------------------------------------------


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", fold(text)).split())


def compared(kind: str, ours: str, theirs: str) -> str:
    """How one detail of the tree and of a record go together. ``kind`` is date, place or name."""
    if not theirs:
        return "Not stated"
    if not ours:
        return "New"
    a, b = _plain(ours), _plain(theirs)
    if kind == "date":
        a, b = (re.sub(r"\b([a-z]{3})[a-z]+", r"\1", x) for x in (a, b))
        if a == b:
            return "Same"
        if dates_differ(ours, theirs):
            x, y = years(ours)[0], years(theirs)[0]
            return "Close" if x and y and abs(x - y) <= 2 and not (_exact(ours) and _exact(theirs)) else "Different"
        return "More detail" if _exact(theirs) and not _exact(ours) else "Fits"
    if a == b or f" {b} " in f" {a} ":
        return "Same"
    if f" {a} " in f" {b} ":
        return "More detail"
    if kind == "place":
        return "Different" if places_differ(ours, theirs) else "Fits"
    return "Fits" if same_name(split_full(ours), split_full(theirs)) else "Different"


def _exact(date: str) -> bool:
    """Whether a date names a day, or at least a month."""
    return bool(re.search(r"\b[a-z]{3,}\b", re.sub(r"\b(abt|about|bef|before|aft|after|bet|between|and|cal|est|circa|"
                                                  r"from|to|by)\b", "", date.lower())))


def _line(label: str, kind: str, ours: str, found: list[str]) -> dict[str, Any] | None:
    found = list({_plain(x): x for x in found if x}.values())
    if not ours and not found:
        return None
    rank = ("Different", "More detail", "New", "Close", "Fits", "Same", "Not stated")
    says = min((compared(kind, ours, x) for x in found or [""]), key=rank.index)
    return {"label": label, "tree": ours, "record": found, "says": says, "matters": says in MATTERS}


def claim_lines(db: Database, p: dict[str, Any]) -> list[dict[str, Any]]:
    """The child and both parents, as the tree has them and as the records of a claim name them."""
    child = p["child_id"]
    held = db.all("SELECT * FROM fact WHERE person_id = ? AND status != 'provisional' AND set_aside = 0 ORDER BY id",
                  child)
    links = {role: k for role, k in tree.parents(db, child).items() if k["status"] != "provisional"}
    own = [e["child"] for e in p["evidence"] if not e["sibling"] and e["child"]]

    def fact(kind: str, part: str) -> str:
        return next((f[part] for f in held if f["type"] == kind and f[part]), "")

    def parent(role: str) -> str:
        return _name(db, links[role]["parent_id"]) if role in links else ""

    found = [_line("Name", "name", full(p["child"]["given"], p["child"]["surname"]), [_full(x) for x in own])]
    for kind, label in (("birth", "Born"), ("death", "Died")):
        found += [_line(label, "date", fact(kind, "date"), [x[f"{kind}_date"] for x in own]),
                  _line(f"{label} at", "place", fact(kind, "place"), [x[f"{kind}_place"] for x in own])]
    for role in ("father", "mother"):
        ours, theirs = parent(role), [_full(e[role]) for e in p["evidence"] if e[role]]
        line = _line(role.capitalize(), "name", ours, theirs)
        if line and line["says"] == "Different" and all(proposals.agrees(split_full(ours), split_full(x)) is not False
                                                        for x in theirs):
            line.update(says="Fits", matters=False)
        found.append(line)
    return [x for x in found if x]


def _full(rp: Any) -> str:
    return f"{rp['given']} {rp['surname']}".strip()


def _name(db: Database, person_id: int) -> str:
    p = db.one("SELECT given, surname FROM person WHERE id = ?", person_id)
    return full(p["given"], p["surname"]) if p else "someone"


# In words -------------------------------------------------------------------------------


def listed(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}" if parts else ""


def record_name(kind: str, date: str, title: str) -> str:
    """What to call a record in a sentence, such as "The 1950 census"."""
    if not kind or kind == "other":
        return f"“{title}”"
    year = years(date)[0]
    plain = {"census": "census", "obituary": "obituary", "bible": "family Bible", "family tree": "family tree",
             "letter": "letter", "newspaper": "newspaper"}.get(kind, f"{kind} record")
    return f"The {f'{year} ' if year else ''}{plain}"


def spoken(date: str) -> str:
    """A date as it reads in a sentence: "in 1842", "on 12 Mar 1842" or "about 1842"."""
    words = {"abt": "about", "bef": "before", "aft": "after", "bet": "between", "est": "about", "cal": "about"}
    first, _, rest = date.partition(" ")
    if first.lower().rstrip(".") in words and rest:
        return f"{words[first.lower().rstrip('.')]} {rest}"
    if re.match(r"\d{1,2} [A-Za-z]", date):
        return f"on {date}"
    return f"in {date}" if re.match(r"(\d{4}|[A-Z][A-Za-z]{2,} \d{4})$", date) else date


FITS = (("Birth year fits", "birth year"), ("Year of death fits", "year of death"), ("The place fits", "place"),
        ("It also names a spouse", "husband or wife"), ("It also names a child", "child"))


LINKED = "You said this record is about them."


def matching(supports: list[str]) -> str:
    """What the record and the tree have in common, which is why it is thought to be about this person."""
    if LINKED in supports:
        return LINKED
    fits = ["name", *(word for start, word in FITS if any(s.startswith(start) for s in supports))]
    return f"The {listed(fits)} match." if len(fits) > 1 else "Only the name matches."


def in_parts(record: str, supports: list[str], against: list[str]) -> tuple[str, list[tuple[str, str]]]:
    """What the record says, apart from how it compares with the tree: in one text, and under headings."""
    fits = matching(supports)
    parts = [("The record says", record),
             ("Whose record it is" if fits == LINKED else "Checked against your tree", fits),
             *(("What speaks against it", x) for x in against[:1])]
    beside = fits if fits == LINKED else f"Checked against your tree: {fits[0].lower()}{fits[1:]}"
    return " ".join([record, beside, *(f"Against it: {x}" for x in against[:1])]), parts


def _others(n: int) -> str:
    return "" if n < 1 else "One other record agrees." if n == 1 else f"{n} other records agree."


# How sure it is -------------------------------------------------------------------------


def sureness(verdict: str, strength: str, records: int, against: str, secondhand: bool,
             by_rules: bool = False) -> tuple[str, str]:
    """The label and the reason in a few words. ``against`` says what disagrees, if anything does."""
    if against:
        return "disagrees", against
    if secondhand:
        return "weak", "Secondhand only"
    if verdict == "not justified":
        return "weak", "The agent doubts it"
    if by_rules and strength != "possible":
        return "likely", "No model has weighed it"
    if verdict == "insufficient":
        return "weak", "Not enough proof yet"
    if verdict and strength == "proven":
        return "strong", f"{records} records agree" if records > 1 else "One clear record"
    if strength in ("proven", "probable"):
        return "likely", "Not fully proven" if verdict else "Not weighed yet"
    return "weak", "Little to go on"


def _short(text: str) -> str:
    """The reason in a few words, from a longer remark such as "Birth year is 4 years off: ..."."""
    if text.startswith("The tree already has"):
        return "The tree has other parents"
    if text.startswith("Other evidence"):
        return "Records name other parents"
    start, colon, _ = text.partition(":")
    return start if colon and len(start) < 40 else "Not what you entered"


# The four kinds -------------------------------------------------------------------------


class Waiting:
    def __init__(self, db: Database, review: Review, *, check_known: bool = False) -> None:
        self.db, self.review, self.check = db, review, check_known
        self.steps = review.steps()
        self.uids = {r["id"]: r["uid"] for r in db.all("SELECT id, uid FROM person")}

    def _item(self, page: str, kind: str, item_key: str, person: int, title: str, summary: str, **more: Any) -> Item:
        return Item(page, kind, item_key, person, title, summary, distance=self.steps.get(person, FAR), **more)

    def claims(self, here: set[int] | None) -> list[Item]:
        """Suggested parents, and approved ones that something new speaks against."""
        found = []
        for p in self.db.all("SELECT * FROM proposal WHERE status = 'pending' ORDER BY id"):
            if (here is None or p["child_id"] in here) and not proposals.moot(self.db, p, self.check):
                found.append(self._claim(p["id"]))
        asked = {x.person_id for x in found}
        for d in self.db.all("SELECT p.id, p.child_id FROM doubt d JOIN proposal p ON p.id = d.proposal_id "
                             "WHERE d.status = 'open' AND p.status = 'approved' ORDER BY d.id"):
            if (here is None or d["child_id"] in here) and d["child_id"] not in asked:
                found.append(self._claim(d["id"], doubted=True))
        return found

    def _claim(self, proposal_id: int, doubted: bool = False) -> Item:
        p = proposals.details(self.db, proposal_id)
        child, name = p["child_id"], full(p["child"]["given"], p["child"]["surname"])
        couple = " and " in p["names"]
        asks = f"Were {p['names']} the parents of {name}?" if couple else f"Was {p['names']} a parent of {name}?"
        more = {"claim": proposal_id, "href": f"#/case/{self.uids[child]}"}
        if doubted:
            reasons = (reopen.standing(self.db, proposal_id) or {"reasons": []})["reasons"]
            return self._item("cases", "doubt", key("doubt", self.uids[child], proposal_id), child, asks,
                              " ".join(["You approved this, but new records speak against it.", *reasons[:1]]),
                              level="disagrees", why="New records disagree", lines=claim_lines(self.db, p), more=more)
        lines = claim_lines(self.db, p)
        ruling = next((r for r in p["rulings"] if r["standing"]), None)
        # The record that says most speaks first: their own before a sibling's, and firsthand before secondhand.
        told = sorted(p["evidence"], key=lambda e: (e["artifact"]["kind"] == "clue", bool(e["sibling"]),
                                                    -bool(e["father"]) - bool(e["mother"]), len(e["against"])))
        against = [_short(x) for x in p["conflicts"]] + [_short(x) for e in told for x in e["against"]] + [
            f"{x['label']} differs" for x in lines if x["says"] == "Different"]
        level, why = sureness(ruling["verdict"] if ruling else "", p["strength"], len(told),
                              next(iter(against), ""), all(e["artifact"]["kind"] == "clue" for e in told),
                              bool(ruling and ruling["judge"] == BY_RULES))
        p["on_appeal"] = bool(p["appeal"] and p["appeal"]["status"] == "open")
        summary, parts = self._names_parents(told, name)
        flagged = any(x and x["flags"] for e in told for x in (e["child"], e["father"], e["mother"]))
        return self._item(
            "cases", "parents", key("parents", self.uids[child], proposal_id), child, asks,
            summary, level=level, why=why, parts=parts, lines=lines, more=more,
            # Someone who is only suggested must be decided first, because this builds on them.
            quick=level == "strong" and not flagged and not p["on_appeal"] and p["child"]["status"] != "provisional")

    @staticmethod
    def _names_parents(told: list[dict[str, Any]], name: str) -> tuple[str, list[tuple[str, str]]]:
        if not told:
            return "No record names these parents any more.", []
        e = told[0]
        said = listed([f"{_full(e[role])} as the {role}" for role in ("father", "mother") if e[role]])
        r = e["reading"]
        whose = f" of a sibling, {e['sibling']}," if e["sibling"] else ""
        first = f"{record_name(r['record_type'], r['record_date'], e['artifact']['title'])}{whose} names {said}."
        return in_parts(" ".join(x for x in (first, _others(len(told) - 1)) if x), e["supports"], e["against"])

    def answers(self, asked: dict[int, list[questions.Question]]) -> list[Item]:
        """What records say in answer to the other questions, one decision for each answer."""
        found = []
        waiting = {pid: [q for q in qs if q.status == "decide"] for pid, qs in asked.items()}
        ids = {a.id for qs in waiting.values() for q in qs if q.kind in questions.PEOPLE for a in q.answers}
        alike = relatives.alike(self.db, ids) if ids else {}
        for pid, qs in waiting.items():
            found += [self._answer(pid, q, a, alike.get(a.id, [])) for q in qs for a in q.answers]
        return found

    def _answer(self, pid: int, q: questions.Question, a: questions.Answer, alike: list[int]) -> Item:
        name, first = _name(self.db, pid), a.findings[0]
        told = record_name(first.record_type, first.record_date, first.title)
        person = None
        if q.kind in questions.PEOPLE:
            person = named_as(self.db, q, a)
            word = RELATIVE[first.relation][{"M": 0, "F": 1}.get(person["sex"], 2)]
            who = full(*first.name)
            title = f"Was {who} {word} of {name}?"
            lead = f"{told} names {who} as {word} of {name}."
            lines = [_line("Name", "name", "", [first.text.split(", born ")[0]]),
                     _line("Born", "date", "", [person["birth_date"]]),
                     _line("Born at", "place", "", [person["birth_place"]]),
                     _line("Died", "date", "", [person["death_date"]]),
                     _line("Died at", "place", "", [person["death_place"]])]
        else:
            title, lead, lines = self._dated(q, first, a, name, told)
        records = [f for f in a.findings if not f.hearsay]
        against = [f"The tree has {x[0].lower()}{x[1:]}" for x in a.differs]
        if q.kind in questions.ONCE and len(q.answers) > 1:
            against.append("Records disagree")
        against += [_short(x) for f in a.findings for x in f.against]
        level, why = sureness(a.verdict, a.strength, len(records), next(iter(against), ""), not records)
        if not against and alike:
            why = "Someone like this is in the tree"
        summary, parts = in_parts(" ".join(x for x in (lead, first.note, _others(len(a.findings) - 1)) if x),
                                  first.supports, first.against)
        return self._item(
            "cases", "answer", key("answer", self.uids[pid], q.kind, a.id), pid, title,
            summary, parts=parts, level=level, why=why, quick=level == "strong" and not alike,
            lines=[x for x in lines if x],
            more={"question": q.kind, "answer": a.id, "href": f"#/case/{self.uids[pid]}/{q.kind}"})

    def _dated(self, q: questions.Question, f: questions.Finding, a: questions.Answer, name: str,
               told: str) -> tuple[str, str, list[Any]]:
        said = SAID.get(q.kind)
        details = ", ".join(x for x in (f.date, f.value, f.place) if x)
        if said:
            place = f"{'in ' if q.kind != 'burial' else 'at '}{f.place}" if f.place else ""
            when = spoken(f.date)
            tail = " ".join(x for x in (said, *((place, when) if q.kind == "residence" else (when, place))) if x)
            tail += f", recorded as “{f.value}”" if f.value else ""
            asks = {"was": "Was", "died": "Did", "lived": "Did", "served": "Did", "arrived": "Did",
                    "became": "Did"}[said.split()[0]]
            verb = said.split(" ", 1)[1] if asks == "Was" else {"died": "die", "lived": "live", "served": "serve",
                                                                "arrived": "arrive"}.get(said, "become a citizen")
            rest = tail[len(said):]
            title, lead = f"{asks} {name} {verb}{rest}?", f"{told} says {name} {tail}."
        else:
            title, lead = f"{q.title} {a.text}", f"{told} gives this: {a.text}."
        held = [f for f in self.db.all("SELECT * FROM fact WHERE person_id = ? AND type = ? AND set_aside = 0 AND "
                                       "status != 'provisional' ORDER BY id", q.person_id, q.kind)]
        one = q.kind in questions.ONCE  # someone can have several homes, so the ones known are not in dispute
        ours = {k: next((x[k] for x in held if x[k]), "") if one else "" for k in ("date", "place", "value")}
        lines = [_line("Date", "date", ours["date"], [x.date for x in a.findings]),
                 _line("Place", "place", ours["place"], [x.place for x in a.findings]),
                 _line("Detail", "name", ours["value"], [x.value for x in a.findings])]
        if not details or not any(lines):
            lines = [_line("Answer", "name", "", [a.text])]
        return title, lead, lines

    def conflicts(self, trees: str = "active") -> list[Item]:
        return [self._conflict(x) for x in self.review.conflicts(trees)]

    def _conflict(self, x: Conflict) -> Item:
        given = advice.standing(self.db, x) if x.kind in advice.ADVISED else None
        side = next((s for s in x.sides if given and given["side_id"]
                     and (s["kind"], s["id"]) == (given["side_kind"], given["side_id"])), None)
        says = f"The agent thinks “{side['text']}” is likely {x.pick or 'right'}." if side else \
            "The agent is not sure which is right." if given else ""
        return self._item("conflicts", "conflict", x.key, x.people[0], x.title,
                          f"{x.detail.replace(' Choose the one that is right.', '')} {says}".strip(),
                          level="disagrees", why=CLASH[x.kind],
                          more={"people": x.people, "favorite": bool(side), "case": x.case,
                                "href": f"#/case/{self.uids[x.case]}" if x.case and not x.pick else ""})

    def deductions(self, about: str = "start") -> list[Item]:
        disputed = {(s["kind"], s["id"]) for x in self.review.conflicts() for s in x.sides}
        root = tree.root_id(self.db)
        return [self._deduction(x, disputed, root) for x in self.review.deductions(about)]

    def _deduction(self, x: Conclusion, disputed: set[tuple[str, int]], root: int | None) -> Item:
        told = " and ".join(p.text for p in x.premises)
        doubtful = any((s["kind"], s["id"]) in disputed for s in x.sides)
        return self._item(
            "deductions", "relationship", key("relationship", self.uids[x.a], x.type, self.uids[x.b]),
            x.a if x.b == root else x.b, f"{x.text}.", f"{told[0].upper()}{told[1:]}.",
            level="disagrees" if doubtful else "strong",
            why="Rests on something in conflict" if doubtful else "Follows from your tree", quick=not doubtful,
            more={"a": x.a, "type": x.type, "b": x.b, "people": [x.a, x.b], "fills": x.type in FILLS,
                  "premises": [p.text for p in x.premises], "href": ""})

    def lookups(self, here: set[int] | None) -> list[Item]:
        """Searches and pages only you can open."""
        found = []
        for r in self.db.all("SELECT * FROM request WHERE status = 'open' ORDER BY id"):
            if here is None or r["person_id"] in here:
                found.append(self._item("leads", "search", key("search", r["uid"]), r["person_id"], r["title"],
                                        r["why"], more={"request": r["uid"], "source": r["source"]}))
        for x in self.db.all("SELECT * FROM lead WHERE status = 'open' ORDER BY id"):
            if here is None or x["person_id"] in here:
                found.append(self._item("leads", "page", key("page", self.uids[x["person_id"]], x["id"]),
                                        x["person_id"], x["title"], x["detail"] or "",
                                        more={"lead": x["id"], "source": x["source"]}))
        return [x for x in found if x.person_id in self.uids]


def named_as(db: Database, q: questions.Question, a: questions.Answer) -> dict[str, Any]:
    """The person an answer names, as they would go into the tree."""
    rp = dict(db.need("SELECT given, surname, sex, birth_date, birth_place, death_date, death_place FROM "
                      "record_person WHERE id = ?", a.id))
    rp["given"], rp["surname"] = a.findings[0].name
    mine = db.value("SELECT surname FROM person WHERE id = ?", q.person_id)
    if q.kind == "marriage" and rp["sex"] == "F" and same_surname(rp["surname"], mine):
        rp["surname"] = ""  # her married name, which is kept as the one recorded
    return rp
