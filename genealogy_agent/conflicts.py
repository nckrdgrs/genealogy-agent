"""Things in the tree that cannot all be true, put to you to settle.

Nothing is deleted when a fact loses. It is set aside: still listed with its source, but no longer used.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from typing import Any

from . import marital, stated
from .dates import day, parse_date, years
from .db import Change, Database, now
from .deductions import Family, decisions, enter, link_side
from .deductions import key as relationship
from .matching import place_words
from .names import fold, same_surname
from .places import explain
from .proposals import DecisionError, moot, named, remove_link

ONCE = ("birth", "baptism", "death", "burial")  # these happen once, so two different ones cannot both be right
WHILE_ALIVE = ("residence", "immigration", "naturalization", "military", "divorce")
WORDS = {"birth": "Born", "baptism": "Baptized", "death": "Died", "burial": "Buried"}
COUNTRY = {"united states", "united states of america", "usa", "us"}
YOUNGEST, OLDEST, LONGEST = 13, {"father": 85, "mother": 56}, 115
STATES = dict(x.split("=") for x in """al=alabama|ak=alaska|az=arizona|ar=arkansas|ca=california|co=colorado|
ct=connecticut|de=delaware|dc=district of columbia|fl=florida|ga=georgia|hi=hawaii|id=idaho|il=illinois|in=indiana|
ia=iowa|ks=kansas|ky=kentucky|la=louisiana|me=maine|md=maryland|ma=massachusetts|mi=michigan|mn=minnesota|
ms=mississippi|mo=missouri|mt=montana|ne=nebraska|nv=nevada|nh=new hampshire|nj=new jersey|nm=new mexico|ny=new york|
nc=north carolina|nd=north dakota|oh=ohio|ok=oklahoma|or=oregon|pa=pennsylvania|ri=rhode island|sc=south carolina|
sd=south dakota|tn=tennessee|tx=texas|ut=utah|vt=vermont|va=virginia|wa=washington|wv=west virginia|wi=wisconsin|
wy=wyoming""".replace("\n", "").split("|"))


@dataclass
class Conflict:
    kind: str
    title: str
    detail: str
    people: list[int]
    sides: list[dict[str, Any]]
    pick: str = "wrong"  # whether you say which side is right, or which is wrong. Empty when it is settled in a case.
    fact: str = ""  # the kind of fact you may enter instead
    case: int | None = None
    key: str = field(init=False)

    def __post_init__(self) -> None:
        # Made from what the sides say, so a conflict you called fine comes back if any of them changes.
        told = [self.kind, *sorted(self.people), *sorted(f"{s['kind']}{s['id']}{s['text']}" for s in self.sides)]
        self.key = hashlib.sha256(json.dumps(told).encode()).hexdigest()[:20]


# Comparing dates and places -------------------------------------------------------------


def span(text: str) -> tuple[date | None, date | None]:
    """The first and last day a date allows. None on a side that is open."""
    try:
        p = parse_date(text)
        first, last, start, end = p.start, p.end, p.start_year, p.end_year
    except ValueError:
        first = last = None
        start, end = years(text)
    return first or (date(start, 1, 1) if start else None), last or (date(end, 12, 31) if end else None)


def dates_differ(a: str, b: str) -> bool:
    (a1, a2), (b1, b2) = span(a), span(b)
    return bool((a2 and b1 and a2 < b1) or (b2 and a1 and b2 < a1))


def _place(text: str) -> tuple[str, str]:
    """The town and the US state, each empty when the text does not clearly give one."""
    parts = []
    for part in (fold(x) for x in text.split(",")):
        part = STATES.get(part, part)
        if part in STATES.values() or place_words(part):
            parts.append(part)
    state = parts[-1] if parts and parts[-1] in STATES.values() else ""
    if state and len(parts) > 1 or parts and not state:
        town = parts[0]
        return "" if {"county", "co", "parish"} & set(town.split()) else town, state
    return "", state


def places_differ(a: str, b: str, year: int | None = None) -> bool:
    """Only a clear disagreement. A county or a state says nothing against a town within it.

    Nor does what the place was called at the time. ``year`` is when it was said, if known.
    """
    if explain([a], b, year):
        return False
    (town_a, state_a), (town_b, state_b) = _place(a), _place(b)
    if state_a and state_b and state_a != state_b:
        return True
    x, y = place_words(town_a), place_words(town_b)
    if not x or not y or x & y or same_surname(town_a, town_b):
        return False
    everything_a, everything_b = place_words(a), place_words(b)
    return not (everything_a <= everything_b or everything_b <= everything_a)


def _within(place: str) -> set[str]:
    """What a place names besides the state or country it ends with, or nothing if that is all there is."""
    parts = [x for x in (fold(x) for x in place.split(",")) if x and x not in COUNTRY]
    return place_words(", ".join(parts[:-1]))


def far_apart(a: str, b: str) -> bool:
    """Whether two homes are surely in different towns. Two streets of one town, or two parts of a city, are not."""
    return places_differ(a, b) and bool(_within(a) and _within(b)) and not place_words(a) & _within(b) \
        and not _within(a) & place_words(b)


def facts_differ(a: Any, b: Any) -> bool:
    return dates_differ(a["date"], b["date"]) or places_differ(
        a["place"], b["place"], min((y for f in (a, b) if (y := years(f["date"])[0])), default=None))


# Finding them ---------------------------------------------------------------------------


def _fact_side(f: Any, name: str = "") -> dict[str, Any]:
    said = ", ".join(x for x in (f["date"], f["value"], f["place"]) if x) or "no details"
    word = WORDS.get(f["type"], f["type"].capitalize() + ":")
    if f["type"] in stated.KINDS:
        said, word = "", stated.spoken(f["type"])
    return {"kind": "fact", "id": f["id"], "person": f["person_id"], "type": f["type"], "date": f["date"],
            "place": f["place"], "text": f"{name + ': ' if name else ''}{word} {said}".strip(),
            "source": f["source"], "artifact_id": f["artifact_id"], "quote": f["quote"] or "",
            "claimed": f["status"] == "provisional"}


class _Search:
    def __init__(self, db: Database, family: Family, scope: set[int] | None) -> None:
        self.db, self.family = db, family
        self.scope = set(family.people) if scope is None else scope & set(family.people)
        self.facts: dict[int, list[Any]] = defaultdict(list)
        for f in db.all(
            "SELECT f.*, r.artifact_id, rp.quote FROM fact f LEFT JOIN record_person rp ON rp.id = f.record_person_id "
            "LEFT JOIN reading r ON r.id = rp.reading_id WHERE f.set_aside = 0 ORDER BY "
            "CASE f.status WHEN 'confirmed' THEN 0 WHEN 'imported' THEN 1 ELSE 2 END, f.id"
        ):
            self.facts[f["person_id"]].append(f)
        self.marital = marital.found(db)
        self.found: list[Conflict] = []

    def run(self) -> list[Conflict]:
        for person in sorted(self.scope):
            self._facts(person)
            self._life(person)
            self._stated(person)
            self._married(person)
            self._homes(person)
            for link in self.family.parents.get(person, {}).values():
                self._parent(person, link)
        self._recorded()
        self._rejected()
        self._claims()
        return self.found

    def add(self, *args: Any, **more: Any) -> None:
        self.found.append(Conflict(*args, **more))

    def _best(self, person: int, *kinds: str) -> Any:
        """The dated fact the tree goes by, as everywhere else in the app."""
        return next((f for kind in kinds for f in self.facts.get(person, []) if f["type"] == kind
                     and span(f["date"]) != (None, None)), None)

    def _born(self, person: int) -> Any:
        """The birth, or else a baptism as a baby, which comes soon after."""
        late = any(f["type"] == "baptized when older" for f in self.facts.get(person, []))
        return self._best(person, "birth") if late else self._best(person, "birth", "baptism")

    def _facts(self, person: int) -> None:
        for kind in ONCE:
            mine = [f for f in self.facts.get(person, []) if f["type"] == kind]
            pairs = [(a, b) for a, b in combinations(mine, 2) if facts_differ(a, b)]
            if not pairs:
                continue
            odd = {f["id"] for pair in pairs for f in pair}
            when = any(dates_differ(a["date"], b["date"]) for a, b in pairs)
            where = any(places_differ(a["place"], b["place"]) for a, b in pairs)
            what = "dates and places" if when and where else "dates" if when else "places"
            noun = {"birth": "born", "baptism": "baptized", "death": "to have died", "burial": "buried"}[kind]
            ask = f"When was {self.family.name(person)} {noun}?" if when else \
                f"Where was {self.family.name(person)} {noun}?"
            if kind == "death":
                ask = f"{'When' if when else 'Where'} did {self.family.name(person)} die?"
            self.add("facts", ask, f"The {what} disagree. Choose the one that is right.", [person],
                     [_fact_side(f) for f in mine if f["id"] in odd], pick="right", fact=kind)

    def _life(self, person: int) -> None:
        name = self.family.name(person)
        birth, death = self._best(person, "birth"), self._best(person, "death")
        born = self._born(person)
        ended = death or self._best(person, "burial")

        def clash(first: Any, second: Any, detail: str) -> None:
            self.add("order", f"The dates of {name} do not fit together", detail, [person],
                     [_fact_side(first), _fact_side(second)])

        def before(a: Any, b: Any) -> bool:  # certainly before
            return bool(a and b and (end := span(a["date"])[1]) and (start := span(b["date"])[0]) and end < start)

        if before(ended, born):
            clash(born, ended, "The death comes before the birth.")
        elif born and ended:
            start, end = span(born["date"])[1], span(ended["date"])[0]
            if start and end and end.year - start.year > LONGEST:
                clash(born, ended, f"That would be a life of more than {LONGEST} years.")
        if birth and before(baptism := self._best(person, "baptism"), birth):
            clash(birth, baptism, "The baptism comes before the birth.")
        if death and before(burial := self._best(person, "burial"), death):
            clash(death, burial, "The burial comes before the death.")
        for f in self.facts.get(person, []):
            if f["type"] not in WHILE_ALIVE:
                continue
            start, over = span(f["date"])[0], span(ended["date"])[1] if ended else None
            if before(f, born):
                clash(born, f, f"This {f['type']} is from before the birth.")
            elif start and over and start.year > over.year + 1:  # papers are often made shortly after a death
                clash(ended, f, f"This {f['type']} is from after the death.")
        gone = next((f for f in self.facts.get(person, []) if f["type"] in ("death", "burial")), None)
        if gone and self.family.people[person]["living"] == "yes":
            self.add("living", f"Is {name} living?", "They are marked as living, but a death is recorded.", [person],
                     [{"kind": "living", "id": person, "text": "Marked as living"}, _fact_side(gone)])

    def _stated(self, person: int) -> None:
        """What you said of their life in general, against what the tree has."""
        family, name = self.family, self.family.name(person)
        for f in self.facts.get(person, []):
            if f["type"] not in stated.KINDS:
                continue
            kind, people, against = stated.KINDS[f["type"]], [person], []
            if f["type"] in stated.UNMARRIED:
                for other, tie in family.spouses_of(person).items():
                    pair = next(c for c in family.couples[person] if other in (c["a_id"], c["b_id"]))
                    # Two people can have a child without a marriage. Then only a wedding speaks against it.
                    if pair["date"] or pair["place"] or (f["type"] == "never married"
                                                        and not family.children_together(person, other)):
                        people.append(other)
                        against += tie.sides
            elif f["type"] == "no children":
                people += [k["child_id"] for k in family.children_of(person)]
                against = [link_side(family, k) for k in family.children_of(person)]
            elif f["type"] == "no brothers or sisters":
                people += family.siblings_of(person)
                against = [s for tie in family.siblings_of(person).values() for s in tie.sides]
            against += [_fact_side(x) for x in self.facts[person] if x["type"] in kind.denies
                        and x["status"] != "provisional"]
            if against:
                sides = {(s["kind"], s["id"]): s for s in [_fact_side(f), *against]}
                self.add("never", f"{kind.text}: is that right for {name}?", "The tree says otherwise.", people,
                         list(sides.values()))

    def _homes(self, person: int) -> None:
        """Two records of one day, or of two days in a row, that have someone living in different towns."""
        homes = [(when, f) for f in self.facts.get(person, []) if f["type"] == "residence" and (when := day(f["date"]))]
        for (a_day, a), (b_day, b) in combinations(homes, 2):
            if abs((a_day - b_day).days) > 1 or not far_apart(a["place"], b["place"]) or (
                    a["artifact_id"] and a["artifact_id"] == b["artifact_id"]):
                continue
            name = self.family.name(person)
            self.add("homes", f"Where did {name} live on {a['date']}?", "Two records have them in different towns at "
                     "about the same time. One of them may be about someone else of that name.", [person],
                     [_fact_side(a), _fact_side(b)])

    def _married(self, person: int) -> None:
        """What records say of being single, married or widowed, against each other and the tree."""
        seen, family, name = self.marital.get(person, []), self.family, self.family.name(person)
        title = f"Was {name} ever married?"
        once = next((s for s in seen if s.status != marital.SINGLE), None)
        if once and (never := next((f for f in self.facts[person] if f["type"] == "never married"), None)):
            self.add("status", title, "The tree says never, but a record says otherwise.", [person],
                     [_fact_side(never), once.side])
        for single in (s for s in seen if s.status == marital.SINGLE):
            wed = next((c for c in family.couples.get(person, []) if (y := years(c["date"])[1]) and y < single.first),
                       None)
            if once and once.last < single.first:
                self.add("status", title, f"One record has them {once.status}, and a later one single.", [person],
                         [once.side, single.side])
            elif wed:
                other = wed["b_id"] if wed["a_id"] == person else wed["a_id"]
                text = f"{name} and {family.name(other)} married, {wed['date']}"
                self.add("status", title, "A record has them single after their wedding.", [person, other],
                         [{"kind": "couple", "id": wed["id"], "text": text}, single.side])

        def born(child: int) -> int | None:
            return years(b["date"])[1] if (b := self._born(child)) else None

        gone = marital.lost(family, person, seen, {f["type"] for f in self.facts[person]}, born)
        died = self._best(gone[0], "death", "burial") if gone else None
        if gone and died and (first := span(died["date"])[0]) and first.year > gone[1].last:
            self.add("status", f"When was {name} widowed?", f"A record has them widowed before {family.name(gone[0])} "
                     "died.", [person, gone[0]], [_fact_side(died, family.name(gone[0])), gone[1].side])

    def _parent(self, child: int, link: Any) -> None:
        parent, role = link["parent_id"], link["role"]
        mum_or_dad, name = self.family.name(parent), self.family.name(child)
        tie = link_side(self.family, link)
        sex = self.family.people[parent]["sex"]
        if sex and sex != ("M" if role == "father" else "F"):
            word = "male" if sex == "M" else "female"
            self.add("role", f"Is {mum_or_dad} the {role} of {name}?",
                     f"They are the {role} here but marked as {word}.", [child, parent],
                     [{"kind": "sex", "id": parent, "text": f"{mum_or_dad} is {word}"}, tie])
        born = self._born(child)
        theirs, ended = self._born(parent), self._best(parent, "death", "burial")
        if not born:
            return
        first, last = span(born["date"])

        def clash(fact: Any, detail: str) -> None:
            self.add("family", f"Could {mum_or_dad} be the {role} of {name}?", detail, [child, parent],
                     [_fact_side(born, name), _fact_side(fact, mum_or_dad), tie])

        if theirs:
            begin, until = span(theirs["date"])
            if last and begin and last.year - begin.year < YOUNGEST:
                clash(theirs, f"{mum_or_dad} was born after {name}." if last < begin else
                      f"{mum_or_dad} would have been a child of under {YOUNGEST}.")
            elif first and until and first.year - until.year > OLDEST[role]:
                clash(theirs, f"{mum_or_dad} would have been over {OLDEST[role]}, which is not possible for a {role}."
                      if role == "mother" else f"{mum_or_dad} would have been over {OLDEST[role]}, which is unlikely.")
        over = span(ended["date"])[1] if ended else None
        if first and over and (first - over).days > (300 if role == "father" else 0):
            clash(ended, f"{name} was born after {mum_or_dad} died.")

    def _recorded(self) -> None:
        """Relationships you recorded that the rest of the tree contradicts."""
        family = self.family
        for r in {r["id"]: r for person in sorted(self.scope) for r in family.kin.get(person, [])}.values():
            a, kind, b = r["a_id"], r["type"], r["b_id"]
            title = f"How are {family.name(a)} and {family.name(b)} related?"
            told = family.recorded(r)
            shared = family.shared(a, b)
            ours, theirs = ({k["role"]: k for k in family.parents_of(x)} for x in (a, b))
            apart = [role for role in ours if role in theirs and role not in shared]
            if kind == "sibling_of" and apart:
                self.add("related", title, f"They are recorded as full siblings, but have a different {apart[0]}.",
                         [a, b], [*told.sides, *(link_side(family, x[role]) for role in apart for x in (ours, theirs))])
                continue
            if kind in ("in_law_of", "relative_of", "sibling_of"):
                continue  # these can be true beside any other relationship, or were dealt with above
            why: list[dict[str, Any]] = []
            also = ""
            if kind == "half_sibling_of":
                if len(shared) == 2:
                    also, why = "full siblings", [link_side(family, x) for pair in shared.values() for x in pair]
            elif tie := next((k for x, y in ((a, b), (b, a)) for k in family.parents_of(x)
                              if k["parent_id"] == y), None):
                also, why = "parent and child", [link_side(family, tie)]
            elif shared:
                also, why = "siblings", [link_side(family, x) for pair in shared.values() for x in pair]
            elif kind != "step_parent_of":  # an aunt can marry a widower and be a step-parent too
                other = next((c for c in family.about(a).values() if {c.a, c.b} == {a, b}), None)
                if other and other.type != "in_law_of" and other.key != relationship(a, kind, b):
                    also, why = other.text, other.sides
            if also:
                self.add("related", title, f"{told.text}, but the tree shows "
                         f"{'that ' + also if ' is ' in also else 'them as ' + also}.", [a, b], [*told.sides, *why])

    def _rejected(self) -> None:
        for (a, kind, b), d in decisions(self.db).items():
            if d["status"] != "rejected" or not {a, b} & self.scope:
                continue
            c = self.family.concluded(a, kind, b)
            if c:
                self.add("rejected", f"You rejected that {c.text}",
                         "It follows from what the tree says, so something below must be wrong.", [a, b],
                         [*c.sides, {"kind": "rejection", "id": d["id"], "text": f"You rejected that {c.text}"}])

    def _claims(self) -> None:
        """Claims that name different parents. Those are weighed in the case, where the testimony is."""
        claims: dict[int, list[Any]] = defaultdict(list)
        for p in self.db.all("SELECT * FROM proposal WHERE status = 'pending' AND conflicts != '[]' ORDER BY id"):
            if p["child_id"] in self.scope and not moot(self.db, p):
                claims[p["child_id"]].append(p)
        for child, rows in claims.items():
            against = [x for x in dict.fromkeys(x for p in rows for x in json.loads(p["conflicts"]))
                       if len(rows) == 1 or x.startswith("The tree")]
            told = "A record names other parents than the tree." if any(x.startswith("The tree") for x in against) \
                else "The evidence names different parents."
            self.add("claims", f"Who were the parents of {self.family.name(child)}?",
                     " ".join([told, *against]), [child],
                     [{"kind": "claim", "id": p["id"], "text": f"Suggested: {named(p)}", "claimed": True}
                      for p in rows],
                     pick="", case=child)


def find(db: Database, scope: set[int] | None, family: Family | None = None) -> list[Conflict]:
    """Every conflict among these people, or among everyone, except those you said are fine."""
    fine = {r["key"] for r in db.all("SELECT key FROM settled")}
    found = _Search(db, family or Family(db), scope).run()
    return [c for c in {c.key: c for c in found}.values() if c.key not in fine]


# Settling them --------------------------------------------------------------------------


def settle(db: Database, conflict_key: str, action: str, *, kind: str = "", side_id: int = 0, day: str = "",
           place: str = "", reason: str = "") -> list[int]:
    """Carry out what you decided. Returns the people it concerned, so their evidence can be weighed again."""
    with db.tx():
        x = next((c for c in find(db, None) if c.key == conflict_key), None)
        if x is None:
            raise DecisionError("This conflict has changed or is already settled. Open this page again.")
        side = next((s for s in x.sides if (s["kind"], s["id"]) == (kind, side_id)), None)
        if action in ("right", "wrong", "half") and side is None or not x.pick:
            raise DecisionError("Choose one of the entries shown.")
        with db.change("you", "conflict", "", person_id=x.people[0]) as c:
            if action == "fine":
                c.insert("settled", key=x.key, text=f"{x.title} {x.detail}", reason=reason.strip(), created_at=now())
                done = "Both kept" + (f": {reason.strip()}" if reason.strip() else "")
            elif action == "right" and x.pick == "right":
                _keep(db, c, x, db.one("SELECT * FROM fact WHERE id = ?", side_id))
                done = f"Chose “{side['text']}”"  # type: ignore[index]
            elif action == "enter" and x.fact:
                if not (day or place):
                    raise DecisionError("Give a date or a place.")
                made = c.insert("fact", person_id=x.people[0], type=x.fact, date=day, place=place, status="confirmed",
                                source="Entered by you")
                _keep(db, c, x, db.one("SELECT * FROM fact WHERE id = ?", made))
                done = f"Entered “{', '.join(v for v in (day, place) if v)}”"
            elif action == "wrong" and x.pick == "wrong" and side and side["kind"] == "record":
                told = f"“{side['text']}” in {side['source']} is wrong"
                c.insert("settled", key=marital.setting_aside(side["id"]), text=f"{x.title} {told}.",
                         reason=reason.strip(), created_at=now())
                done = f"Noted that {told}"
            elif action == "wrong" and x.pick == "wrong":
                done = _drop(db, c, side)  # type: ignore[arg-type]
            elif action == "half" and side and side.get("sibling"):
                old = db.need("SELECT * FROM kin WHERE id = ?", side_id)
                c.delete("kin", side_id)
                if not db.one("SELECT 1 FROM kin WHERE type = 'half_sibling_of' AND ((a_id = ?1 AND b_id = ?2) OR "
                              "(a_id = ?2 AND b_id = ?1))", old["a_id"], old["b_id"]):
                    c.insert("kin", a_id=old["a_id"], type="half_sibling_of", b_id=old["b_id"])
                done = "Changed them to half-siblings"
            else:
                raise DecisionError("That does not settle this conflict.")
            c.conn.execute("UPDATE event SET message = ? WHERE id = ?", (f"Conflict: {x.title} {done}", c.event_id))
    return x.people


def _keep(db: Database, c: Change, x: Conflict, chosen: Any) -> None:
    """Set aside whatever disagrees with the chosen fact. What agrees with it stays in use."""
    for s in x.sides:
        other = db.need("SELECT * FROM fact WHERE id = ?", s["id"])
        if other["id"] != chosen["id"] and facts_differ(chosen, other):
            c.update("fact", other["id"], set_aside=1)


def _drop(db: Database, c: Change, side: dict[str, Any]) -> str:
    kind, row_id = side["kind"], side["id"]
    if kind == "fact":
        c.update("fact", row_id, set_aside=1)
        return f"Set aside “{side['text']}”"
    if kind == "link":
        remove_link(db, c, db.one("SELECT * FROM parent_link WHERE id = ?", row_id))
    elif kind == "kin":
        c.delete("kin", row_id)
    elif kind == "couple":
        part(db, c, db.one("SELECT * FROM couple WHERE id = ?", row_id))
    elif kind == "sex":
        sex = db.value("SELECT sex FROM person WHERE id = ?", row_id)
        c.update("person", row_id, sex="F" if sex == "M" else "M")
        return f"Corrected “{side['text']}”"
    elif kind == "living":
        c.update("person", row_id, living="no")
        return "Marked as no longer living"
    elif kind == "rejection":
        d = db.need("SELECT * FROM deduction WHERE id = ?", row_id)
        conclusion = Family(db).concluded(d["a_id"], d["type"], d["b_id"])
        if conclusion is None:
            raise DecisionError("The tree no longer leads to this conclusion. Open this page again.")
        enter(db, c, conclusion, True)
        return "Accepted it after all"
    return f"Removed “{side['text']}”"


def part(db: Database, c: Change, pair: Any) -> None:
    """Take a marriage out of the tree. Two people with a child together stay a couple, without a wedding."""
    if db.one("SELECT 1 FROM parent_link x JOIN parent_link y ON y.child_id = x.child_id "
              "WHERE x.parent_id = ? AND y.parent_id = ?", pair["a_id"], pair["b_id"]):
        if not (pair["date"] or pair["place"]):
            raise DecisionError("They have a child together in the tree. Remove a parent of that child instead.")
        c.update("couple", pair["id"], date="", place="")
    else:
        c.delete("couple", pair["id"])


def reopen(db: Database, settled_id: int) -> None:
    with db.tx():
        s = db.one("SELECT * FROM settled WHERE id = ?", settled_id)
        if s is None:
            raise DecisionError("This was already reopened.")
        with db.change("you", "conflict", f"Reopened the conflict: {s['text']}") as c:
            c.delete("settled", settled_id)
