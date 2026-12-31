"""The routes of the web app, one module for each area. ``Context`` is what they share."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from pydantic import ValidationError

from .. import tree
from ..names import full
from ..sign_in import SignIn

if TYPE_CHECKING:
    from ..app import Services


class Context:
    """The app's services and the login check, with the helpers that more than one area uses."""

    def __init__(self, services: Services, sign_in: SignIn) -> None:
        self.s = services
        self.db = services.db
        self.review = services.agent.review
        self.sign_in = sign_in
        self.login = sign_in.login
        self.choosing = threading.Lock()  # two quick clicks must not undo each other

    def row(self, sql: str, *args: Any) -> Any:
        found = self.db.one(sql, *args)
        if found is None:
            raise HTTPException(404, "That no longer exists.")
        return found

    def tree_people(self, which: str = "active") -> set[int] | None:
        """The people of the active tree, or None for everyone."""
        return None if which == "all" else tree.members(self.db, tree.root_id(self.db))

    def person_name(self, person_id: int | None) -> str:
        p = self.db.one("SELECT given, surname FROM person WHERE id = ?", person_id) if person_id else None
        return full(p["given"], p["surname"]) if p else ""

    def apply_settings(self, changes: dict[str, Any]) -> Any:
        try:
            return self.s.settings.update(changes)
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = str(problem["loc"][-1]).replace("_", " ") + ": " if problem["loc"] else ""
            raise HTTPException(422, where + problem["msg"].removeprefix("Value error, ")) from exc
