"""Choosing the model for a job, and asking it."""

from __future__ import annotations

import logging
from collections.abc import Callable, Hashable
from typing import Any

from .. import leads
from ..judgetest import fingerprint
from ..llm import ModelError, NotAvailable
from ..tree import Known, known, maybe_living
from .base import AgentBase, Later

log = logging.getLogger(__name__)


class ModelsMixin(AgentBase):
    def _choices(self, purpose: str) -> list[str]:
        """The models that may do a job, first choice first."""
        s = self.settings.get()
        main, spare = {
            "read": (s.reading_endpoint, s.reading_backup),
            "judge": (s.judge_endpoint or s.reasoning_endpoint, s.judge_backup or s.reasoning_backup),
        }.get(purpose, (s.reasoning_endpoint, s.reasoning_backup))
        return list(dict.fromkeys([main, *([spare] if spare else [])]))

    def _spares(self) -> set[str]:
        s = self.settings.get()
        return {s.reading_backup, s.reasoning_backup, s.judge_backup} - {""}

    def _barred(self, purpose: str, endpoint: str, private: bool, pictures: bool = False) -> NotAvailable | None:
        """Why a model may not do some work: privacy, prices, the monthly limit, images, or because there is none."""
        try:
            self.model.check(purpose, private=private, endpoint_id=endpoint, pictures=pictures)
        except NotAvailable as exc:
            return exc
        if purpose == "judge" and (why := self._unfit(endpoint)):
            return NotAvailable(why)
        return None

    def _unfit(self, endpoint: str) -> str:
        """Why a model may not decide yet: it has not shown in a test that it can tell people of one name apart."""
        s = self.settings.get()
        chosen = s.chosen(endpoint) if endpoint else None
        return "" if self.judges is None or s.untested_judge or chosen is None else self.judges.why_not(chosen)

    def _test_judges(self) -> bool:
        """Test the models that are to decide, once there is something to decide. One that failed is left alone."""
        s = self.settings.get()
        if self.judges is None or s.untested_judge or not self._to_decide():
            return False
        for ref in dict.fromkeys([*self._choices("judge"), s.second_judge_endpoint]):
            chosen = s.chosen(ref) if ref else None
            item = "judge test", ref, fingerprint()
            if chosen is None or not self.judges.due(chosen) or self.health.resting(item) or (
                    self.model.share_spent(ref)) or self.judges.busy:
                continue
            self.health.set_aside(item)  # a test that breaks off is tried again later
            try:
                self.judges.start(chosen)
            except ModelError as exc:
                log.info("%s cannot be tested now: %s", ref, exc)
                continue
            self.db.log("agent", "ruling", f"Testing whether {chosen.model} can decide, before it does")
            return True
        return False

    def _check(self, purpose: str, private: bool, pictures: bool = False) -> None:
        """Raise NotAvailable when no model may do this, with the reason of the first choice."""
        reasons = [self._barred(purpose, x, private, pictures) for x in self._choices(purpose)]
        if all(reasons):
            raise reasons[0]  # type: ignore[misc]

    def _endpoint(self, purpose: str, private: bool = False, pictures: bool = False) -> str:
        """The model to do a job now: the first that is allowed to and is up. Each one rests by itself when it fails."""
        choices = self._choices(purpose)
        allowed = [x for x in choices if not self._barred(purpose, x, private, pictures)] if len(
            choices) > 1 else choices
        return next((x for x in allowed if self.health.ready(x) and not self.model.share_spent(x)),
                    (allowed or choices)[0])

    def _model_ready(self, purpose: str, private: bool = False, pictures: bool = False) -> bool:
        endpoint = self._endpoint(purpose, private, pictures)
        if spent := self.model.share_spent(endpoint):
            self.blockers["budget"] = spent
            return False
        self.blockers.pop("budget", None)
        return self.health.ready(endpoint)

    def _consult[T](self, endpoint: str, item: Hashable, work: Callable[[], T]) -> T:
        """Have a model do some work. Raises Later when its endpoint is the trouble, which then rests."""
        try:
            with self._turns[endpoint]:
                log.debug("It is the turn of %s, on %s", endpoint, item)
                result = work()
        except ModelError as exc:
            if not exc.temporary:
                raise
            log.warning("%s could not work on %s: %s", endpoint, item, exc)
            self._here.fell_back = any(x != endpoint and self.health.ready(x) for x in self._spares())
            if self.health.failed(endpoint, item, spare=self._here.fell_back):
                tries = self.health.tries(item)
                raise ModelError(f"It failed {tries} times while other work succeeded. {exc}") from exc
            self.blockers[f"model {endpoint}"] = str(exc)
            raise Later(str(exc)) from exc
        self.health.worked(endpoint, item)
        self.blockers.pop(f"model {endpoint}", None)
        return result

    def _quick_answer(self, purpose: str, system: str, asked: str, private: bool,
                      images: list[bytes] | None = None) -> dict[str, Any]:
        """What the small model says, or nothing when there is none, it may not, or it fails. No work waits for it."""
        return self._aside(self.settings.get().small_endpoint, ("quick", purpose), purpose, system, asked, private,
                           images)

    def _aside(self, endpoint: str, item: Hashable, purpose: str, system: str, asked: str, private: bool,
               images: list[bytes] | None = None) -> dict[str, Any]:
        """Ask a model the work can do without."""
        return self._extra(endpoint, item, purpose, private, lambda: self.model.ask(
            purpose, system, asked, images, private=private, endpoint_id=endpoint), bool(images))

    def _extra[V](self, endpoint: str, item: Hashable, purpose: str, private: bool, work: Callable[[], dict[str, V]],
                  pictures: bool = False) -> dict[str, V]:
        """Do work with a model that can be done without. Its trouble is noted, and the answer is then empty."""
        if (not endpoint or self._barred(purpose, endpoint, private, pictures) or not self.health.ready(endpoint)
                or self.model.share_spent(endpoint)):
            return {}
        try:
            return self._consult(endpoint, item, work)
        except (ModelError, NotAvailable, Later) as exc:
            log.info("%s gave no answer: %s", endpoint, exc)
            return {}

    def _screen_leads(self) -> bool:
        """Have a decision model or the small one look through a pile of leads. Unlikely ones are opened last, never
        dropped."""
        s = self.settings.get()
        sorter = s.sorting_endpoint
        if not (sorter or s.small_endpoint) or not (found := leads.unscreened(self.db)):
            return False
        person, rows = known(self.db, found[0]), found[1]
        private = maybe_living(self.db, person.id)
        look = f"Look through {len(rows)} search results for {person.name}"
        with self.actions.run("Discovery", look, person.id) as action:
            facts = self._facts(person, private)
            state, questions = leads.to_sort(facts, rows)
            answer = leads.sorted_out(self._extra(sorter, ("sort", person.id), "plan", private, lambda: (
                self.model.decide("plan", state, questions, leads.SORT_MEANS, private=private, endpoint_id=sorter))))
            answer = answer or self._quick_answer("plan", leads.SYSTEM, leads.question(facts, rows), private)
            count = leads.screened(self.db, rows, answer)
            action.detail = f"{count} look like someone else" if answer else "No model gave an answer"
        return True

    def _to_decide(self) -> bool:
        raise NotImplementedError  # in RulingMixin

    def _facts(self, person: Known, private: bool = False) -> list[str]:
        raise NotImplementedError  # in ComparingMixin
