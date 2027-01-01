"""The optional browser container in web-scrape/, which runs the scripts of pages that are empty without them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import httpx

from ..settings import Settings

SECONDS = 90  # the container finishes one page at a time, each within 40 seconds, so this covers a wait for another
SAMPLE = '<body><script>document.body.textContent = "It " + "works"</script></body>'

log = logging.getLogger(__name__)


class BrowserDown(Exception):
    """The container could not finish a page, and why."""


class Browser:
    """``settings`` is asked each time, so that the switch works at once."""

    def __init__(self, settings: Callable[[], Settings], transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self.transport = transport
        self.note: Callable[[str, str], None] | None = None  # keeps count, given the site and what came of a page

    @property
    def on(self) -> bool:
        s = self._settings()
        return s.browser and bool(s.browser_address)

    def render(self, url: str, html: str, user_agent: str) -> tuple[str, str]:
        """The page once its scripts have run, or the address they lead to. One of the two is empty.

        This does not look at the switch, so that the address can be tested first.
        """
        try:
            with httpx.Client(timeout=SECONDS, transport=self.transport) as client:
                r = client.post(f"{self._settings().browser_address}/render",
                                json={"url": url, "html": html, "user_agent": user_agent})
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise BrowserDown(f"The browser container could not be reached ({type(exc).__name__}).") from exc
        try:
            data: Any = r.json()
        except ValueError:
            data = None
        data = data if isinstance(data, dict) else {}
        if r.status_code != 200:
            why = data.get("error")
            raise BrowserDown(why if isinstance(why, str) and why
                              else f"The browser container answered with error {r.status_code}.")
        done, moved = data.get("html"), data.get("moved")
        if not isinstance(done, str) or not isinstance(moved, str):
            raise BrowserDown("That address answered, but not as the browser container does. Check the address.")
        return done, moved

    def noted(self, host: str, outcome: str) -> None:
        """Tell what came of a page. Counting must never lose the page itself."""
        try:
            if self.note:
                self.note(host, outcome)
        except Exception:
            log.exception("What came of a page on %s could not be counted", host)

    def test(self, user_agent: str) -> str:
        """Finish a small page, which needs no internet."""
        done, _ = self.render("https://example.com/", SAMPLE, user_agent)
        if "It works" not in done:
            raise BrowserDown("The browser container answered, but it did not run the page's scripts.")
        return "Connected. The browser ran a page's scripts."
