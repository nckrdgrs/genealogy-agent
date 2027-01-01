"""Ruling on claims, advising on conflicts and answering open questions."""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

from .. import absence, advice, candidates, court, proposals, questions, reopen, siblings, track
from ..court import Wanted
from ..llm import ModelError, NotAvailable
from ..tree import Known, known, maybe_living
from .base import Later
from .comparing import ComparingMixin

log = logging.getLogger(__name__)


class RulingMixin(ComparingMixin):
    def _rule_one(self) -> bool:
        if self.judges and self.judges.busy:
            return False  # what the test shows decides who may answer
        check = self.settings.get().check_known
        for slot in self.targets():
            for claim in proposals.awaiting_judge(self.db, slot.person_id, check):  # type: ignore[arg-type]
                if self._rule(claim):
                    return True
            if self._distrust(slot.person_id, check):  # type: ignore[arg-type]
                return True
        if self._model_ready("judge"):
            for slot in self.targets():
                for claim in proposals.heard_by_rules(self.db, slot.person_id, check):  # type: ignore[arg-type]
                    if self._rule(claim, again=True):
                        return True
        self.blockers.pop("appeals", None)
        # The user asked for these by name, so they are heard whichever tree the person is in.
        return any(self._rule(claim) for claim in proposals.appealed(self.db))

    def _to_decide(self) -> bool:
        """Whether anything waits for a model that decides: parents, a conflict or another question."""
        return proposals.any_open(self.db) or any(x.kind in advice.ADVISED for x in self.review.conflicts()) or any(
            q.status == "decide" for asked in self.questions().values() for q in asked)

    def _distrust(self, person_id: int, check: bool) -> bool:
        """Take back what a model found well supported before it had shown that it can decide."""
        if self.judges is None or self.settings.get().untested_judge:
            return False
        # Whoever may decide now is trusted, or an answer would be taken back and given again without end.
        trusted = self.judges.passed() | {self.model.name("judge", x) for x in self._choices("judge")
                                          if not self._barred("judge", x, False)}
        for claim in proposals.judged_by_others(self.db, person_id, trusted, check):
            heard = proposals.hearing(self.db, claim)
            why = "The model that answered this before has not passed Test deciding, so the fixed rules decided."
            if proposals.rule(self.db, claim["id"], heard, court.by_rules(
                    heard["rows"], heard["strength"], heard["steps"], why), court.BY_RULES):
                return True  # one that has passed hears it again after this
        return False

    def _rule(self, claim: Any, *, again: bool = False) -> bool:
        """Put a claim before the judge. The rules of evidence rule alone when no model may hear it.

        On appeal only a judge will do, because a ruling by the rules alone would replace a better one. The same goes
        for hearing a claim ``again`` that the rules decided while there was no judge.
        """
        appeal = proposals.open_appeal(self.db, claim["id"])
        due = claim["status"] == "pending" and proposals.standing_ruling(self.db, claim) is None
        self._here.item = "rule", claim["id"]
        heard = proposals.hearing(self.db, claim)
        item = self._here.item = "rule", claim["id"], heard["docket"]
        if self.health.resting(item) and not appeal:
            return False
        child = known(self.db, claim["child_id"], apart=True)
        rows = heard["rows"]
        why, ruling, judge = "", None, court.BY_RULES
        failed = False  # whether a judge that should be able to rule did not
        problem = ""  # what kept a judge from hearing it, for an appeal
        waits = False  # whether the appeal can still be heard later
        if not court.records(rows):
            problem = "Only secondhand sources are left."
            why = "No model was asked, because secondhand sources alone cannot prove parents."
        elif not all(r["ai_allowed"] for r in rows):
            problem = "No model may see some of this evidence."
            why = "No model may see some of this evidence, so the rules of evidence decided."
        elif not self._model_ready("judge", private := self._private_claim(child, rows)):
            return False
        else:
            facts = [f"Name: {child.name}"] + [
                f"{f['type'].capitalize()}: {', '.join(x for x in (f['date'], f['place']) if x)}" for f in self.db.all(
                    "SELECT type, date, place FROM fact WHERE person_id = ? AND set_aside = 0 "
                    "AND status != 'provisional' LIMIT 12",
                    child.id)]
            asked = court.prompt(heard["child"], heard["claim"], facts, rows, heard["rivals"], heard["open_steps"],
                                 appeal["grounds"] if appeal else "",
                                 absence.told(absence.lines(self.db, child, self.registry.connectors)),
                                 candidates.told(candidates.find(self.db, child), rows, child.name))
            if again and self._no_judge(private):
                return False
            if appeal and (barred := self._no_judge(private)):
                waits = True
                self.blockers["appeals"] = f"A second look you asked for is waiting. {barred}"
                if not due:
                    return False
            doing = "Taking a second look at" if appeal and not waits else "Weighing the evidence on"
            self._doing(f"{doing} the parents of {child.name}", child.id)
            try:
                self._check("judge", private)
                by = self._endpoint("judge", private)
                name = self.model.name("judge", by)
                with self.actions.run("Ruling", f"{heard['claim']} as the parents of {child.name}", child.id) as action:
                    ruling = court.parse(self._consult(by, item, lambda: self.model.ask(
                        "judge", court.JUDGE_SYSTEM, asked, private=private, endpoint_id=by)), len(rows))
                    action.detail = ruling["verdict"].capitalize()
                judge = name
                ruling = self._second_opinion(claim, child, heard, ruling, judge, asked, private, by)
            except Later:
                return False
            except NotAvailable as exc:
                problem, failed = str(exc), not self._no_judge(private)
                why = f"No model could weigh this, so the fixed rules decided. {exc}"
            except ModelError as exc:
                problem, failed = str(exc), True
                why = f"The model gave no answer, so the fixed rules decided. {exc}"
        if ruling:
            if not proposals.rule(self.db, claim["id"], heard, ruling, judge, appeal):
                log.info("The evidence on %s changed meanwhile, so the answer is dropped", heard["claim"])
            return True
        log.info("No model answered on %s as the parents of %s. %s", heard["claim"], child.name, why or problem)
        if failed and not waits:
            self.health.set_aside(item)  # a judge that just failed on this is not asked again at once
        if again:
            return False
        if due:
            ruling = court.by_rules(rows, heard["strength"], heard["steps"], why)
            proposals.rule(self.db, claim["id"], heard, ruling, judge)
        if appeal and not waits:
            proposals.dismiss(self.db, claim, appeal, problem)
        return True

    def _second_opinion(self, claim: Any, child: Known, heard: dict[str, Any], ruling: dict[str, Any], judge: str,
                        asked: str, private: bool, first: str) -> dict[str, Any]:
        """Have another judge hear a claim that was justified on little. Only its doubts count."""
        second, rows = self.settings.get().second_judge_endpoint, heard["rows"]
        if not second or second == first or ruling["verdict"] != "justified":
            return ruling
        if not court.close_call(rows, heard["rivals"]) and not track.shaky(
                self.db, judge, {r["record_type"] for r in court.records(rows)}):
            return ruling
        with self.actions.run("Ruling", f"A second opinion on {heard['claim']} as the parents of {child.name}",
                              child.id) as action:
            answer = self._aside(second, ("second", claim["id"]), "judge", court.JUDGE_SYSTEM, asked, private)
            if not answer:
                action.detail = "The second model did not reply, so the first answer stands"
                return ruling
            said = court.parse(answer, len(rows))
            action.detail = said["verdict"].capitalize()
        return court.together(ruling, said, self.model.name("judge", second))

    def _private_claim(self, child: Known, rows: list[Any]) -> bool:
        """Whether the testimony touches someone who may be living."""
        dead = {"", *(x.known.name for x in siblings.find(self.db, child) if not x.living)}
        return maybe_living(self.db, child.id) or any(r["sibling"] not in dead for r in rows) or any(
            self.db.value("SELECT mentions_living FROM artifact WHERE id = ?", r["doc_id"]) for r in rows)

    def _no_judge(self, private: bool) -> str:
        """Why no judge may be asked now, or empty. Asked before an appeal, so a waiting one does not fill the log."""
        try:
            self._check("judge", private)
        except NotAvailable as exc:
            return str(exc)
        return ""

    def _doubt_one(self) -> bool:
        """Notice when something new speaks against parents the user approved. Looked at only after a change."""
        state = self.db.value("SELECT max(id) FROM change")
        if self._doubted == state:
            return False
        found = reopen.look(self.db)
        self._doubted = state
        return found

    def _advise_one(self) -> bool:
        """Find what speaks to the open conflicts of the active tree, and have the judge advise on them."""
        waiting = [x for x in self.review.conflicts() if x.kind in advice.ADVISED]
        if self._heard != (keys := [x.key for x in waiting]):
            advice.forget(self.db, waiting)
            self._heard = keys
        if advice.hear(self.db, waiting):
            return True
        unadvised: dict[str, str] = {}
        for x in waiting:
            case = advice.case(self.db, x)
            if advice.standing(self.db, x, case.heard):
                continue
            if not case.allowed:
                unadvised[x.key] = "No model may see some of these sources."
                continue
            try:
                self._check("judge", case.private)
            except NotAvailable as exc:
                unadvised[x.key] = str(exc)
                continue
            if not self._model_ready("judge", case.private):
                break
            item = "advise", x.key
            if self.health.resting(item):
                continue
            self._here.item = item
            self._doing(f"Weighing a conflict: {x.title}", x.people[0])
            try:
                by = self._endpoint("judge", case.private)
                judge = self.model.name("judge", by)
                with self.actions.run("Advice", x.title, x.people[0]) as action:
                    given = advice.parse(self._consult(by, item, partial(
                        self.model.ask, "judge", advice.SYSTEM, case.prompt, private=case.private, endpoint_id=by)), x)
                    action.detail = f"Most likely {x.pick}: {given['side']['text']}" if given["side"] else "Not sure"
            except Later:
                break
            except NotAvailable as exc:
                unadvised[x.key] = str(exc)
                continue
            except ModelError as exc:
                given = {"side": None, "justification": f"The model could not weigh this. {exc}",
                         "leads": advice.by_rules(x)}
                log.warning("The conflict “%s” could not be weighed: %s", x.title, exc)
            advice.enter(self.db, x, case.heard, given, judge)
            return True
        self.unadvised = unadvised
        return False

    def questions(self) -> dict[int, list[questions.Question]]:
        return self.review.questions(self.settings.get().generations)

    def _answer_one(self) -> bool:
        """Find what records say to the open questions, and have the judge rule on the answers."""
        if questions.look(self.db, self.questions()):
            return True
        unheard: dict[tuple[int, str], str] = {}
        for person_id, asked in self.questions().items():
            for q in asked:
                if q.status != "decide" or q.ruling:
                    continue
                if q.barred:
                    unheard[person_id, q.kind] = q.barred
                    continue
                private = questions.private(self.db, q)
                try:
                    self._check("judge", private)
                except NotAvailable as exc:
                    unheard[person_id, q.kind] = str(exc)
                    continue
                if not self._model_ready("judge", private):
                    return False
                item = "answer", person_id, q.kind
                if self.health.resting(item):
                    continue
                self._here.item = item
                self._doing(f"Weighing the answers: {q.title}", person_id)
                try:
                    by = self._endpoint("judge", private)
                    judge = self.model.name("judge", by)
                    with self.actions.run("Ruling", q.title, person_id) as action:
                        asking = questions.prompt(
                            self.db, q, living=private or not self.settings.get().withhold_living)
                        ruling = questions.parse(self._consult(
                            by, item, partial(
                                self.model.ask, "judge", questions.SYSTEM, asking, private=private, endpoint_id=by)), q)
                        action.detail = "; ".join(
                            f"{a.text}: {court.PLAIN[ruling['verdicts'][str(a.id)]]}" for a in q.answers)[:400]
                except Later:
                    return False
                except NotAvailable as exc:
                    unheard[person_id, q.kind] = str(exc)
                    continue
                except ModelError as exc:
                    ruling = questions.parse({"justification": f"The model gave no answer. {exc}"}, q)
                    log.warning("No answer to “%s”: %s", q.title, exc)
                questions.rule(self.db, q, ruling, judge)
                return True
        self.unheard = unheard
        return False

    def _asked(self) -> dict[int, list[Wanted]]:
        """The records that would answer the open questions, by whose they are."""
        found = {x: questions.wanted(asked) for x, asked in self.questions().items()}
        return {x: records for x, records in found.items() if records}

    def _side_work(self, lines: list[int]) -> list[int]:
        """People whose parents are not being sought, but who have a conflict to settle or a question to answer."""
        return [x for x in dict.fromkeys([*self._errands(), *self._asked()]) if x not in lines]

    def _errands(self, about: int | None = None) -> dict[int, list[Wanted]]:
        """The records that would settle the open conflicts, by whose they are. Only one person's if asked."""
        found: dict[int, list[Wanted]] = {}
        for x in self.review.conflicts():
            if x.kind in advice.ADVISED and about in (None, *x.people):
                for person_id, wanted in advice.wanted(self.db, x, no_judge=x.key in self.unadvised).items():
                    found.setdefault(person_id, []).extend(wanted)
        return found
