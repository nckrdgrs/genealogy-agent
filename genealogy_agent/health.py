"""Telling a service that is down from a piece of work that keeps failing, so neither holds up the rest.

Which services are resting is forgotten on a restart, because they may be back. Work that keeps failing is kept in the
database, so that a restart does not spend an evening failing at it again.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import Counter
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .db import Database

MAX_ATTEMPTS = 4
FORGET = timedelta(days=30)  # work left alone this long starts afresh

log = logging.getLogger(__name__)


@dataclass
class _Trouble:
    since: int  # how much work the service had done when this first failed
    tries: int = 0
    until: datetime | None = None


def _key(item: Hashable) -> str:
    return json.dumps(item)


class Health:
    """Safe to use from several threads."""

    def __init__(self, clock: Callable[[], datetime], db: Database | None = None) -> None:
        self.clock, self.db = clock, db
        self._lock = threading.RLock()
        self._forget()
        for r in db.all("SELECT * FROM setback") if db else []:
            until = datetime.fromisoformat(r["until"])
            if until + FORGET > clock():
                self._items[r["item"]] = _Trouble(0, r["tries"], until)
            else:
                self._save(r["item"], None)

    def _forget(self) -> None:
        self._rest: dict[str, datetime] = {}
        self._failures: Counter[str] = Counter()
        self._done: Counter[str] = Counter()
        self._items: dict[str, _Trouble] = {}

    def reset(self) -> None:
        """Forget every failure, because the settings have changed or the user asked to try again."""
        log.info("Forgot all earlier failures, so everything is tried again")
        with self._lock:
            self._forget()
            if self.db:
                with self.db.tx() as conn:
                    conn.execute("DELETE FROM setback")

    def _save(self, key: str, trouble: _Trouble | None) -> None:
        if self.db is None:
            return
        with self.db.tx() as conn:
            if trouble is None or trouble.until is None:
                conn.execute("DELETE FROM setback WHERE item = ?", (key,))
            else:
                conn.execute("INSERT OR REPLACE INTO setback (item, tries, until) VALUES (?,?,?)",
                             (key, trouble.tries, trouble.until.isoformat()))

    def ready(self, service: str) -> bool:
        until = self._rest.get(service)
        return until is None or self.clock() >= until

    def tries(self, item: Hashable) -> int:
        found = self._items.get(_key(item))
        return found.tries if found else 0

    def resting(self, item: Hashable) -> bool:
        """Whether this work should give way to other work for now."""
        found = self._items.get(_key(item))
        return bool(found and found.until and self.clock() < found.until)

    def stubborn(self) -> int:
        """How many pieces of work have failed again and again, and are being left alone."""
        with self._lock:
            return sum(x.tries >= MAX_ATTEMPTS and x.until is not None and self.clock() < x.until
                       for x in self._items.values())

    def worked(self, service: str, item: Hashable) -> None:
        with self._lock:
            self._rest.pop(service, None)
            if self._failures.pop(service, None):
                log.info("%s works again", service)
            self._done[service] += 1
            if self._items.pop(_key(item), None):
                self._save(_key(item), None)

    def failed(self, service: str, item: Hashable, *, spare: bool = False) -> bool:
        """Note a failure that may pass. True if this work is to blame: it keeps failing while other work gets done.

        With a ``spare`` service to turn to, the work itself need not wait.
        """
        with self._lock:
            trouble = self._items.setdefault(_key(item), _Trouble(self._done[service]))
            trouble.tries += 1
            if trouble.tries >= MAX_ATTEMPTS and self._done[service] > trouble.since:
                self._save(_key(item), trouble)
                log.warning("%s failed %d times while other work on %s went well", _key(item), trouble.tries, service)
                return True
            self._failures[service] += 1
            wait = timedelta(seconds=min(30 * 2 ** min(self._failures[service], 10), 3600))
            self._rest[service] = self.clock() + wait
            log.warning("%s failed on %s, so it rests for %s", service, _key(item), wait)
            trouble.until = None if spare else self.clock() + 2 * wait  # other work goes first once the service is back
            self._save(_key(item), trouble)
            return False

    def set_aside(self, item: Hashable) -> None:
        """Leave work that failed for a reason of its own: an hour at first, and up to a week."""
        with self._lock:
            trouble = self._items.setdefault(_key(item), _Trouble(0))
            trouble.tries += 1
            trouble.until = self.clock() + timedelta(hours=min(4 ** min(trouble.tries - 1, 5), 168))
            log.info("Set %s aside until %s", _key(item), trouble.until.isoformat(timespec="minutes"))
            self._save(_key(item), trouble)
