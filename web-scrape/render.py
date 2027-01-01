"""Runs the scripts of a page in headless Chromium and gives back the finished HTML.

The app has already fetched the page, so its HTML is handed to the browser and the page is not asked for twice. The
browser never leaves that page: if a script leads elsewhere, the address goes back to the app, which checks it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from guard import Guard
from playwright.async_api import (
    APIRequestContext,
    Browser,
    BrowserContext,
    Error,
    Page,
    Playwright,
    Request,
    Route,
    WebSocketRoute,
    async_playwright,
)
from playwright.async_api import TimeoutError as TooSlow
from rules import Rules

LOAD_SECONDS = 20  # for the page and its scripts to load
QUIET_SECONDS = 5  # then for its requests to end
WHOLE_SECONDS = 40  # for everything
CLOSE_SECONDS = 5
ROBOTS_SECONDS = 10
HTML_BYTES = 12 * 1024 * 1024  # the largest page taken or given back
LOADED = {"script", "stylesheet", "xhr", "fetch"}  # what a page may load
ARGS = ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]  # nothing goes past the guard

log = logging.getLogger(__name__)


class RenderError(Exception):
    """The page could not be finished."""


class TooLarge(RenderError):
    """The finished page is over the limit."""


@dataclass(frozen=True)
class Rendered:
    html: str
    moved: str = ""  # where the page tried to go, in which case there is no HTML


def _reason(said: str) -> str:
    """What Chromium itself wrote, which comes after a command line too long to be of use."""
    own = [line.partition("[err]")[2].strip() for line in said.splitlines() if "[err]" in line]
    return " | ".join(dict.fromkeys(x for x in own if x))[:1000] or said[-1000:]


async def _shut(what: Browser | BrowserContext) -> None:
    """Close it, without waiting long for a page that is busy."""
    with suppress(Error, TimeoutError):
        await asyncio.wait_for(what.close(), CLOSE_SECONDS)


class Renderer:
    def __init__(self) -> None:
        self.sandbox = False
        self._guard = Guard()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._asking: APIRequestContext | None = None
        self._rules = Rules(self._fetch)
        self._one = asyncio.Lock()

    @property
    def ready(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def start(self) -> None:
        await self._guard.start()
        self._playwright = await async_playwright().start()
        self._asking = await self._playwright.request.new_context(proxy={"server": self._guard.address})
        await self._launch()

    async def stop(self) -> None:
        await self._close()
        if self._asking:
            await self._asking.dispose()
        if self._playwright:
            await self._playwright.stop()
        await self._guard.stop()

    async def _fetch(self, url: str, user_agent: str) -> tuple[int, str]:
        assert self._asking
        answer = await self._asking.get(url, headers={"User-Agent": user_agent}, timeout=ROBOTS_SECONDS * 1000)
        try:
            return answer.status, (await answer.body()).decode("utf-8", "replace")
        finally:
            await answer.dispose()

    async def _launch(self) -> Browser:
        assert self._playwright
        options: dict[str, Any] = {"proxy": {"server": self._guard.address}, "args": ARGS}
        try:
            self._browser = await self._playwright.chromium.launch(chromium_sandbox=True, **options)
            self.sandbox = True
        except Error as exc:
            log.warning("Chromium did not start in its sandbox, so it runs without one. See README.md. It said: %s",
                        _reason(str(exc)))
            self._browser = await self._playwright.chromium.launch(chromium_sandbox=False, **options)
            self.sandbox = False
        log.info("Chromium %s is ready", self._browser.version)
        return self._browser

    async def _close(self) -> None:
        browser, self._browser = self._browser, None
        if browser:
            await _shut(browser)

    async def render(self, url: str, html: str, user_agent: str) -> Rendered:
        """Finish one page. Others wait their turn."""
        host = urlsplit(url).hostname
        async with self._one:
            began = time.monotonic()
            try:
                browser = self._browser if self._browser and self._browser.is_connected() else await self._launch()
                async with asyncio.timeout(WHOLE_SECONDS):
                    done = await self._page(browser, url, html, user_agent)
            except (Error, TimeoutError) as exc:
                await self._close()  # a page may have brought it down, so the next one gets a new browser
                why = "took too long" if isinstance(exc, TimeoutError) else "failed in the browser"
                log.warning("A page on %s %s: %s", host, why, str(exc)[:500])
                raise RenderError(f"The page {why}.") from exc
            log.info("A page on %s took %.1f s and %s", host, time.monotonic() - began,
                     "led to another address" if done.moved else f"has {len(done.html) / 1024:,.0f} KB")
            return done

    async def _page(self, browser: Browser, url: str, html: str, user_agent: str) -> Rendered:
        context = await browser.new_context(user_agent=user_agent, service_workers="block", accept_downloads=False)
        try:
            visit = _Visit(self._rules, html, user_agent)
            await context.route_web_socket("**/*", visit.socket)
            await context.route("**/*", visit.handle)
            page = visit.page = await context.new_page()
            try:
                await page.goto(url, wait_until="load", timeout=LOAD_SECONDS * 1000)
                if not visit.moved:
                    await page.wait_for_load_state("networkidle", timeout=QUIET_SECONDS * 1000)
            except Error as exc:
                # Slow pages are taken as they are, and one that was stopped from leaving is no failure.
                if not visit.moved and not isinstance(exc, TooSlow):
                    raise
            try:
                done = "" if visit.moved else await page.content()
            except Error:
                if not visit.moved:
                    raise
            if visit.moved:  # which may have happened in the meantime, and leaves the page blank
                return Rendered("", visit.moved)
            if len(done.encode("utf-8", "replace")) > HTML_BYTES:
                raise TooLarge("The finished page is too large.")
            return Rendered(done)
        finally:
            await _shut(context)


class _Visit:
    """Decides on each request that one page makes."""

    def __init__(self, rules: Rules, html: str, user_agent: str) -> None:
        self.page: Page | None = None
        self.moved = ""
        self._rules, self._html, self._user_agent = rules, html, user_agent
        self._given = False

    async def socket(self, socket: WebSocketRoute) -> None:
        await socket.close()

    async def handle(self, route: Route) -> None:
        try:
            await self._decide(route)
        except Error as exc:  # the page may close at any time, and an error here would end it
            log.debug("A request was not settled: %s", str(exc)[:200])

    async def _decide(self, route: Route) -> None:
        request = route.request
        if request.is_navigation_request():
            if not self._main(request):
                await route.abort()
            elif not self._given:
                self._given = True
                await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=self._html)
            else:
                self.moved = self.moved or request.url
                await route.abort()
        elif request.resource_type in LOADED and await self._rules.allows(request.url, self._user_agent):
            await route.continue_()
        else:
            await route.abort()

    def _main(self, request: Request) -> bool:
        try:
            return self.page is not None and request.frame == self.page.main_frame
        except Error:
            return False  # a pop-up, whose frame does not exist yet
