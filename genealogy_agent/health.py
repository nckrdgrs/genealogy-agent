"""Telling a service that is down from a piece of work that keeps failing, so neither holds up the rest.

Nothing here is stored. After a restart everything is simply tried again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_ATTEMPTS = 4


@dataclass
class _Trouble:
    since: int  # how much work the service had done when this first failed
    tries: int = 0
    until: datetime | None = None


class Health:
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        """Forget every failure, because the settings have changed."""
        self._rest: dict[str, datetime] = {}
        self._failures: Counter[str] = Counter()
        self._done: Counter[str] = Counter()
        self._items: dict[Hashable, _Trouble] = {}

    def ready(self, service: str) -> bool:
        return service not in self._rest or self.clock() >= self._rest[service]

    def tries(self, item: Hashable) -> int:
        return self._items[item].tries if item in self._items else 0

    def resting(self, item: Hashable) -> bool:
        """Whether this work should give way to other work for now."""
        found = self._items.get(item)
        return bool(found and found.until and self.clock() < found.until)

    def worked(self, service: str, item: Hashable) -> None:
        self._rest.pop(service, None)
        self._failures.pop(service, None)
        self._items.pop(item, None)
        self._done[service] += 1

    def failed(self, service: str, item: Hashable) -> bool:
        """Note a failure that may pass. True if this work is to blame: it keeps failing while other work gets done."""
        trouble = self._items.setdefault(item, _Trouble(self._done[service]))
        trouble.tries += 1
        if trouble.tries >= MAX_ATTEMPTS and self._done[service] > trouble.since:
            return True
        self._failures[service] += 1
        wait = timedelta(seconds=min(30 * 2 ** min(self._failures[service], 10), 3600))
        self._rest[service] = self.clock() + wait
        trouble.until = self.clock() + 2 * wait  # other work goes first once the service is back
        return False

    def set_aside(self, item: Hashable) -> None:
        """Leave work that failed for a reason of its own: an hour at first, and up to a week."""
        trouble = self._items.setdefault(item, _Trouble(0))
        trouble.tries += 1
        trouble.until = self.clock() + timedelta(hours=min(4 ** min(trouble.tries - 1, 5), 168))
