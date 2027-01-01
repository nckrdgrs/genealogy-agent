"""Reading records, and going back to those read by an older version."""

from __future__ import annotations

import json
import logging
from functools import partial
from typing import Any

from .. import corrections, extraction, look, skim
from ..artifacts import PAGES_PER_READ
from ..balance import Hold, resume_at
from ..extraction import read
from ..health import MAX_ATTEMPTS
from ..llm import ModelError, NoPictures, NotAvailable
from ..reading import guess, save
from .base import Later
from .comparing import ComparingMixin

log = logging.getLogger(__name__)


def _pictured(doc: Any) -> bool:
    """Whether reading a file means looking at it. A page of a PDF is shown as well, even when it holds text."""
    return doc["mime"] != "text/plain"


class ReadingMixin(ComparingMixin):
    def _read_one(self) -> bool:
        # What the user added goes first, then what was found for the person being researched, and a certificate before
        # a long file, which would hold it up for hours.
        waiting = self.db.all("SELECT * FROM artifact WHERE status = 'new' ORDER BY id NOT IN (SELECT artifact_id "
                              "FROM event WHERE kind = 'artifact' AND actor != 'agent' AND artifact_id NOT NULL), "
                              "id NOT IN (SELECT artifact_id FROM lead WHERE person_id = ? AND artifact_id NOT NULL), "
                              "kind = 'clue', (pages - pages_read + ?) / ?, id",
                              self.db.get("focus"), PAGES_PER_READ - 1, PAGES_PER_READ)
        self.blockers.pop("reading", None)
        if not waiting or not self._model_ready("read"):
            return False
        for doc in sorted(waiting, key=lambda d: self.health.tries(("read", d["id"]))):
            if self.health.resting(("read", doc["id"])):
                continue
            try:
                self._check("read", bool(doc["mentions_living"]), _pictured(doc))
            except NotAvailable as exc:
                self.blockers["reading"] = f"{len(waiting)} records are waiting to be read. {exc}"
                continue
            if not self._model_ready("read", bool(doc["mentions_living"]), _pictured(doc)):
                continue  # the one model that may see this is resting
            if doc["pages"] >= skim.LONG and not doc["pages_read"] and not doc["page_order"]:
                self._leaf_through(doc)
                return True
            return self._read(doc)
        return False

    def _able(self, purpose: str, private: bool = False, pictures: bool = False) -> bool:
        """Whether a model could do a job now. Unlike a real attempt, looking changes nothing."""
        return any(self.health.ready(x) and not self._barred(purpose, x, private, pictures)
                   and not self.model.share_spent(x) for x in self._choices(purpose))

    def _can_read(self, person_id: int | None = None) -> bool:
        """Whether any waiting record could be read now, or any that was found for one person."""
        if self.health.resting("_read_one"):
            return False
        able: dict[tuple[bool, bool], bool] = {}
        for doc in self.db.all("SELECT id, mentions_living, mime FROM artifact WHERE status = 'new' AND (?1 IS NULL OR "
                               "id IN (SELECT artifact_id FROM lead WHERE person_id = ?1))", person_id):
            needs = bool(doc["mentions_living"]), _pictured(doc)
            if needs not in able:
                able[needs] = self._able("read", *needs)
            if able[needs] and not self.health.resting(("read", doc["id"])):
                return True
        return False

    def _unread(self) -> int:
        return self.db.value("SELECT count(*) FROM artifact WHERE status = 'new'")

    def _hold(self) -> Hold:
        """What must wait until more of the records found so far are read."""
        s = self.settings.get()
        return self.balance.hold(self._unread(), self._can_read(), s.reads_per_search, s.unread_limit)

    def held_back(self) -> str:
        """Why searches wait for reading, in words. Empty when they do not."""
        if (hold := self._hold()) is Hold.NONE:
            return ""
        if hold is Hold.SEARCHES:
            return "Records found so far are read before the next search."
        left, unread = resume_at(self.settings.get().unread_limit), self._unread()
        return (f"{unread} {'record is' if unread == 1 else 'records are'} waiting to be read, so searches and "
                f"downloads wait until {f'only {left}' if left else 'none'} {'is' if left == 1 else 'are'} left.")

    def _leaf_through(self, doc: Any) -> None:
        """Find the pages of a long file that name the family: in its own text, or else with the small model."""
        self._here.item = "read", doc["id"]
        self._doing(f"Leafing through {doc['title']}")
        names = skim.surnames(self.db, doc["id"], [x.person_id for x in self.targets() if x.person_id])
        first: list[int] | None = []
        with self.actions.run("Deposition", f"Leaf through {doc['title']}", artifact_id=doc["id"]) as action:
            if names and (first := skim.by_text(self.library.page_texts(doc), names) if doc["mime"] == "application/pdf"
                          else None) is None and self.settings.get().small_endpoint:
                first = []
                for n in range(1, min(doc["pages"], skim.SHEET * skim.MOST_SHEETS) + 1, skim.SHEET):
                    last = min(n + skim.SHEET - 1, doc["pages"])
                    first += skim.pages_of(self._quick_answer(
                        "read", skim.SYSTEM, skim.PROMPT.format(first=n, last=last, names=", ".join(names)),
                        bool(doc["mentions_living"]), [self.library.small_image(doc, p) for p in range(n, last + 1)]),
                        n, last)
            action.detail = f"{len(first or [])} pages to read first"
        self._set_doc(doc["id"], page_order=json.dumps(skim.order(doc["pages"], first or [])))

    def _read(self, doc: Any) -> bool:
        first, last = skim.batch(doc, PAGES_PER_READ)
        item = self._here.item = "read", doc["id"]
        pages = "" if doc["pages"] == 1 else f", pages {first}–{last} of {doc['pages']}"
        self._doing(f"Reading {doc['title']}{pages}")
        attempts = doc["attempts"] + 1
        self._set_doc(doc["id"], attempts=attempts)
        by = self._endpoint("read", bool(doc["mentions_living"]), _pictured(doc))
        lessons = corrections.lessons(self.db, guess(doc["title"]))
        try:
            with self.actions.run("Deposition", f"{doc['title']}{pages}", artifact_id=doc["id"]) as action:
                key = "read", doc["id"], first
                if (work := self._begun.get(key)) is None:
                    work = self._begun[key] = extraction.begin(self.library, doc, first, last)
                reading = self._consult(by, item, lambda: read(
                    self.model, self.library, doc, first, last, problem=doc["error"], endpoint_id=by, lessons=lessons,
                    work=work))
                self._begun.pop(key, None)  # it is gone already if the record was deleted meanwhile
                action.detail = f"{len(reading.people)} people named, {len(reading.details)} other details"
        except NoPictures:
            # Now that it is known, the backup takes over, or the record waits and the reason is shown.
            self._set_doc(doc["id"], attempts=doc["attempts"])
            return True
        except (Later, NotAvailable) as exc:
            self._set_doc(doc["id"], attempts=doc["attempts"])
            if isinstance(exc, NotAvailable):
                log.info("%s waits to be read: %s", doc["title"], exc)
                self.health.set_aside(item)
                self.blockers["reading"] = f"{doc['title']} is waiting to be read. {exc}"
            return False
        except ModelError as exc:
            log.warning("Try %d at reading %s failed: %s", attempts, doc["title"], exc)
            # An answer that did not fit twice will not fit the next time either.
            if attempts >= (2 if exc.too_long else MAX_ATTEMPTS) or self.health.tries(item) >= MAX_ATTEMPTS:
                self._set_doc(doc["id"], status="failed", error=str(exc))
                self.balance.read()  # it is off the pile
                self._begun.pop(("read", doc["id"], first), None)
                self.db.log("agent", "error", f"Could not read {doc['title']}: {exc}", artifact_id=doc["id"])
            else:
                self._set_doc(doc["id"], error=str(exc))
            return True
        except Exception as exc:
            if attempts >= MAX_ATTEMPTS:
                self._set_doc(doc["id"], status="failed", error=f"The file could not be opened ({type(exc).__name__}).")
            raise
        endpoint = self.settings.get().chosen(by)
        with self.db.change("agent", "reading", f"Read {doc['title']}{pages}: it names "
                            f"{len(reading.people)} people and gives {len(reading.details)} other details",
                            artifact_id=doc["id"], source=doc["source"]) as c:
            # The record may have been deleted or typed in by hand while the model was reading it.
            if not self.db.one("SELECT 1 FROM artifact WHERE id = ? AND status = 'new'", doc["id"]):
                log.info("%s was deleted or typed in meanwhile, so what was read is dropped", doc["title"])
                return True
            save(c.conn, doc["id"], reading, endpoint.model if endpoint else "model", pages=(first, last))
            c.conn.execute("UPDATE artifact SET pages_read = ?, status = ?, attempts = 0, error = '' WHERE id = ?",
                           (done := doc["pages_read"] + last - first + 1,
                            "read" if done >= doc["pages"] else "new", doc["id"]))
        self.balance.read()  # each part of a long file counts, or one book would stop the searches for days
        return True

    def _extend_one(self) -> bool:
        """Go back to a record that was read before everything was asked for, and add what was left out."""
        for r in extraction.wanted(self.db):
            item = "extend", r["id"]
            doc = self.db.need("SELECT * FROM artifact WHERE id = ?", r["artifact_id"])
            private = bool(doc["mentions_living"])
            pictures = _pictured(doc)
            try:
                self._check("read", private, pictures)
            except NotAvailable:
                continue
            if self.health.resting(item) or not self._model_ready("read", private, pictures):
                continue
            self._here.item = item
            self._doing(f"Reading {doc['title']} again for what was left out")
            before, rows = extraction.stored(self.db, r)
            by, first, last = self._endpoint("read", private, pictures), r["page_from"], r["page_to"]
            key = "extend", r["id"], r["version"]
            try:
                with self.actions.run("Deposition", f"Read {doc['title']} again", artifact_id=doc["id"]) as action:
                    if (work := self._begun.get(key)) is None:
                        work = self._begun[key] = extraction.begin(
                            self.library, doc, first, last, before.model_copy(deep=True))
                    found = self._consult(by, item, partial(
                        read, self.model, self.library, doc, first, last, endpoint_id=by, work=work))
                    self._begun.pop(key, None)
                    with self.db.change("agent", "reading", "", artifact_id=doc["id"], source=doc["source"]) as c:
                        now_ = self.db.one("SELECT * FROM reading WHERE id = ?", r["id"])
                        if now_ is None or now_["version"] != r["version"]:
                            c.conn.execute("DELETE FROM event WHERE id = ?", (c.event_id,))
                            return True  # corrected or removed meanwhile, so it is looked at afresh
                        count = extraction.extend(c.conn, now_, before, found, rows)
                        said = f"{count} more details" if count else "nothing was left out"
                        c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                                       (f"Read {doc['title']} again: {said}", c.event_id))
                    action.detail = said
            except (Later, NotAvailable):
                continue
            except ModelError as exc:
                log.warning("%s could not be read again: %s", doc["title"], exc)
                self.health.set_aside(item)
                if self.health.tries(item) >= MAX_ATTEMPTS:
                    self._begun.pop(key, None)
                    with self.db.tx() as conn:
                        conn.execute("UPDATE reading SET extent = '' WHERE id = ?", (r["id"],))
                    self.db.log("agent", "error", f"Could not read {doc['title']} again: {exc}", artifact_id=doc["id"])
            return True
        return False

    def _set_doc(self, doc_id: int, **values: Any) -> None:
        with self.db.tx() as conn:
            conn.execute(f"UPDATE artifact SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                         (*values.values(), doc_id))

    def _look_one(self) -> bool:
        """Look again at what a reader was unsure of. It comes first, so that a name is right when compared."""
        for r in look.waiting(self.db):
            item = "look", r["id"]
            doc = self.db.need("SELECT * FROM artifact WHERE id = ?", r["artifact_id"])
            private = bool(doc["mentions_living"])
            if self.health.resting(item) or not self._model_ready("read", private, True):
                continue
            self._here.item = item

            def ask(asked: str, images: list[bytes], doc: Any = doc, item: Any = item,
                    private: bool = private) -> dict[str, Any]:
                self._doing(f"Looking again at {doc['title']}")
                self._check("read", private, True)
                by = self._endpoint("read", private, True)
                with self.actions.run("Deposition", f"Look again at {doc['title']}", artifact_id=doc["id"]):
                    return self._consult(by, item, lambda: self.model.ask(
                        "read", look.SYSTEM, asked, images, private=private, endpoint_id=by))

            try:
                if look.run(self.db, r, doc["title"], partial(self.library.band, doc), ask):
                    return True
            except (Later, NotAvailable):
                continue
            except ModelError as exc:
                log.warning("%s could not be looked at again: %s", doc["title"], exc)
                self.health.set_aside(item)
                if self.health.tries(item) >= MAX_ATTEMPTS:
                    with self.db.tx() as conn:
                        conn.execute("UPDATE reading SET looks = 'failed, with OCR' WHERE id = ?", (r["id"],))
        return False
