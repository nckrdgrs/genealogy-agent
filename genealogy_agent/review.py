"""What the tree implies about itself, worked out again only when something in the tree has changed."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from . import conflicts, deductions, estimates, questions, tree
from .db import Database


class Review:
    """Shared by the agent, which asks at every step, and the screens, which ask every few seconds."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._lock = threading.RLock()
        self._answers: dict[str, tuple[Any, Any]] = {}  # each answer, and the state of the tree it was made from

    def _get(self, question: str, work: Callable[[], Any], *more: Any) -> Any:
        # The state is read first, so a change made meanwhile is noticed the next time.
        state = self.db.value("SELECT max(id) FROM change"), tree.root_id(self.db), *more
        with self._lock:
            held = self._answers.get(question)
            if held is None or held[0] != state:
                held = self._answers[question] = (state, work())
            return held[1]

    def everyone(self) -> set[int]:
        """The people of the active tree."""
        return self._get("everyone", lambda: tree.members(self.db, tree.root_id(self.db)))

    def family(self) -> deductions.Family:
        return self._get("family", lambda: deductions.Family(self.db))

    def conflicts(self, trees: str = "active") -> list[conflicts.Conflict]:
        return self._get(f"conflicts {trees}", lambda: conflicts.find(
            self.db, None if trees == "all" else self.everyone(), self.family()))

    def deductions(self, about: str = "start") -> list[deductions.Conclusion]:
        def work() -> list[deductions.Conclusion]:
            root, everyone = tree.root_id(self.db), self.everyone()
            return deductions.waiting(self.db, self.family(), [root] if about == "start" and root else
                                      sorted(everyone), everyone)
        return self._get(f"deductions {about}", work)

    def steps(self) -> dict[int, int]:
        """How many ties lie between the starting person and each of the others."""
        def work() -> dict[int, int]:
            root, family = tree.root_id(self.db), self.family()
            return family.steps(root) if root else {}
        return self._get("steps", work)

    def estimates(self) -> dict[int, list[estimates.Estimate]]:
        """Estimates for everyone who has any, whichever tree they are in."""
        return self._get("estimates", lambda: estimates.find(self.db, self.family()))

    def questions(self, generations: int) -> dict[int, list[questions.Question]]:
        """The questions about the active tree's ancestors and those the user added, by person."""
        # Readings, rulings and interrogations matter here too. Each leaves a sighting or an event.
        seen = self.db.value("SELECT max(id) FROM sighting"), self.db.value("SELECT max(id) FROM event")
        return self._get("questions", lambda: {x: questions.of(self.db, x) for x in questions.people(
            self.db, generations, tree.root_id(self.db))}, generations, *seen)
