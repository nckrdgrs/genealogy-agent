"""The routes of the web app, one module for each area. ``Context`` is what they share."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from pydantic import ValidationError

from .. import proposals, relatives, tree
from ..artifacts import ArtifactError
from ..connectors.base import Connector, Lead
from ..dates import DateParseError, parse_date
from ..db import UNDOABLE, now
from ..forms import Closed, LinkIn, NamedIn, PersonIn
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

    def public_id(self, person_id: int | None) -> str:
        return self.db.value("SELECT uid FROM person WHERE id = ?", person_id) or "" if person_id else ""

    def tree_uid(self, tree_id: int) -> str:
        return str(self.db.value("SELECT uid FROM tree WHERE id = ?", tree_id))

    def asset_id(self, artifact_id: int) -> str:
        return str(self.db.value("SELECT asset_id FROM artifact WHERE id = ?", artifact_id))

    def shown_tree(self, t: Any) -> dict[str, Any] | None:
        return {**dict(t), "treeId": t["uid"]} if t else None

    def stored(self, artifact_id: int) -> dict[str, Any]:
        """The answer once a record is saved, which leads to its page."""
        return {"id": artifact_id, "assetId": self.asset_id(artifact_id)}

    def latest(self) -> int:
        return self.db.value("SELECT max(id) FROM event") or 0

    def decided(self, before: int, **more: Any) -> dict[str, Any]:
        """The answer once you have decided something, with the entry in History that undoes it."""
        kinds = ",".join("?" for _ in UNDOABLE)
        made = self.db.value(f"SELECT max(id) FROM event WHERE id > ? AND actor = 'you' AND kind IN ({kinds})",
                             before, *UNDOABLE)
        return {"ok": True, "undo": made, **more}

    def add_person(self, c: Any, body: PersonIn, source: str = "Entered by you",
                   record_person: int | None = None) -> int:
        if not (body.given.strip() or body.surname.strip()):
            raise HTTPException(422, "Give at least one name.")
        living = "no" if body.death_date or body.death_place else body.living
        pid = c.insert("person", given=body.given.strip(), surname=body.surname.strip(), sex=body.sex, living=living,
                       status="confirmed", origin="you", created_at=now())
        for kind in ("birth", "death"):
            date, place = getattr(body, f"{kind}_date").strip(), getattr(body, f"{kind}_place").strip()
            if date or place:
                self.check_date(date)
                c.insert("fact", person_id=pid, type=kind, date=date, place=place, source=source,
                         status="confirmed", record_person_id=record_person)
        return pid

    def check_date(self, date: str) -> None:
        if date:
            try:
                parse_date(date)
            except DateParseError as exc:
                raise HTTPException(422, f"The date “{date}” was not understood. Try 12 Mar 1842, 1842 or "
                                         "abt 1842.") from exc

    def recheck(self, person_id: int) -> None:
        with self.db.tx() as conn:
            conn.execute("DELETE FROM comparison WHERE person_id = ?", (person_id,))
        self.s.agent.tidy()  # at once, also while the agent is paused
        self.s.agent.wake()

    def life(self, person_id: int) -> str:
        return self.years_lived(tree.known(self.db, person_id))

    def years_lived(self, info: tree.Known) -> str:
        def show(span: tuple[int | None, int | None]) -> str:
            low, high = span[0] or span[1], span[1] or span[0]
            return "" if low is None or high is None else str(low) if low == high else f"c. {(low + high) // 2}"
        born, died = show(info.birth), show(info.death)
        return f"{born}–{died}" if born and died else f"b. {born}" if born else f"d. {died}" if died else ""

    def told(self, found: list[Any]) -> list[dict[str, Any]]:
        """Estimates, as the pages show them."""
        return [{"type": x.type, "text": x.text, "reasons": x.reasons} for x in found]

    def about_living(self, person_id: int | None, request_id: int | None) -> bool:
        """Whether the person a record is for, or the one its search is about, may be living."""
        people = {person_id}
        if request_id is not None:
            people.add(self.row("SELECT person_id FROM request WHERE id = ?", request_id)["person_id"])
        return any(tree.maybe_living(self.db, x) for x in people if x is not None)

    def copy_item(self, c: Connector, lead: Lead, person_id: int | None, lead_id: int | None = None,
                  request_id: int | None = None) -> int:
        """Save an item of a source the app can copy from, and return the record's id."""
        who = tree.known(self.db, person_id) if person_id is not None else None
        found = self.s.agent.call_source(c, lambda: c.save(lead, who))
        with self.db.change("you", "artifact", f"Saved {found.title} from {c.name}", person_id=person_id,
                            source=c.name) as ch:
            doc, fresh = self.s.agent.keep(ch, c, found, self.about_living(person_id, request_id))
            if not fresh and lead_id is None:
                raise ArtifactError("This record is already here.")
            if lead_id is not None:
                ch.conn.execute("UPDATE lead SET status = 'fetched', artifact_id = ? WHERE id = ?", (doc, lead_id))
        self.s.agent.wake()
        return doc

    def add_named_person(self, did: int, rid: int, body: NamedIn) -> dict[str, Any]:
        """Add someone the artifact names, or say who they are, with the relationships you accept."""
        rp = self.row("SELECT p.*, r.record_date, r.record_type, r.record_place, a.title FROM record_person p "
                      "JOIN reading r ON r.id = p.reading_id JOIN artifact a ON a.id = r.artifact_id "
                      "WHERE p.id = ? AND a.id = ?", rid, did)
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id is not None:
            self.row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        before = self.latest()
        with self.db.change("you", "edit", "", artifact_id=did) as c:
            settled = relatives.identified(self.db, did).get(rid)
            if body.person is not None:
                if settled:
                    raise HTTPException(409, f"This is already {self.person_name(settled)} in the tree.")
                pid = self.add_person(c, body.person, rp["title"], rid)
                relatives.keep_name(c, pid, body.person.given.strip(), body.person.surname.strip(), rp)
                for kind, date, place, value in (*proposals.record_facts(rp, rp),
                                                 *proposals.detail_facts(
                                                     self.db, rid, rp["record_date"], rp["record_type"])):
                    if kind not in ("birth", "death"):  # those two were on the form
                        c.insert("fact", person_id=pid, type=kind, date=date, place=place, value=value,
                                 source=rp["title"], status="confirmed", record_person_id=rid)
                message = f"Added {self.person_name(pid)} from {rp['title']}"
            else:
                pid = body.person_id  # type: ignore[assignment]
                message = f"Said that {full(rp['given'], rp['surname'])} in {rp['title']} is {self.person_name(pid)}"
            if settled != pid:
                relatives.identify(self.db, c, rid, pid)
            elif body.relations:
                message = f"Added relationships of {self.person_name(pid)} from {rp['title']}"
            relatives.relate(self.db, c, pid, [(r.type, r.person_id) for r in body.relations])
            c.conn.execute("UPDATE event SET message = ?, person_id = ? WHERE id = ?", (message, pid, c.event_id))
        for x in {pid, *(r.person_id for r in body.relations)}:
            self.recheck(x)
        return self.decided(before, person_id=pid, personId=self.public_id(pid), name=self.person_name(pid))

    def link_artifact(self, did: int, body: LinkIn) -> dict[str, bool]:
        d = self.row("SELECT * FROM artifact WHERE id = ?", did)
        self.row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with self.db.change("you", "artifact", f"Linked {d['title']} to {self.person_name(body.person_id)}",
                            person_id=body.person_id, artifact_id=did) as c:
            c.conn.execute("INSERT OR IGNORE INTO artifact_link (artifact_id, person_id) VALUES (?, ?)",
                           (did, body.person_id))
        return {"ok": True}

    def one_request(self, rid: int) -> dict[str, Any]:
        r = self.row("SELECT * FROM request WHERE id = ?", rid)
        c = self.s.registry.connectors.get(r["source"])
        return {**dict(r), "requestId": r["uid"], "source_name": c.name if c else r["source"]}

    def close_request(self, rid: int, body: Closed) -> dict[str, bool]:
        r = self.row("SELECT * FROM request WHERE id = ?", rid)
        c = self.s.registry.connectors.get(r["source"])
        words = {"done": "Finished", "nothing": "Found nothing in", "open": "Reopened"}[body.status]
        with self.db.change("you", "request", f"{words} the search on {c.name if c else r['source']} for "
                                         f"{self.person_name(r['person_id'])}", person_id=r["person_id"],
                            source=c.name if c else r["source"]) as ch:
            ch.conn.execute("UPDATE request SET status = ?, closed_at = ? WHERE id = ?",
                            (body.status, None if body.status == "open" else now(), rid))
        self.s.agent.wake()
        return {"ok": True}

    def apply_settings(self, changes: dict[str, Any]) -> Any:
        try:
            return self.s.settings.update(changes)
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = str(problem["loc"][-1]).replace("_", " ") + ": " if problem["loc"] else ""
            raise HTTPException(422, where + problem["msg"].removeprefix("Value error, ")) from exc
