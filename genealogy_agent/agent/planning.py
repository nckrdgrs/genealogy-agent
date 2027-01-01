"""Choosing whom to research, and what to search or open next."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import islice
from typing import Any

from .. import coverage, fitting, guided, leads, limits, proposals, siblings, spellings, strategy
from ..balance import Hold
from ..connectors.base import Connector, Query
from ..court import Wanted, same_record
from ..dates import years
from ..llm import ModelError, NotAvailable
from ..reading import on_page
from ..siblings import Sibling
from ..tree import Known, is_settled, known, maybe_living, off_limits, sought
from .base import Later
from .reading import ReadingMixin
from .requests import MOST_SIBLINGS, RequestsMixin, _named
from .searching import SearchingMixin

LONGEST_RECHECK = 365  # days
SIBLING_SEARCHES = 2  # in each source, for each surname of each sibling
MOST_PAGES = 3  # of the results of one search
SPELLING_SEARCHES = 2  # in each source, for each other spelling
PACING = timedelta(minutes=1)  # a source that waits longer than this between requests is resting, not pacing itself
log = logging.getLogger(__name__)

SOON = timedelta(minutes=30)  # a source back within this is waited for, before the next person gets a turn
LONGEST_STAY = timedelta(hours=2)  # with one person while nothing at all gets done
SOURCE_WAIT = "Waiting for a source to be ready again."
READS_FIRST = "Records found so far are read first."


@dataclass
class Job:
    """One search still to run, or one lead still to open, for one person."""

    connector: Connector
    query: Query | None = None
    sibling: Sibling | None = None
    lead: Any = None
    again: bool = False  # whether this search was run before, long enough ago to repeat it

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.connector.id, "search", self.query.key) if self.query else (
            self.connector.id, "lead", str(self.lead["id"]))

    @property
    def label(self) -> str:
        """How the action log will put it."""
        return (f"Search {self.connector.name} for {self.query.description}" if self.query
                else f"Open {self.lead['title']} on {self.connector.name}")


def _because(query: Query, why: str) -> Query:
    """A search with its true reason, since ``follow`` speaks of the judge."""
    return replace(query, description=query.description.replace("to settle a question", why))


class PlanningMixin(RequestsMixin, SearchingMixin, ReadingMixin):
    def _plan(self, connector: Connector, person: Known) -> list[Query]:
        """The searches of one source, or none when it can hold nothing on this person."""
        return self._safely(connector, [], connector.plan, person) if fitting.fits(connector, person) else []

    def _follow(self, connector: Connector, person: Known, wanted: list[Wanted]) -> list[Query]:
        """Its searches for the records named, of those it can hold."""
        return [q for w in wanted if self._holds(connector, person, w)
                for q in self._safely(connector, [], connector.follow, person, w)]

    def _research_one(self) -> bool:
        s = self.settings.get()
        self._waits = False
        self.tidy()
        waiting, justified = self._lines()
        for person_id, approved in justified.items():
            self._state(person_id, "settled" if approved else "review",
                        "" if approved else "Both parents are well supported and wait for your approval.")

        side = self._side_work(waiting)
        for person_id in self._order(waiting, side):
            if self.health.resting(("research", person_id)):
                continue
            self._here.item = "research", person_id
            self._stay = ""
            if (self._run_errand if person_id in side else self._research)(person_id, s):
                self._stuck = None
                self._settle_on(person_id)
                return True
            if self._waits:
                return False
            if self._stay:
                self._stuck = self._stuck or self.clock()
                if self.clock() - self._stuck < LONGEST_STAY:
                    self._settle_on(person_id)
                    return False
        self._stay = ""
        return False

    def _order(self, lines: list[int], side: list[int]) -> list[int]:
        """Everyone there is work for, in the order they are researched, each as far as possible before the next.

        The person under way comes first, then whoever is nearest to the starting person. Of those equally near, one
        whom one more good record may settle goes first. Repeating old searches waits until everyone had their turn.
        """
        focus, steps, close = self.db.get("focus"), self.review.steps(), self._close(lines)
        old = (self.clock() - timedelta(days=self.settings.get().recheck_days)).isoformat()
        searched = {r["person_id"] for r in self.db.all("SELECT DISTINCT person_id FROM search WHERE searched_at <= ?",
                                                        old)}
        far = max(steps.values(), default=0) + 1

        if self._full():  # until some are decided, only those with an open question are researched further
            asked = {p["child_id"] for p in self.db.all("SELECT DISTINCT child_id FROM proposal WHERE "
                                                        "status = 'pending'")}
            lines = [x for x in lines if x in asked]

        def rank(person_id: int) -> tuple[Any, ...]:
            again = person_id in searched and self._only_repeats(person_id, person_id in side)
            return again, person_id != focus, steps.get(person_id, far), person_id not in close

        return sorted([*lines, *side], key=rank)

    def _full(self) -> bool:
        """Whether as many suggested parents wait for the user as they want at once."""
        s = self.settings.get()
        here = self.review.everyone() if s.most_suggestions else set()
        waiting = sum(p["strength"] != "possible" for p in proposals.undecided(self.db, here, s.check_known)) \
            if s.most_suggestions else 0
        full = bool(s.most_suggestions) and waiting >= s.most_suggestions
        if full:
            self.blockers["suggestions"] = (f"{waiting} suggested parents wait for you. Until you decide on some, the "
                                            "agent only looks for more about the people they concern.")
        else:
            self.blockers.pop("suggestions", None)
        return full

    def _only_repeats(self, person_id: int, errand: bool) -> bool:
        if off_limits(self.db, person_id):
            return False
        first = next(self._jobs(self._subject_of(person_id, errand), self.settings.get(), errand=errand), None)
        return first is not None and first.again

    def _subject_of(self, person_id: int, errand: bool) -> Known:
        """What is known of someone, as their searches need it."""
        person = replace(known(self.db, person_id), seeking=not errand)
        if not errand:
            person.hints = self._hints(person_id)
        return person

    def _settle_on(self, person_id: int) -> None:
        """Stay with this person until nothing more can be done for them. A restart does not change who it is."""
        if self.db.get("focus") == person_id:
            return
        self.db.set("focus", person_id)
        log.info("Turning to %s", known(self.db, person_id).name)
        with self.db.tx() as conn:  # nobody else is being searched for any more
            conn.execute("UPDATE research SET reason = 'Its turn comes after the person being researched now.' WHERE "
                         "state = 'searching' AND person_id != ? AND reason IN ('', ?, ?)",
                         (person_id, SOURCE_WAIT, READS_FIRST))

    def _back_soon(self, connector: Connector) -> bool:
        """Whether a source that cannot be used now is worth waiting for."""
        held = self._held(connector)
        next_at = self.db.value("SELECT next_at FROM source_state WHERE source = ?", connector.id)
        back = [*([held[0]] if held else []), *([datetime.fromisoformat(next_at)] if next_at else [])]
        return max(back, default=self.clock()) <= self.clock() + SOON

    def _unweighed(self, person_id: int) -> bool:
        """Whether something found for this person can be read or weighed now, which may lead to further searches."""
        if self._can_read(person_id):
            return True
        if not any(x.person_id == person_id for x in self.targets()):
            return False  # nobody weighs records for them
        if self._able("check") and any(not self.health.resting(("compare", person_id, r["id"])) for r in self.db.all(
                "SELECT DISTINCT r.id FROM reading r JOIN lead l ON l.artifact_id = r.artifact_id WHERE "
                "l.person_id = ?1 AND NOT EXISTS (SELECT 1 FROM comparison c WHERE c.reading_id = r.id AND "
                "c.person_id = ?1)", person_id)):
            return True
        if not self._able("judge"):
            return False
        return any(not self.health.resting(("rule", p["id"], proposals.hearing(self.db, p)["docket"]))
                   for p in proposals.awaiting_judge(self.db, person_id, self.settings.get().check_known)) or any(
            q.status == "decide" and not q.ruling and not q.barred and (person_id, q.kind) not in self.unheard
            and not self.health.resting(("answer", person_id, q.kind)) for q in self.questions().get(person_id, []))

    def _stays(self, person: Known, soon: bool) -> bool:
        """Whether to wait with this person, rather than go on to the next. Sets why."""
        if soon:
            self._stay = f"Waiting for a source to be ready again, to go on with {person.name}."
        elif self._unweighed(person.id):
            self._stay = f"What was found for {person.name} is read and weighed before anyone else is researched."
        return bool(self._stay)

    def tidy(self) -> None:
        """Take away prepared searches and unopened finds that no longer have anything to tell, and readings begun of
        what is no longer there to be read."""
        for key in list(self._begun):
            kind, about, part = key  # the first page of a reading, or the version of what is read again
            if not (self.db.one("SELECT 1 FROM artifact WHERE id = ? AND status = 'new'", about) if kind == "read" else
                    self.db.one("SELECT 1 FROM reading WHERE id = ? AND version = ?", about, part)):
                self._begun.pop(key, None)
        fitting.tidy(self.db, self.registry)
        fitting.tidy_settled(self.db, self.registry, self.questions(), self._errands(),
                             self.settings.get().check_known)

    def _lines(self) -> tuple[list[int], dict[int, bool]]:
        """Whose parents are still sought, ancestors first and nearest first, and whose are settled.

        The second part tells whether both parents are in the tree for good, or proven and waiting for approval.
        """
        check = self.settings.get().check_known
        waiting, justified = [], {}
        for slot in self.targets():
            person_id: int = slot.person_id  # type: ignore[assignment]
            links = self.db.all("SELECT * FROM parent_link WHERE child_id = ?", person_id)
            if len(links) == 2 and all(is_settled(k, check) or k["strength"] == "proven" for k in links):
                justified[person_id] = all(is_settled(k, check) for k in links)
                continue
            waiting.append(person_id)
        return waiting, justified

    def _close(self, people: list[int]) -> set[int]:
        """Those with a probable claim, whom one more good record may settle."""
        return {r["child_id"] for r in self.db.all(
            "SELECT child_id FROM proposal WHERE strength = 'probable' AND status IN ('pending', 'approved')")
                } & set(people)

    def _state(self, person_id: int | None, state: str, reason: str) -> None:
        row = self.db.one("SELECT * FROM research WHERE person_id = ?", person_id)
        if row and row["state"] == state and row["reason"] == reason:
            return
        with self.db.tx() as conn:
            conn.execute("INSERT INTO research VALUES (?,?,?,?) ON CONFLICT (person_id) DO UPDATE SET "
                         "state = excluded.state, reason = excluded.reason",
                         (person_id, state, reason, row["worked_at"] if row else ""))
        if person_id:
            log.info("The research on %s is now “%s”. %s", known(self.db, person_id).name, state, reason)

    def _touch(self, person_id: int) -> None:
        with self.db.tx() as conn:
            conn.execute("INSERT INTO research VALUES (?, 'searching', '', ?) ON CONFLICT (person_id) DO UPDATE "
                         "SET state = 'searching', reason = '', worked_at = excluded.worked_at",
                         (person_id, self.clock().isoformat()))

    def _research(self, person_id: int, s: Any) -> bool:
        person = known(self.db, person_id)
        living = off_limits(self.db, person_id)
        later = held = soon = False
        waiting: dict[str, bool] = {}
        if not living:
            person.hints = self._hints(person_id)
            if strategy.outdated(self.db, person) and self._review_case(person):
                return True  # what was found may change what is worth looking for next
            for job in self._guided(person, s):
                if job.connector.id not in waiting:
                    waiting[job.connector.id] = self._held(job.connector) is not None
                if waiting[job.connector.id]:
                    held = True
                    soon = soon or self._back_soon(job.connector)
                    continue
                if not self._source_ready(job.connector):
                    later = True
                    soon = soon or self._back_soon(job.connector)
                    continue
                if self._must_wait(job):
                    self._state(person_id, "searching", READS_FIRST)
                    return False
                self._touch(person_id)
                self._work(person, job)
                return True
        # A source that is merely pacing itself will be back in seconds. One that is down may not, so ask meanwhile.
        if later and (living or not self._sources_down()):
            self._stays(person, soon)
            self._state(person_id, "searching", SOURCE_WAIT)
            return False
        if not living and self._review_case(person):
            return True
        if self._ask_for_records(person, living, s.open_requests):
            return True
        open_count = self.db.value("SELECT count(*) FROM request WHERE person_id = ? AND status = 'open'", person_id)
        unread, stays = self._unread(), not living and self._stays(person, soon)
        if open_count:
            what = "1 prepared search is" if open_count == 1 else f"{open_count} prepared searches are"
            state, reason = "waiting", f"{what} waiting for you."
        elif self._next_request(person, living):
            state, reason = "waiting", "More searches will be prepared once you finish some of the open ones."
        elif later:
            state, reason = "searching", "A source is not answering, so its searches will be tried again later."
        elif held or any(self._held(c) for c in self._allowed("assisted", person)):
            state, reason = "searching", "A source has reached the limits you set for it, so it goes on later."
        elif stays:
            state, reason = "searching", "What was found is being read and weighed."
        elif unread:
            state, reason = "waiting", "Records are waiting to be read."
        else:
            count = self.db.value("SELECT count(*) FROM search WHERE person_id = ?", person_id)
            state, reason = "unresolved", (f"Nothing is left to try after {count} searches. It reopens when a new "
                                           f"record arrives, and searches are repeated after "
                                           f"{s.recheck_days} days, then less often if they find nothing new. "
                                           f"{coverage.not_here(coverage.needs(person, self.registry))}").strip()
        before = self.db.value("SELECT state FROM research WHERE person_id = ?", person_id)
        self._state(person_id, state, reason)
        if state == "unresolved" and before != "unresolved":
            missing = self._missing(person_id).lower()
            verb = "are" if missing == "parents" else "is"
            self.db.log("agent", "unresolved", f"The {missing} of {person.name} {verb} unresolved for now. {reason}",
                        person_id=person_id)
        return False

    def _guided(self, person: Known, s: Any, *, ask: bool = True) -> Iterator[Job]:
        """The jobs for someone, with those a model chose first when the user lets it choose.

        Whatever goes wrong with the model, the usual order is kept, so it can only change what comes first.
        """
        usual = self._jobs(person, s)
        if not s.guided:
            yield from usual
            return
        first = list(islice(usual, guided.LOOKED_AT))
        basis = strategy.basis(self.db, person)
        made, chosen = self._chosen.get(person.id, ("", []))
        left = [k for k in chosen if any(j.key == k for j in first)] if made == basis else []
        if not left and ask and (picked := self._pick(person, first)):
            left = picked
            self._chosen[person.id] = basis, picked
        yield from (j for k in left for j in first if j.key == k)
        yield from (j for j in first if j.key not in left)
        yield from usual

    def _pick(self, person: Known, jobs: list[Job]) -> list[tuple[str, str, str]]:
        """Have a model choose among the next jobs. Empty when it need not, may not or cannot."""
        item = "guide", person.id
        options = guided.offered(j for j in jobs if self._source_ready(j.connector) and not self._held(j.connector))
        if len(options) < 2 or self._hold() is not Hold.NONE or self.health.resting(item):
            return []
        needs = coverage.needs(person, self.registry)
        living = maybe_living(self.db, person.id)
        asked, private = guided.prompt(self.db, person, self._facts(person, living), options, needs,
                                       {c.id: c.name for c in self.registry.connectors.values()})
        private |= living
        try:
            self._check("plan", private)
            if not self._model_ready("plan", private):
                return []
            self._doing(f"Choosing what to look for next about {person.name}", person.id)
            by = self._endpoint("plan", private)
            with self.actions.run("Review", guided.title(person), person.id) as action:
                chosen, why = guided.parse(self._consult(by, item, lambda: self.model.ask(
                    "plan", guided.SYSTEM, asked, private=private, endpoint_id=by)), len(options))
                action.detail = f"{options[chosen[0]].label}. {why}" if chosen else "It chose none of them"
        except (Later, NotAvailable) as exc:
            log.info("No model can choose the next search now: %s", exc)
            return []
        except ModelError as exc:
            log.warning("The model chose no search: %s", exc)
            self.health.set_aside(item)
            return []
        if not chosen:
            self.health.set_aside(item)  # an answer that is no choice would be the same again
        return [options[n].key for n in chosen]

    def _missing(self, person_id: int) -> str:
        """What is looked for: both parents, or the one the tree lacks."""
        roles = sought(self.db, person_id, self.settings.get().check_known)
        return roles[0].capitalize() if len(roles) == 1 else "Parents"

    def _review_case(self, person: Known) -> bool:
        """Once the usual searches are spent, have a model look at what was tried and suggest others."""
        item = "review", person.id
        if self.health.resting(item) or not self._model_ready("plan") or strategy.standing(self.db, person):
            return False
        if not (self.registry.ready("automatic") or self.registry.ready("assisted")):
            return False  # nowhere to look
        if self.db.one("SELECT 1 FROM lead l JOIN artifact a ON a.id = l.artifact_id WHERE l.person_id = ? "
                       "AND a.status = 'new'", person.id):
            return False  # what was found has yet to be read
        living = maybe_living(self.db, person.id)
        asked, private = strategy.prompt(self.db, person, self._facts(person, living))
        private |= living
        try:
            self._check("plan", private)
        except NotAvailable:
            return False
        self._here.item = item
        self._doing(f"Looking back over the search for {person.name}’s parents", person.id)
        heard = strategy.basis(self.db, person)
        try:
            by = self._endpoint("plan", private)
            reviewer = self.model.name("plan", by)
            with self.actions.run("Review", f"What else to try for the parents of {person.name}", person.id) as action:
                review = strategy.parse(self.db, person, self._consult(by, item, lambda: self.model.ask(
                    "plan", strategy.SYSTEM, asked, private=private, endpoint_id=by)))
                action.detail = f"{len(review['searches'])} suggestions"
        except Later:
            return False
        except ModelError as exc:
            log.warning("The search for the parents of %s could not be looked back over: %s", person.name, exc)
            self.health.set_aside(item)
            return False
        strategy.enter(self.db, person, heard, review, reviewer, private)
        return True

    def _must_wait(self, job: Job) -> bool:
        """Whether reading comes before this job. What would come after it waits as well, to keep to the order."""
        hold = self._hold()
        if wait := hold is Hold.ALL or (hold is Hold.SEARCHES and job.query is not None):
            self._waits = True
        return wait

    def _work(self, person: Known, job: Job) -> None:
        self._working = person.id, job.key
        log.info("Next for %s: %s%s", person.name, job.label, ", once more" if job.again else "")
        self._here.item = "job", person.id, job.key
        try:
            if job.query:
                self._search(job.connector, job.query, person, job.sibling)
            else:
                self._fetch(job.connector, job.lead, person)
        finally:
            self._working = None

    def _run_errand(self, person_id: int, s: Any) -> bool:
        """Look for a record that would settle a conflict or answer a question about someone whose parents are not being
        researched."""
        if off_limits(self.db, person_id):
            return False
        person, soon = self._subject_of(person_id, errand=True), False
        for job in self._jobs(person, s, errand=True):
            if not self._source_ready(job.connector) or self._held(job.connector):
                soon = soon or self._back_soon(job.connector)
                continue
            if self._must_wait(job):
                return False
            self._work(person, job)
            return True
        if self._ask_for_records(person, False, s.open_requests, errand=True):
            return True
        self._stays(person, soon)
        return False

    def _jobs(self, person: Known, s: Any, *, errand: bool = False) -> Iterator[Job]:
        """Everything the agent can still do by itself for one person, in the order it would do it."""
        repeats = []
        for job in self._all_jobs(person, s, errand):
            if self.health.resting(("job", person.id, job.key)):
                continue
            if job.again:
                repeats.append(job)  # what was never tried comes first
            else:
                yield job
        yield from repeats

    def _all_jobs(self, person: Known, s: Any, errand: bool) -> Iterator[Job]:
        sources = self._sources("automatic", person)
        by_id = {c.id: c for c in sources}

        def tries(source: str, *key: str) -> int:
            return self.health.tries((person.id, (source, *key)))

        def follow(rows: list[Any]) -> Iterator[Job]:
            for lead in sorted(rows, key=lambda x: tries(x["source"], "lead", str(x["id"]))):
                if lead["source"] in by_id:
                    yield Job(by_id[lead["source"]], lead=lead)

        promising, doubtful = leads.ranked(self.db, person)
        yield from follow(promising)
        # A search that keeps finding nothing new is repeated less and less often.
        before = self.db.all("SELECT * FROM search WHERE person_id = ?", person.id)
        ever = {(r["source"], r["key"]) for r in before}
        done = {(r["source"], r["key"]) for r in before
                if datetime.fromisoformat(r["searched_at"]) > self.clock() - timedelta(
                    days=max(s.recheck_days, min(s.recheck_days * 2 ** min(r["barren"], 9), LONGEST_RECHECK)))}

        # Where a search had more to give, its next page comes after everything else, unless it only found strangers.
        strangers = leads.spent(self.db, person.id)
        more = {(r["source"], r["key"]) for r in before if r["more"] and r["id"] not in strangers}
        deeper: list[tuple[Connector, Query, Sibling | None]] = []

        def fresh(connector: Connector, queries: list[Query], sibling: Sibling | None = None) -> Iterator[Job]:
            # One search the source keeps choking on must not hold up the others.
            for q in sorted(queries, key=lambda q: tries(connector.id, "search", q.key)):
                if (connector.id, q.key) not in done:
                    done.add((connector.id, q.key))
                    yield Job(connector, q, sibling, again=(connector.id, q.key) in ever)
                if (connector.id, q.key) in more and q.page < MOST_PAGES:
                    more.discard((connector.id, q.key))
                    deeper.append((connector, q.next_page(), sibling))

        def pages() -> Iterator[Job]:
            while deeper:
                c, q, sibling = deeper.pop(0)
                yield from fresh(c, [q], sibling)

        # What the judge asked for comes before the usual searches, whichever source holds it.
        wanted = self._wanted(person)
        for c in sources:
            yield from fresh(c, self._follow(c, person, wanted))
        # What would answer the other questions comes after the parents, whose records often answer those as well.
        others = [w for w in self._asked().get(person.id, []) if not any(same_record(w.key, x.key) for x in wanted)]

        def answers() -> Iterator[Job]:
            for c in sources:
                yield from fresh(c, [_because(q, "to answer an open question")
                                     for q in self._follow(c, person, others)])

        if errand:
            yield from answers()
            if person.id in self._asked():  # the usual searches may tell more of them, though not to find their parents
                for n in range(len(person.by_surname())):
                    for c in sources:
                        yield from fresh(c, [replace(q, description=f"{q.description}, to learn more about them")
                                             for p in _named(c, person)[n:n + 1] for q in self._plan(c, p)])
            yield from pages()
            yield from follow(doubtful)
            return
        # Every source under a woman's married name, then every source under her maiden name.
        for n in range(len(person.by_surname())):
            for c in sources:
                yield from fresh(c, [q for p in _named(c, person)[n:n + 1] for q in self._plan(c, p)])
        for other in spellings.learned(self.db, person):
            for c in sources:
                yield from fresh(c, [replace(q, description=f"{q.description}, as a record of the family spells it")
                                     for q in self._plan(c, other)[:SPELLING_SEARCHES]])
        for sibling in siblings.find(self.db, person)[:MOST_SIBLINGS]:
            for c in [] if sibling.off_limits else sources:
                yield from fresh(c, self._sibling_queries(c, person, sibling), sibling)
        suggested = self._suggested(person)
        for w in suggested:
            for c in sources:
                yield from fresh(c, [_because(q, "suggested on looking back") for q in self._follow(c, person, [w])])
        for other in strategy.spellings(person, suggested):
            for c in sources:
                yield from fresh(c, [replace(q, description=f"{q.description}, a spelling suggested on looking back")
                                     for q in self._plan(c, other)[:SPELLING_SEARCHES]])
        yield from answers()
        yield from pages()
        yield from follow(doubtful)

    def queue(self) -> list[dict[str, Any]]:
        """The searches and leads waiting their turn, soonest first, as things stand now.

        Nothing is stored: this is worked out from the same jobs the agent picks from, so it cannot fall out of step.
        One person is finished before the next. What a resting source holds up comes last of a person's work, or last
        of all when the agent will not wait for that source. Repeated searches come after everything never tried.
        """
        s = self.settings.get()
        resting: dict[str, Any] = {r["source"]: r for r in self.db.all("SELECT * FROM source_state")
                                     if r["next_at"] and datetime.fromisoformat(r["next_at"]) > self.clock() + PACING}
        for c in self.registry.ready("automatic"):
            if over := self._held(c):
                resting[c.id] = {"next_at": over[0].isoformat(), "error": over[1]}
        turns = []
        lines = self._lines()[0]
        errands = self._side_work(lines)
        until = (self.clock() + SOON).isoformat()
        for order, person_id in enumerate(self._order(lines, errands)):
            if off_limits(self.db, person_id):
                continue
            errand = person_id in errands
            person = self._subject_of(person_id, errand)
            for n, job in enumerate(self._jobs(person, s, errand=True) if errand else
                                    self._guided(person, s, ask=False)):
                if self._working == (person_id, job.key):
                    continue
                rest = resting.get(job.connector.id)
                turns.append((rest is not None and rest["next_at"] > until, job.again, order, rest is not None, n, {
                    "person_id": person_id, "person": person.name, "source": job.connector.name,
                    "label": job.label, "resting_until": rest["next_at"] if rest else "",
                    "error": rest["error"] if rest else ""}))
        return [job for *_, job in sorted(turns, key=lambda x: x[:5])]

    def _sibling_queries(self, connector: Connector, person: Known, sibling: Sibling) -> list[Query]:
        """The best few searches for a sibling, kept apart from the person's own by their keys."""
        # Leave out what the person's own searches cover, such as one for books about a shared surname.
        mine = {q.key for p in _named(connector, person) for q in self._safely(connector, [], connector.plan, p)}
        fresh = [q for p in _named(connector, sibling.known)
                 for q in [q for q in self._plan(connector, p) if q.key not in mine][:SIBLING_SEARCHES]]
        return [replace(q, key=f"sibling|{sibling.key}|{q.key}",
                           description=f"{q.description}, sibling of {person.name}") for q in fresh]

    def _hints(self, person_id: int) -> list[tuple[str, str, int | None]]:
        rows = self.db.all(
            "SELECT DISTINCT rp.given, rp.surname, rp.death_date, rp.flags, "
            "CASE WHEN rp.id = e.mother_rp THEN h.surname END AS married FROM evidence e "
            "JOIN proposal p ON p.id = e.proposal_id JOIN record_person rp ON rp.id IN (e.father_rp, e.mother_rp) "
            "LEFT JOIN record_person h ON h.id = e.father_rp "
            "WHERE p.child_id = ? AND p.status IN ('pending', 'approved')", person_id)
        # A mother's obituary carries her married name, so that comes before the maiden name.
        return list(dict.fromkeys((r["given"], s, years(on_page(r, "death_date"))[0])
                                  for r in rows for s in (r["married"], r["surname"]) if s))

    def _allowed(self, mode: str, person: Known) -> list[Connector]:
        """Sources that are on, and that the user lets be used for this person."""
        chosen = self.settings.get().sources
        return [c for c in self.registry.ready(mode) if limits.for_whom(self.db, chosen.get(c.id), person.id)]

    def _open(self, mode: str, person: Known) -> list[Connector]:
        """The same without prepared searches past the limits the user set. The agent's own wait their turn instead."""
        return [c for c in self._allowed(mode, person) if mode == "automatic" or not self._held(c)]

    def _sources(self, mode: str, person: Known, record: str = "") -> list[Connector]:
        """The same in the order to try them: the user's own, or by what has paid off."""
        found = self._open(mode, person)
        mine = self.settings.get().source_order == "mine"
        return found if mine else self.payoff.order(found, person, record)
