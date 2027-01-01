"""Preparing searches that the user has to do."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .. import circle, coverage, fitting, proposals, siblings, stated, strategy
from ..connectors.base import Connector
from ..court import Wanted, same_record
from ..db import insert, now
from ..names import fold, full
from ..places import states
from ..tree import GENERATION, LIVING_SPAN, Known, off_limits, parents
from .ruling import RulingMixin

MOST_SIBLINGS = 6  # searched for, for any one person


@dataclass
class Ask:
    """A search to prepare for the user. An empty ``key`` is the general one each source gets once per person."""

    connector: Connector
    subject: Known  # who to search for
    title: str
    why: str
    key: str = ""
    years: str = ""
    for_judge: bool = False


def _named(connector: Connector, person: Known) -> list[Known]:
    """The person under each surname to search this source for, first choice first."""
    return [person] if connector.birth_name else person.by_surname()


def _subject(person: Known, wanted: Wanted) -> Known:
    """Who a prepared search is for: the person, or a claimed parent of whom little is known."""
    places = [wanted.place] if wanted.place else []
    if wanted.who == "person":
        return replace(person, surname=wanted.surname, places=places + [p for p in person.places if p not in places])
    if wanted.who == "associate":
        return Known(person.id, wanted.given, wanted.surname, "", [(wanted.given, wanted.surname)], (None, None), False,
                     (wanted.low, wanted.high), places or person.places[:1])
    born = person.birth_year or person.birth_guess
    sex = "M" if wanted.who == "father" else "F"
    return Known(person.id, wanted.given, wanted.surname, sex, [(wanted.given, wanted.surname)], (None, None),
                 False, (None, None), places or person.places[:1],
                 children=[(person.given, person.surname)], birth_guess=born - GENERATION if born else None)


class RequestsMixin(RulingMixin):
    def _wanted(self, person: Known) -> list[Wanted]:
        """What the judge asked for."""
        found = self._cleared(person, proposals.wanted(self.db, person, self.settings.get().check_known))
        for w in self._errands(person.id).get(person.id, []):  # what would settle a conflict about them
            if not any(same_record(w.key, other.key) for other in found):
                found.append(w)
        return found

    def _suggested(self, person: Known) -> list[Wanted]:
        """What the latest review of the case suggested."""
        return self._cleared(person, strategy.suggested(self.db, person))

    def _cleared(self, person: Known, wanted: list[Wanted]) -> list[Wanted]:
        """Leave out parents who may be living, unless the user cleared them, and records that never existed."""
        born = person.birth_year or person.birth_guess
        old = born is not None and born <= self.clock().year - LIVING_SPAN + 15  # a parent is 15 years older or more
        links = parents(self.db, person.id)
        cleared = [w for w in fitting.only(self.db, person, wanted) if w.who == "person" or old
                   or (w.who in links and not off_limits(self.db, links[w.who]["parent_id"]))]
        return coverage.possible(cleared, person.places)

    def _holds(self, connector: Connector, person: Known, w: Wanted) -> bool:
        """Whether a source can have this record, by place, by year and by whether its subject is living."""
        if connector.american and fitting.stayed_abroad(person) and not states([w.place]):
            return False  # nor does it have their parents, of whose places less is known
        if not self._safely(connector, False, connector.covers, _subject(person, w)):
            return False
        return w.who == "associate" or fitting.fits(
            connector, fitting.subject(self.db, person, w), (w.record,), w.low, w.high, w.place)

    def _ask_for(self, person: Known, wanted: list[Wanted], asked: dict[tuple[str, str], str], why: str,
                 for_judge: bool, *, special: bool = False) -> Ask | None:
        """A search for the first of these records not yet found, in the next source that may hold it.

        With ``special`` only the sources that got no general search are asked, and no more than two for one record.
        """
        for w in wanted:
            tried = {source: status for (source, key), status in asked.items() if key and same_record(key, w.key)}
            if any(status != "nothing" for status in tried.values()):
                continue  # already found, or still being looked for in one source
            if special and len(tried) > 1:
                continue
            sources = self._sources("assisted", person, w.record)
            if w.low and self.settings.get().source_order != "mine":  # one for just these years goes first
                sources.sort(key=lambda c: c.years != (w.low, w.high))
            if special:
                sources.sort(key=lambda c: "newspaper" in c.holds)  # the record itself before what a paper said of it
            connector = next((c for c in sources
                              if w.record in c.records and c.id not in tried and not (special and c.general)
                              and self._holds(c, person, w)), None)
            if connector:
                span = "" if not w.low else str(w.low) if w.low == w.high else f"{w.low}–{w.high}"
                return Ask(connector, _subject(person, w), w.title, w.why or why, w.key, span, for_judge)
        return None

    def _next_request(self, person: Known, living: bool, errand: bool = False) -> Ask | None:
        asked = {(r["source"], r["key"]): r["status"]
                 for r in self.db.all("SELECT source, key, status FROM request WHERE person_id = ?", person.id)}
        if not living and (found := self._ask_for(person, self._wanted(person), asked,
                                                  "The agent needs this record to settle a question.", True)):
            return found
        if errand:
            return self._ask_about(person, asked)
        missing = self._missing(person.id)
        assisted = self._sources("assisted", person)
        choices = [(connector, names[n]) for n in range(len(person.by_surname())) for connector in assisted
                   if n < len(names := _named(connector, person))]
        for connector, subject in choices:
            if not connector.general or living and connector.id != "own-papers":
                continue
            # A woman's other surname is worth a try only where the first found nothing.
            key = "" if subject.surname == person.surname else f"name|{fold(subject.surname)}"
            before = {k: status for (source, k), status in asked.items()
                      if source == connector.id and (not k or k.startswith("name|"))}
            if key in before or any(status != "nothing" for status in before.values()):
                continue
            if connector.overridden and self.db.one("SELECT 1 FROM search WHERE person_id = ? AND source = ? "
                                                    "AND results > 0", person.id, connector.id):
                continue  # the agent opened this one itself
            why = fitting.fits(connector, subject) and self._safely(connector, "", connector.applies, subject)
            if why:
                searched = f", searched as {subject.name}" if key else ""
                return Ask(connector, subject, f"{missing} of {person.name}{searched}", why, key)
        for sibling in [] if living else siblings.find(self.db, person)[:MOST_SIBLINGS]:
            key = f"sibling|{sibling.key}"
            if sibling.off_limits or any(status != "nothing" for (_, k), status in asked.items() if k == key):
                continue
            other = next((c for c in self._open("assisted", person) if c.general and c.id != "own-papers"
                          and "death" in c.records and (c.id, key) not in asked
                          and self._safely(c, False, c.covers, sibling.known)
                          and fitting.fits(c, sibling.known, fitting.OF_SIBLINGS)), None)
            if other:
                what = " or ".join(x for x in fitting.OF_SIBLINGS if fitting.span(x, sibling.known)) + " record"
                return Ask(other, _named(other, sibling.known)[0],
                           f"{missing} of {sibling.known.name}, sibling of {person.name}",
                           f"{sibling.because} A {what} of a sibling often names the same parents.",
                           key)
        if living:
            return None
        return (self._ask_for(person, self._suggested(person), asked,
                              "The agent thought of this record on looking back over the search.", False)
                or self._ask_for(person, self._expected(person), asked,
                                 "This record should exist, and may name the parents.", False, special=True)
                or self._ask_about(person, asked)
                or self._ask_for(person, circle.wanted(self.db, person), asked, "They may be kin.", False))

    def _expected(self, person: Known) -> list[Wanted]:
        """The records that should exist, by place and time, other than the kinds already found for them."""
        found = {fold(r["record_type"]) for r in self.db.all(
            "SELECT DISTINCT r.record_type FROM reading r JOIN comparison c ON c.reading_id = r.id WHERE "
            "c.person_id = ? AND c.outcome = 'match'", person.id)}
        span = [(n.record, n.low, n.high) for n in coverage.needs(person, self.registry)]
        if died := person.death_year:
            span += [("obituary", died, died + 1), ("probate", died, died + 5)]
        return self._cleared(person, [Wanted(record, "person", person.given, person.surname, low, high, "", "")
                                      for record, low, high in span if record not in found and person.given])

    def _ask_about(self, person: Known, asked: dict[tuple[str, str], str]) -> Ask | None:
        """A search for a record that would answer one of the other questions, in at most two sources."""
        # A general search for the person in a source has covered this record there too.
        general = {source for source, key in asked if not key or key.startswith("name|")}
        # What you said there is to find is worth a search of its own.
        told = {w.key for q in self.questions().get(person.id, []) if q.told for w in q.looking}
        for w in self._asked().get(person.id, []):
            tried = {source: status for (source, key), status in asked.items() if key and same_record(key, w.key)}
            if len(tried) > 1 or any(status != "nothing" for status in tried.values()):
                continue
            subject = _subject(person, w)
            connector = next((c for c in self._open("assisted", person) if w.record in c.records
                              and c.id not in tried and (c.id not in general or w.key in told)
                              and self._holds(c, person, w)), None)
            if connector:
                span = "" if not w.low else str(w.low) if w.low == w.high else f"{w.low}–{w.high}"
                return Ask(connector, subject, w.title, w.why, w.key, span)
        return None

    def _ask_for_records(self, person: Known, living: bool, limit: int, *, errand: bool = False) -> bool:
        """Prepare a search only the user can run. Few at a time, most useful first."""
        here = {t.person_id for t in self.targets()} | set(self._errands()) | set(self._asked())
        if self.db.value("SELECT count(*) FROM request WHERE status = 'open' AND person_id IN "
                         f"({','.join(map(str, here))})") >= limit:
            return False
        waiting = self.db.value("SELECT count(*) FROM request WHERE status = 'open' AND person_id = ?", person.id)
        chosen = self._next_request(person, living, errand)
        # A record the judge asked for need not wait for the general searches to be closed.
        if chosen is None or waiting >= (3 if chosen.for_judge else 2):
            return False
        connector, subject, title = chosen.connector, chosen.subject, chosen.title
        terms = [f"Name: {subject.name}"]
        if subject.married:
            born, wed = subject.names[0][1], [s for s in subject.married if s != subject.surname]
            terms += [f"Surname at birth: {born}"] if born and born != subject.surname else []
            terms += [f"Married name: {', '.join(wed)}"] if wed else []
        if chosen.years:
            terms.append(f"Years to look in: {chosen.years}")
        if subject.birth_year:
            terms.append(f"Born: about {subject.birth_year}")
        elif subject.birth_guess:
            terms.append(f"Born: perhaps around {subject.birth_guess} (estimated from family)")
        if subject.death_year:
            terms.append(f"Died: {subject.death_year}")
        if subject.places:
            terms.append(f"Places: {'; '.join(subject.places[:3])}")
        spouse = "Partner" if stated.UNMARRIED & subject.stated else "Spouse"
        terms += [f"{spouse}: {full(*n)}" for n in subject.spouses[:2]]
        if chosen.key and not chosen.key.startswith("name|") and subject.children:
            terms.append(f"Child: {', '.join(full(*n) for n in subject.children[:3])}")
        url = self._safely(connector, connector.website, connector.link, subject)
        with self.db.change("agent", "request", f"Prepared a search for you on {connector.name}: {title.lower()[:1]}"
                                                f"{title[1:]}", person_id=person.id, source=connector.name) as c:
            insert(c.conn, "request", person_id=person.id, source=connector.id, key=chosen.key, title=title,
                   why=chosen.why, terms="\n".join(terms), url=url, created_at=now())
        return True

    def _missing(self, person_id: int) -> str:
        raise NotImplementedError  # in PlanningMixin

    def _open(self, mode: str, person: Known) -> list[Connector]:
        raise NotImplementedError  # in PlanningMixin

    def _sources(self, mode: str, person: Known, record: str = "") -> list[Connector]:
        raise NotImplementedError  # in PlanningMixin
