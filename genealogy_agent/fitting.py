"""Which records can exist for a person at all, so nobody looks for the grave of someone living.

Everything the agent searches, prepares or names as worth finding passes through here. It goes by what is known: whether
they are living, the years they lived in, and what a source holds. Where little is known, little is ruled out.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import siblings, stated
from .court import RECORDS, Wanted, same_record
from .db import Database
from .names import fold, same_name
from .places import states
from .tree import LIVING_SPAN, Known, known, off_limits, parents, sought

if TYPE_CHECKING:
    from .connectors import Registry
    from .connectors.base import Connector

log = logging.getLogger(__name__)

AFTER_DEATH = ("death", "burial", "obituary", "probate")
OF_SIBLINGS = ("death", "marriage")  # what a prepared search for a brother or sister is after
GROWN = 12  # the youngest anyone married or served
SLACK = 2  # years a date may be off, or a notice may come late
# The last census open to the public, by country. Each opens only after 72 to 100 years. The 1939 Register stands in
# for the British censuses of 1931 and 1941, which were lost or never taken.
OPEN_CENSUS = {"canada": 1931, "ireland": 1926, "england": 1939, "wales": 1939, "scotland": 1939}
LAST_CENSUS = 1950


def _this_year() -> int:
    return datetime.now(UTC).year


def lifetime(person: Known) -> tuple[int, int]:
    """The widest years they can have lived in. Where entries disagree, all of them count."""
    births = [x for x in person.births or [person.birth] if x != (None, None)]
    if births:
        low = min(x[0] or 0 for x in births)
        latest = max(x[1] or 9999 for x in births)
    elif person.birth_guess:
        low, latest = person.birth_guess - 30, person.birth_guess + 30
    else:
        low, latest = 0, 9999
    high = min(latest + LIVING_SPAN + 5, _this_year())
    deaths = [x for x in person.deaths or [person.death] if x != (None, None)]
    if deaths and person.living != "yes":
        high = min(high, max(x[1] or 9999 for x in deaths))
    return low, high


def span(record: str, person: Known, low: int | None = None, high: int | None = None,
         place: str = "") -> tuple[int, int] | None:
    """The years such a record of theirs can be from, within those asked for. None when there can be none."""
    from .connectors.world import countries

    if record in AFTER_DEATH and person.living == "yes":
        return None
    if record in person.ruled_out:
        return None
    begin, end = lifetime(person)
    begin -= SLACK
    end += SLACK
    if record in ("marriage", "divorce", "military"):
        if end - 2 * SLACK < begin + GROWN:
            return None  # they died as a child
        begin += GROWN
    if record in (*AFTER_DEATH, "military", "bible"):
        end = _this_year()  # estates, pensions and stones can come long after
    if record == "census":
        end = min(end, max((OPEN_CENSUS.get(x, LAST_CENSUS) for x in countries([place])), default=LAST_CENSUS))
    begin, end = max(begin, low or 0), min(end, high or 9999)
    return (begin, end) if begin <= end else None


def stayed_abroad(person: Known) -> bool:
    """Whether they died in another country, with no sign of a life in the United States."""
    from .connectors.world import countries

    return bool(countries([person.death_place])) and not states([*person.places, person.death_place])


def fits(source: Connector, person: Known, records: Iterable[str] = (), low: int | None = None,
         high: int | None = None, place: str = "") -> bool:
    """Whether a source can hold a record of this person, of these kinds if any are named."""
    if person.living == "yes" and not source.shows_living:
        return False
    if source.american and stayed_abroad(person):
        return False
    if source.stones and "unmarked grave" in person.stated:
        return False
    held = [r for r in records or source.records if r in source.records or not source.records]
    if not held:
        return not records
    first, last = source.years
    return any(s and s[0] <= last and s[1] >= first for s in (span(r, person, low, high, place) for r in held))


# Records named as worth finding ---------------------------------------------------------


def subject(db: Database, person: Known, w: Wanted) -> Known:
    """Whose record it is, with what is known or can be worked out of when they lived."""
    if w.who == "person":
        return person
    link = parents(db, person.id).get(w.who)
    found = known(db, link["parent_id"]) if link else None
    if found and not same_name((w.given, w.surname), (found.given, found.surname)) and not any(
            same_name((w.given, w.surname), n) for n in found.names):
        found = None  # another claim than the parent in the tree
    if found and (found.births or found.living == "yes"):
        return found
    low, high = person.birth
    guess = person.birth_guess
    low, high = low or (guess - 30 if guess else None), high or (guess + 30 if guess else None)
    births = [(low - 70 if low else None, high - GROWN if high else None)]
    if found:
        return replace(found, births=births if low or high else [])
    return Known(person.id, w.given, w.surname, "", [(w.given, w.surname)], (None, None), False, (None, None), [],
                 births=births if low or high else [])


def possible(db: Database, person: Known, w: Wanted) -> bool:
    """Whether the record asked for can exist."""
    return w.who == "associate" or span(w.record, subject(db, person, w), w.low, w.high, w.place) is not None


def only(db: Database, person: Known, wanted: Iterable[Wanted]) -> list[Wanted]:
    return [w for w in wanted if possible(db, person, w)]


def named(db: Database, person: Known, rows: Iterable[dict[str, Any]],
          names: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    """The same for records as an answer lists them. ``names`` has the claimed parents."""
    return [x for x in rows if possible(db, person, Wanted(
        x["record"], x["who"], *names.get(x["who"], (person.given, person.surname)), x["from"], x["to"], x["place"],
        x["why"]))]


# What is already waiting ----------------------------------------------------------------


def _useless(db: Database, source: Connector, r: Any) -> str:
    """Why a prepared search is no longer worth anyone's time, or an empty string."""
    person, key = known(db, r["person_id"]), r["key"]
    if source.id != "own-papers" and off_limits(db, person.id):
        return "nobody who may be living is searched for"
    cannot = "it can hold nothing on them, going by what is known now"
    if key.startswith("sibling|"):
        if "no brothers or sisters" in person.stated:
            return "they had no brothers or sisters"
        sibling = next((s for s in siblings.find(db, person) if f"sibling|{s.key}" == key), None)
        if sibling is None:
            return "all their brothers and sisters are already in your tree" \
                if stated.COMPLETE["siblings"] in person.stated else ""
        if sibling.off_limits:
            return f"{sibling.known.name} may be living"
        return "" if fits(source, sibling.known, OF_SIBLINGS) else cannot
    record, _, rest = key.partition("|")
    if record in RECORDS:
        whose, _, years = rest.rpartition("|")
        who, _, given = whose.partition(" ")
        if who == "associate":
            return ""
        low, high = (int(x) if x.isdigit() else None for x in (years.split("-") if years.count("-") == 1 else ("", "")))
        name = (given, "")
        if who != "person" and (link := parents(db, person.id).get(who)):
            parent = known(db, link["parent_id"])
            if fold(parent.given).split()[:1] == given.split()[:1]:
                name = parent.given, parent.surname
                if parent.living == "yes" and off_limits(db, parent.id):
                    return f"{parent.name} is living"
        about = subject(db, person, Wanted(record, who, *name, low, high, "", ""))
        if fits(source, about, (record,), low, high):
            return ""
        if record in about.ruled_out:
            said = next(x.text for x in stated.ALL if x.type in about.stated and record in x.rules_out)
            return f"you entered “{said}”"
        if source.stones and "unmarked grave" in about.stated:
            return "their grave has no stone"
        return f"{about.name if who != 'person' else 'they'} {'is' if who != 'person' else 'are'} living" \
            if about.living == "yes" else cannot
    under = next((p for p in person.by_surname() if key == f"name|{fold(p.surname)}"), person)
    if fits(source, under) and (reason := source.applies(under)):
        if reason != r["why"]:  # it may still speak of a death certificate
            with db.tx() as conn:
                conn.execute("UPDATE request SET why = ? WHERE id = ?", (reason, r["id"]))
        return ""
    return "they are living" if person.living == "yes" and not fits(source, under) else cannot


