"""Asking the sources, and keeping what they answer."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Hashable
from datetime import datetime, timedelta
from typing import Any

from .. import limits, siblings
from ..artifacts import ArtifactError, sniff
from ..connectors.base import Connector, Found, Lead, Query, SourceError
from ..connectors.web import NotNamed
from ..db import Change
from ..logs import hide
from ..private import guard
from ..reading import Reading, save
from ..settings import SecretError
from ..siblings import Sibling
from ..tree import Known, maybe_living
from .base import AgentBase

log = logging.getLogger(__name__)


class SearchingMixin(AgentBase):
    def _held(self, connector: Connector) -> tuple[datetime, str] | None:
        """Until when the user's own limits keep this source waiting, and why."""
        return limits.held(self.db, self.settings.get(), connector.id, self.clock())

    def _source_ready(self, connector: Connector) -> bool:
        next_at = self.db.value("SELECT next_at FROM source_state WHERE source = ?", connector.id)
        return not next_at or datetime.fromisoformat(next_at) <= self.clock()

    def _sources_down(self) -> bool:
        return self.db.one("SELECT 1 FROM source_state WHERE failures > 0") is not None

    def call_source(self, connector: Connector, work: Callable[[], Any]) -> Any:
        """Run one request, keeping to the source's pace and backing off when it fails."""
        month = self.clock().strftime("%Y-%m")
        row = self.db.one("SELECT * FROM source_state WHERE source = ?", connector.id)
        calls = (row["calls"] if row and row["month"] == month else 0) + 1
        failures, wait, error, code = 0, connector.interval, "", 0
        worked, seconds = (row["worked_at"], row["seconds"]) if row else ("", 0.0)
        began = time.monotonic()
        try:
            self.registry.load_secrets(connector)
            connector.http.watch = lambda label: self.actions.run("Request", hide(label, connector.secrets.values()))
            result = work()
            took = time.monotonic() - began
            seconds = (seconds + took) / 2 if worked else took  # so that one slow answer does not decide it
            worked = self.clock().isoformat(timespec="seconds")
            log.debug("%s answered in %.1f s. It is asked again after %.0f s", connector.name, took, wait)
            return result
        except SourceError as exc:
            # A page of the open web that refuses says nothing of the search itself.
            code = exc.status if not exc.permanent or connector.mode == "assisted" else 0
            if not exc.permanent:
                failures = (row["failures"] if row else 0) + 1
                wait = exc.retry_after or min(60 * 4**failures, 6 * 3600)
                error = str(exc)
            log.warning("%s: %s%s", connector.name, exc, "" if exc.permanent else f" It rests for {wait:.0f} s")
            raise
        except SecretError as exc:
            failures, wait, error = 1, 3600, str(exc)
            log.warning("The key of %s could not be used: %s", connector.name, exc)
            raise SourceError(str(exc)) from exc
        except Exception as exc:  # an add-on connector may fail in any way
            log.exception("Source %s failed", connector.id)
            failures, error = (row["failures"] if row else 0) + 1, f"The connector failed ({type(exc).__name__})."
            wait = min(60 * 4**failures, 6 * 3600)
            raise SourceError(error) from exc
        finally:
            next_at = (self.clock() + timedelta(seconds=wait)).isoformat()
            with self.db.tx() as conn:
                conn.execute("INSERT OR REPLACE INTO source_state (source, next_at, failures, error, month, calls, "
                             "code, seconds, worked_at) VALUES (?,?,?,?,?,?,?,?,?)",
                             (connector.id, next_at, failures, error, month, calls, code, seconds, worked))
                conn.execute("INSERT INTO visit (at, source, person_id) VALUES (?,?,?)",
                             (self.clock().isoformat(timespec="seconds"), connector.id, self.actions.about()[0]))

    def _source_failed(self, connector: Connector, item: Hashable, exc: SourceError) -> bool:
        """Whether to give up on one search or lead: it is gone, or it fails while the source answers others."""
        return exc.permanent or self.health.failed(f"source {connector.id}", item)

    def _search(self, connector: Connector, query: Query, person: Known, sibling: Sibling | None = None) -> None:
        item = person.id, (connector.id, "search", query.key)
        self._doing(f"Searching {connector.name}: {query.description}", person.id)
        try:
            with self.actions.run("Discovery", f"Search {connector.name} for {query.description}", person.id) as action:
                leads: list[Lead] = self.call_source(connector, lambda: connector.search(query))
                action.detail = f"{len(leads)} results"
            note = f"{len(leads)} results" if leads else "nothing found"
            outcome = "found" if leads else "nothing"
        except SourceError as exc:
            if not self._source_failed(connector, item, exc):
                self.db.log("agent", "source", f"{connector.name} is unavailable, so it will be tried later: {exc}",
                            person_id=person.id, source=connector.name)
                return
            leads, note, outcome = [], str(exc), "failed"  # which says nothing of what the source holds
        else:
            self.health.worked(f"source {connector.id}", item)
        with self.db.change("agent", "search", f"Searched {connector.name} for {query.description}: {note}",
                            person_id=person.id, source=connector.name) as c:
            c.conn.execute(
                "INSERT INTO search (person_id, source, key, description, results, searched_at, more, outcome) "
                "VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT (person_id, source, key) DO UPDATE SET results = excluded.results, more = excluded.more, "
                "searched_at = excluded.searched_at, outcome = excluded.outcome, "
                "barren = search.barren + (excluded.outcome != 'failed')",
                (person.id, connector.id, query.key, query.description, len(leads),
                 self.clock().isoformat(timespec="seconds"), query.more, outcome))
            search_id = self.db.value("SELECT id FROM search WHERE person_id = ? AND source = ? AND key = ?",
                                      person.id, connector.id, query.key)
            # A source that offers no way to read its items leaves them for the user to open.
            status = "new" if connector.can_open() else "open"
            fresh = 0
            for lead in leads:
                fresh += c.conn.execute(
                    "INSERT OR IGNORE INTO lead (person_id, search_id, source, external_id, title, url, detail, data, "
                    "status, sibling) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (person.id, search_id, connector.id, lead.external_id, lead.title, lead.url, lead.detail,
                     json.dumps(lead.data), status, sibling.key if sibling else "")).rowcount
            if fresh:
                c.conn.execute("UPDATE search SET barren = 0 WHERE id = ?", (search_id,))
        log.debug("%d of %d results from %s are new", fresh, len(leads), connector.name)
        self.balance.searched()

    def keep(self, c: Change, connector: Connector, found: Found, private: bool) -> tuple[int, bool]:
        """Store what a source gave, with the files that go beside it. Returns its id and whether it is new.

        Web search and the DPLA open pages of other sites, so the rules of the site a page is on count as well.
        """
        readable = self.registry.ai_allowed(connector) and self.registry.page_ai_allowed(found.url)
        doc_id, fresh = self.library.add(
            c, found.file or found.text.encode(), found.title, source=connector.name, url=found.url,
            kind=found.kind or connector.kind, ai_allowed=readable, mentions_living=private)
        for x in found.attached:
            self.library.attach(c, doc_id, x.name, x.data, x.url)
        c.conn.execute("UPDATE event SET artifact_id = ?, message = message || ? WHERE id = ?",
                       (doc_id, f". {found.note}" if found.note else "", c.event_id))
        if fresh:  # after the message is complete, because this adds to it
            guard(self.db, self.library, c, doc_id, [
                x.data.decode("utf-8", "replace") for x in found.attached if sniff(x.data) == "text/plain"]
                if found.file else ())
        return doc_id, fresh

    @staticmethod
    def _open_or_copy(connector: Connector, lead: Lead, person: Known) -> Found | None:
        """What a page says of someone. One that does not name them is copied whole, where the source can be copied."""
        found = connector.fetch(lead, person)
        if (found and (found.text or found.file)) or not connector.can_save():
            return found
        connector.rest()
        try:
            return connector.save(lead, person)
        except SourceError as exc:
            if exc.permanent:
                log.debug("%s could not be copied: %s", lead.title, exc)
                return None  # there is nothing to copy, so the link is left for the user
            raise

    def _fetch(self, connector: Connector, row: Any, person: Known) -> None:
        self._doing(f"Opening {row['title']}", person.id)
        if connector.same_for_everyone and (artifact := self.db.value(
                "SELECT l.artifact_id FROM lead l WHERE l.source = ? AND l.external_id = ? AND l.artifact_id NOT NULL",
                connector.id, row["external_id"])):
            # Already gathered for someone else. It is compared with this person like any other artifact.
            with self.db.change("agent", "artifact", f"{row['title']} was already here, so it was not fetched again",
                                person_id=person.id, source=connector.name, artifact_id=artifact) as c:
                c.conn.execute("UPDATE lead SET status = 'fetched', artifact_id = ? WHERE id = ?",
                               (artifact, row["id"]))
            return
        subject = person if not row["sibling"] else next(
            (x.known for x in siblings.find(self.db, person) if x.key == row["sibling"] and not x.off_limits), None)
        if subject is None:  # the record that named this sibling was corrected or removed
            with self.db.tx() as conn:
                conn.execute("UPDATE lead SET status = 'dismissed' WHERE id = ?", (row["id"],))
            log.info("Dropped %s, because the sibling it was found for is no longer known", row["title"])
            return
        item = person.id, (connector.id, "lead", str(row["id"]))
        lead = Lead(row["external_id"], row["title"], row["url"], row["detail"], json.loads(row["data"]))
        attempts = row["attempts"] + 1
        try:
            with self.actions.run("Discovery", f"Open {row['title']} on {connector.name}", person.id):
                found = self.call_source(connector, lambda: self._open_or_copy(connector, lead, subject))
        except SourceError as exc:
            gone = self._source_failed(connector, item, exc)
            with self.db.change("agent", "source", f"Could not use {row['title']}: {exc}", person_id=person.id,
                                source=connector.name) as c:
                c.conn.execute("UPDATE lead SET attempts = ?, status = ?, unrun = ? WHERE id = ?",
                               (attempts, "failed" if gone else "new", int(isinstance(exc, NotNamed) and exc.unrun),
                                row["id"]))
            return
        self.health.worked(f"source {connector.id}", item)
        # Someone cleared for research may still be living, so what is found stays private to local models.
        private = maybe_living(self.db, person.id) or (bool(row["sibling"]) and any(
            x.living for x in siblings.find(self.db, person) if x.key == row["sibling"]))
        with self.db.change("agent", "artifact", f"Found {row['title']} on {connector.name}",
                            person_id=person.id, source=connector.name) as c:
            status = "fetched"
            if found is None or not (found.text or found.file):
                status = "open"
                c.conn.execute("UPDATE event SET kind = 'lead', message = ? WHERE id = ?",
                               (f"Found {row['title']} on {connector.name}. Open it yourself to see if it helps.",
                                c.event_id))
            else:
                try:
                    doc_id, fresh = self.keep(c, connector, found, private)
                    c.conn.execute("UPDATE lead SET artifact_id = ? WHERE id = ?", (doc_id, row["id"]))
                    if fresh and found.reading:
                        save(c.conn, doc_id, Reading.model_validate(found.reading), connector.name)
                        c.conn.execute("UPDATE artifact SET status = 'read', pages_read = 1 WHERE id = ?", (doc_id,))
                except (ArtifactError, ValueError) as exc:
                    status = "failed"
                    c.conn.execute("UPDATE event SET kind = 'source', message = ? WHERE id = ?",
                                   (f"Could not use {row['title']}: {str(exc)[:200]}", c.event_id))
            c.conn.execute("UPDATE lead SET status = ?, attempts = ? WHERE id = ?", (status, attempts, row["id"]))
