"""What a site's robots.txt lets a page's scripts load. The app has already checked the page itself."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

ROBOTS_BYTES = 500 * 1024  # as much of a robots.txt as is read
MOST_SITES = 500  # remembered at once
APP = "genealogy-agent"  # a rule that names the app holds under any other name it is given

log = logging.getLogger(__name__)

Fetch = Callable[[str, str], Awaitable[tuple[int, str]]]


class Rules:
    """Remembered while the container runs. ``fetch`` takes an address and a user-agent, and gives status and text."""

    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch
        self._known: dict[str, RobotFileParser] = {}
        self._reading: dict[str, asyncio.Lock] = {}  # one for each site whose file is being read

    async def allows(self, url: str, user_agent: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return False
        site = f"{parts.scheme}://{parts.netloc}"
        rules = self._known.get(site)
        if rules is None:
            async with self._reading.setdefault(site, asyncio.Lock()):  # requests side by side read a file once
                rules = self._known.get(site) or await self._read(site, user_agent)
            self._reading.pop(site, None)
        return rules is not None and all(rules.can_fetch(name, url) for name in (user_agent, APP))

    async def _read(self, site: str, user_agent: str) -> RobotFileParser | None:
        """The rules of a site, or nothing if it is not answering properly. That is asked again the next time."""
        host = urlsplit(site).hostname
        try:
            status, text = await self._fetch(f"{site}/robots.txt", user_agent)
        except Exception as exc:  # whatever went wrong, the rules are not known
            log.info("The robots.txt of %s could not be read (%s), so nothing is loaded from it", host,
                     type(exc).__name__)
            return None
        if status >= 500 or status == 429:
            log.info("%s is not answering properly (%d), so nothing is loaded from it", host, status)
            return None
        if len(text) > ROBOTS_BYTES:
            text = text[:text.rfind("\n", 0, ROBOTS_BYTES) + 1]  # half a rule could bar the whole site
        rules = RobotFileParser()
        rules.parse(text.splitlines() if status == 200 and text.lstrip()[:1] != "<" else [])
        if len(self._known) >= MOST_SITES:
            self._known.clear()
        self._known[site] = rules
        return rules