def _answered(asked: Iterable[Any], key: str, wanted: Iterable[Wanted]) -> bool:
    """Whether the record of a prepared search would answer none of the questions still open about someone."""
    from .questions import DIRECT

    record, _, rest = key.partition("|")
    if any(same_record(key, w.key) for w in wanted):
        return False
    if any(same_record(key, w.key) for q in asked for w in q.looking):
        return False
    if not rest.startswith("person"):
        return True  # a record of a parent, to find or prove them
    still = [q for q in asked if not q.answered and not q.closed]
    return not any(record in DIRECT[q.kind] or q.ruling or any(same_record(key, w.key) for w in q.looking)
                   for q in still)


def tidy_settled(db: Database, registry: Registry, questions: dict[int, list[Any]], errands: dict[int, list[Wanted]],
                 check: bool = False) -> None:
    """Take away what waits to find or prove parents who are settled, and what would only repeat a known fact.

    ``questions`` has what is asked about each person the agent works on, and ``errands`` what would settle a conflict.
    """
    def name(source: str) -> str:
        return registry.connectors[source].name if source in registry.connectors else source

    for r in db.all("SELECT * FROM request WHERE status = 'open' ORDER BY id"):
        person_id, key = r["person_id"], r["key"]
        if sought(db, person_id, check):
            continue
        if key.partition("|")[0] in RECORDS and (
                person_id not in questions or not _answered(questions[person_id], key, errands.get(person_id, []))):
            continue
        why = "their parents are already in your tree" if key.partition("|")[0] not in RECORDS or \
            not key.partition("|")[2].startswith("person") else "what it would tell is already in your tree"
        title, source = f"{r['title'][:1].lower()}{r['title'][1:]}", name(r["source"])
        with db.change("agent", "request", f"Removed the prepared search on {source}: {title}, because {why}",
                       person_id=person_id, source=source) as c:
            c.conn.execute("DELETE FROM request WHERE id = ?", (r["id"],))
    for r in db.all("SELECT person_id, source, sibling != '' AS sibling, count(*) AS n FROM lead WHERE status IN "
                    "('new', 'open') GROUP BY person_id, source, sibling != ''"):
        person_id = r["person_id"]
        if sought(db, person_id, check) or person_id in errands or not r["sibling"] and (
                person_id not in questions or any(not q.answered and not q.closed for q in questions[person_id])):
            continue
        what = "a result" if r["n"] == 1 else f"{r['n']} results"
        those = "person_id = ? AND source = ? AND (sibling != '') = ? AND status IN ('new', 'open')"
        which = person_id, r["source"], r["sibling"]
        from_ = [x[0] for x in db.all(f"SELECT DISTINCT search_id FROM lead WHERE {those}", *which) if x[0]]
        with db.change("agent", "lead", f"Removed {what} from {name(r['source'])}, because "
                       + ("the parents are already in your tree" if r["sibling"] else "nothing about them is open"),
                       person_id=person_id, source=name(r["source"])) as c:
            c.conn.execute(f"DELETE FROM lead WHERE {those}", which)
            for x in from_:  # so that it is run again if the parents are ever sought again
                c.conn.execute("DELETE FROM search WHERE id = ? AND NOT EXISTS "
                               "(SELECT 1 FROM lead l WHERE l.search_id = search.id)", (x,))


