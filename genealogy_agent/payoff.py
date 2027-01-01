"""Which sources have paid off, for people of about the same place and time. Those that deliver are searched first."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .connectors import rank
from .connectors.base import Connector
from .db import Database
from .names import fold
from .places import states
from .tree import Known, known

FRESH = timedelta(minutes=10)  # how long the count is good for
SPAN = 40  # years between two births that make them much the same time
# With nothing known, a source is taken to help once in ten searches. It takes several to say otherwise.
HELPED, TRIED = 1, 10
GOOD, POOR = 0.15, 0.06


@dataclass
class _Try:
    source: str
    regions: set[str]
    born: int | None
    record: str  # the kind of record sought, where that is known
    helped: float  # 1 or 0, or the usual rate where the user has yet to open what was found


def _regions(places: Iterable[str]) -> set[str]:
    """The states, and the last part of each place, which is a country outside the United States."""
    places = list(places)
    return {*states(places), *(fold(p.split(",")[-1]) for p in places if p)}


class Payoff:
    def __init__(self, db: Database, clock: Callable[[], datetime]) -> None:
        self.db, self.clock = db, clock
        self._tries: list[_Try] = []
        self._at: datetime | None = None

    def _look(self) -> list[_Try]:
        if self._at and self.clock() - self._at < FRESH:
            return self._tries
        self._at = self.clock()
        people: dict[int, tuple[set[str], int | None]] = {}

        def about(person_id: int) -> tuple[set[str], int | None]:
            if person_id not in people:
                person = known(self.db, person_id)
                people[person_id] = _regions(person.places), person.birth_year or person.birth_guess
            return people[person_id]

        # A search whose leads the agent has yet to open or read has not had its say. Where they wait for the user it
        # counts as usual, or a source that only gives links would be judged by its empty searches alone.
        found = [_Try(r["source"], *about(r["person_id"]), "", 1 if r["helped"] else HELPED / TRIED if r["left"] else 0)
                 for r in self.db.all(
            "SELECT s.person_id, s.source, max(coalesce(c.outcome = 'match', 0)) AS helped, "
            "max(coalesce(l.status = 'open', 0)) AS left FROM search s "
            "LEFT JOIN lead l ON l.search_id = s.id LEFT JOIN artifact a ON a.id = l.artifact_id "
            "LEFT JOIN reading r ON r.artifact_id = l.artifact_id "
            "LEFT JOIN comparison c ON c.reading_id = r.id AND c.person_id = s.person_id "
            "WHERE s.outcome != 'failed' GROUP BY s.id "
            "HAVING helped OR NOT max(coalesce(l.status = 'new' OR a.status = 'new', 0))")]
        found += [_Try(r["source"], *about(r["person_id"]), r["key"].split("|")[0], r["status"] == "done")
                  for r in self.db.all("SELECT * FROM request WHERE status != 'open'")]
        self._tries = found
        return found

    def scores(self, person: Known, record: str = "") -> dict[str, float]:
        """How often each source helped, counting searches for people like this one the most."""
        regions, born = _regions(person.places), person.birth_year or person.birth_guess
        helped: defaultdict[str, float] = defaultdict(float)
        tried: defaultdict[str, float] = defaultdict(float)
        for t in self._look():
            weight = 1.0
            weight *= 1 if regions & t.regions else 0.4
            weight *= 1 if born and t.born and abs(born - t.born) <= SPAN else 0.6
            weight *= 0.5 if record and t.record and t.record != record else 1
            tried[t.source] += weight
            helped[t.source] += weight * t.helped
        return {x: (helped[x] + HELPED) / (tried[x] + TRIED) for x in tried}

    def order(self, sources: list[Connector], person: Known, record: str = "") -> list[Connector]:
        """The sources with those that delivered first and those that keep failing last. Free before paid."""
        scores = self.scores(person, record)

        def place(c: Connector) -> tuple[bool, float, int]:
            score = scores.get(c.id, HELPED / TRIED)
            paid, usual = rank(c)
            return paid, -score if score >= GOOD or score <= POOR else -HELPED / TRIED, usual

        return sorted(sources, key=place)