def tidy(db: Database, registry: Registry) -> None:
    """Take away prepared searches and unopened finds that what is now known rules out.

    They are removed, not marked as searched, so they come back if what is known changes again.
    """
    for r in db.all("SELECT * FROM request WHERE status = 'open' ORDER BY id"):
        source = registry.connectors.get(r["source"])
        if source is None:
            continue
        try:
            why = _useless(db, source, r)
        except Exception:  # an add-on source may fail in any way
            log.exception("Could not check a prepared search on %s", source.id)
            continue
        if why:
            title = f"{r['title'][:1].lower()}{r['title'][1:]}"
            with db.change("agent", "request", f"Removed the prepared search on {source.name}: {title}, because {why}",
                           person_id=r["person_id"], source=source.name) as c:
                c.conn.execute("DELETE FROM request WHERE id = ?", (r["id"],))
    for r in db.all("SELECT l.person_id, l.source, count(*) AS n FROM lead l JOIN person p ON p.id = l.person_id "
                    "WHERE l.status IN ('new', 'open') AND l.sibling = '' AND p.living = 'yes' "
                    "GROUP BY l.person_id, l.source"):
        source = registry.connectors.get(r["source"])
        if source is None or fits(source, known(db, r["person_id"])):
            continue
        what = "a result" if r["n"] == 1 else f"{r['n']} results"
        with db.change("agent", "lead", f"Removed {what} from {source.name}, because the person is living",
                       person_id=r["person_id"], source=source.name) as c:
            c.conn.execute("DELETE FROM lead WHERE person_id = ? AND source = ? AND sibling = '' AND "
                           "status IN ('new', 'open')", (r["person_id"], r["source"]))
            c.conn.execute("DELETE FROM search WHERE person_id = ? AND source = ? AND NOT EXISTS "
                           "(SELECT 1 FROM lead l WHERE l.search_id = search.id)", (r["person_id"], r["source"]))
    # A record of a brother or sister is no use for someone who had none.
    for r in db.all("SELECT l.person_id, l.source, count(*) AS n FROM lead l WHERE l.status IN ('new', 'open') AND "
                    "l.sibling != '' AND EXISTS (SELECT 1 FROM fact f WHERE f.person_id = l.person_id AND "
                    "f.type = 'no brothers or sisters' AND f.set_aside = 0) GROUP BY l.person_id, l.source"):
        source = registry.connectors.get(r["source"])
        what, name = "a result" if r["n"] == 1 else f"{r['n']} results", source.name if source else r["source"]
        with db.change("agent", "lead", f"Removed {what} from {name}, because they had no brothers or sisters",
                       person_id=r["person_id"], source=name) as c:
            c.conn.execute("DELETE FROM lead WHERE person_id = ? AND source = ? AND sibling != '' AND "
                           "status IN ('new', 'open')", (r["person_id"], r["source"]))
            c.conn.execute("DELETE FROM search WHERE person_id = ? AND source = ? AND key LIKE 'sibling|%' AND "
                           "NOT EXISTS (SELECT 1 FROM lead l WHERE l.search_id = search.id)",
                           (r["person_id"], r["source"]))
