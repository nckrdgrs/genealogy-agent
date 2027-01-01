"""Opening ordinary web pages: safely, politely, and turned into plain text."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import getproxies
from urllib.robotparser import RobotFileParser

import httpcore
import httpx
import pypdfium2 as pdfium

from .base import MAX_BYTES, USER_AGENT, Http, SourceError
from .browser import BrowserDown

log = logging.getLogger(__name__)

_SKIP = {"script", "style", "noscript", "template", "svg", "head"}
_BLOCK = {"p", "div", "br", "li", "tr", "table", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd",
          "ul", "ol", "header", "footer", "blockquote", "pre"}
_LOGIN = re.compile(r"/(log-?in|sign-?in|auth|sso|oauth2?|account/login|captcha)\b", re.I)
_CHALLENGE = re.compile(r"cf-challenge|cf_chl_|captcha-delivery|<title>\s*(just a moment|access denied"
                        r"|attention required|are you a robot)", re.I)
PDF_PAGES = 400
ROBOTS_BYTES = 500 * 1024  # as much of a robots.txt as is read


class TurnedAway(SourceError):
    """The site asked for a sign-in or a puzzle, or refused outright. The agent never tries to get past that."""

    def __init__(self, host: str) -> None:
        super().__init__(f"{host} turned the agent away or asked for a sign-in.", permanent=True, status=403)


@dataclass
class Page:
    url: str
    mime: str
    body: bytes
    charset: str = ""
    title: str = ""
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # address, words
    cells: str = ""  # the text again, with a tab between the cells of a table
    unrun: bool = False  # it has scripts that were not run


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.title = ""
        self._skip: list[str] = []
        self._in_title = False
        self._link: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = not self.title
        elif tag == "body":
            self._skip.clear()  # a head that was never closed
        elif tag in _SKIP:
            self._skip.append(tag)
        elif tag == "a":
            self._link = (dict(attrs).get("href") or "", [])
        if tag in _BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._skip:
            del self._skip[self._skip.index(tag):]
        elif tag == "a" and self._link:
            self.links.append((self._link[0], " ".join("".join(self._link[1]).split())))
            self._link = None
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)
            if self._link:
                self._link[1].append(data)


def source(page: Page) -> str:
    """The HTML of a page as text."""
    for charset in (page.charset, "utf-8", "cp1252"):
        try:
            if charset:
                return page.body.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass
    return page.body.decode("utf-8", "replace")


def parse(page: Page) -> Page:
    """Fill in the title, text and links of an HTML page."""
    reader = _Text()
    reader.feed(source(page))
    reader.close()
    raw = "".join(reader.parts).splitlines()
    lines = (" ".join(line.split()) for line in raw)
    page.text = "\n".join(line for line in lines if line)
    page.cells = "\n".join(line.strip(" ").removeprefix("\t") for line in raw if line.strip())
    page.title = " ".join(reader.title.split())[:200]
    for address, label in reader.links:
        try:
            target = urldefrag(urljoin(page.url, address.strip())).url
        except ValueError:
            continue
        if target.startswith(("http://", "https://")):
            page.links.append((target, label))
    return page


def public(url: str) -> None:
    """Refuse addresses on this computer or the home network, which a search result must never reach."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise SourceError("That is not a web address.", permanent=True) from exc
    if parts.scheme not in ("http", "https") or not host or port not in (80, 443):
        raise SourceError("That is not an ordinary web address.", permanent=True)
    _addresses(host, port)


def _addresses(host: str, port: int) -> list[str]:
    """Every address a host has now, or a refusal if any of them is on this computer or the home network."""
    try:
        found = list(dict.fromkeys(str(x[4][0]) for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError) as exc:
        raise SourceError(f"{host} could not be found.", permanent=True) from exc
    for address in found:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise SourceError(f"{host} is on a private network, so it was not opened.", permanent=True)
    return found


class _PublicNetwork(httpcore.NetworkBackend):
    """Connects only to an address it has just checked. A site may give another answer than it gave ``public``."""

    def __init__(self) -> None:
        self._real = httpcore.SyncBackend()

    def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                    socket_options: Iterable[Any] | None = None) -> httpcore.NetworkStream:
        failed: Exception = httpcore.ConnectError(f"{host} has no address")
        for address in _addresses(host, port):
            try:
                return self._real.connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failed = exc
        raise failed


class _PublicTransport(httpx.HTTPTransport):
    """The usual transport on that network. The certificate is still checked against the name of the host."""

    def __init__(self) -> None:
        context = httpx.create_ssl_context()
        super().__init__(verify=context)
        self._pool = httpcore.ConnectionPool(ssl_context=context, network_backend=_PublicNetwork())


def _transport(http: Http, url: str) -> httpx.BaseTransport | None:
    """What to open an address with. A proxy looks hosts up itself, so there only ``public`` can check."""
    proxies = getproxies()
    if http.transport or proxies.get(urlsplit(url).scheme) or proxies.get("all"):
        return http.transport
    return _PublicTransport()


def open_page(http: Http, url: str, allowed: Callable[[str], None],
              lacks: Callable[[Page], bool] | None = None) -> Page:
    """Download one page. ``allowed`` sees every address first, redirects included, and raises to refuse it.

    ``lacks`` tells whether a page is without what was looked for. If so, and the user turned on the browser container,
    the page's scripts are run there. Without ``lacks`` they never are.

    One bad page says nothing about the others, so every failure here is permanent for that page alone.
    """
    with http.watch(f"GET {url}") if http.watch else nullcontext() as action:
        page = _open(http, url, allowed)
        ran = ""
        if lacks and _needs_browser(http, page, lacks):
            page, ran = _in_browser(http, page, allowed, lacks), ", after trying its scripts"
        if action:
            action.detail = f"{len(page.body) / 1024:,.0f} KB{ran}"
        return page


def _needs_browser(http: Http, page: Page, lacks: Callable[[Page], bool]) -> bool:
    return page.unrun and http.browser is not None and http.browser.on and lacks(page)


def _in_browser(http: Http, page: Page, allowed: Callable[[str], None], lacks: Callable[[Page], bool]) -> Page:
    """Run a page's scripts, and tell what came of it under the site it began on."""
    assert http.browser
    host = urlsplit(page.url).hostname or ""
    try:
        page = _run_scripts(http, page, allowed, lacks)
    except TurnedAway:
        http.browser.noted(host, "stopped")
        raise
    http.browser.noted(host, "down" if page.unrun else "lacking" if lacks(page) else "helped")
    return page


def _run_scripts(http: Http, page: Page, allowed: Callable[[str], None], lacks: Callable[[Page], bool]) -> Page:
    """The page once its scripts have run. Where they lead to another address, that one is checked like any other.

    Unless that is a sign-in page or a puzzle, whatever goes wrong gives back the page as it was.
    """
    assert http.browser
    for _ in range(3):
        host = urlsplit(page.url).hostname or ""
        try:
            html, moved = http.browser.render(page.url, source(page), USER_AGENT)
        except BrowserDown as exc:
            log.warning("The scripts of a page on %s were not run: %s", host, exc)
            return page
        if not moved:
            if _CHALLENGE.search(html[:200_000]):
                raise TurnedAway(host)
            page = parse(Page(page.url, "text/html", html.encode("utf-8", "replace"), "utf-8"))
            log.info("Ran the scripts of a page on %s, which %s", host,
                     "still lacks what was looked for" if lacks(page) else "then had what was looked for")
            return page
        page.unrun = False
        if _LOGIN.search(urlsplit(moved).path):
            raise TurnedAway(host)
        if urldefrag(moved).url == urldefrag(page.url).url:
            return page  # it only loads itself again
        try:
            page = _open(http, moved, allowed)
        except TurnedAway:
            raise
        except SourceError as exc:
            log.info("A page on %s led to an address that was not opened: %s", host, exc)
            return page
        if not _needs_browser(http, page, lacks):
            break
    page.unrun = False  # as far as this page is concerned, they were
    return page


def _open(http: Http, url: str, allowed: Callable[[str], None]) -> Page:
    for _ in range(6):
        allowed(url)
        host = urlsplit(url).hostname or ""
        try:
            with (httpx.Client(timeout=45, follow_redirects=False, transport=_transport(http, url),
                               headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf,text/plain"})
                  as client, client.stream("GET", url) as r):
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    log.debug("%s sends us on to %s", host, urlsplit(url).hostname)
                    if _LOGIN.search(urlsplit(url).path):
                        raise TurnedAway(host)
                    continue
                log.debug("%s answered with %d, %s", host, r.status_code,
                          r.headers.get("content-type", "no type given"))
                if r.status_code in (401, 403, 407, 429, 451):
                    raise TurnedAway(host)
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise SourceError(f"The page on {host} is too large.", permanent=True)
                if _CHALLENGE.search(bytes(body[:200_000]).decode("latin-1")):
                    raise TurnedAway(host)
                if r.status_code != 200:
                    raise SourceError(f"{host} answered with error {r.status_code}.", permanent=True)
                mime = r.headers.get("content-type", "").split(";")[0].strip().lower()
                page = Page(str(r.url), mime, bytes(body), r.charset_encoding or "")
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise SourceError(f"{host} could not be opened ({type(exc).__name__}).", permanent=True) from exc
        if page.body.startswith(b"%PDF"):
            page.mime = "application/pdf"
            page.text = _pdf_text(page.body)
        elif mime in ("text/html", "application/xhtml+xml", "") or page.body.lstrip()[:1] == b"<":
            page.mime = "text/html"
            page.unrun = b"<script" in page.body.lower()
            parse(page)
        elif mime == "text/plain":
            page.text = page.body.decode(page.charset or "utf-8", "replace")
        return page
    raise SourceError("The address redirects too many times.", permanent=True)


def _pdf_text(body: bytes) -> str:
    try:
        with pdfium.PdfDocument(body) as pdf:
            return "\n".join(pdf[n].get_textpage().get_text_range() for n in range(min(len(pdf), PDF_PAGES)))
    except pdfium.PdfiumError as exc:
        raise SourceError("This PDF is damaged or locked.", permanent=True) from exc


class Robots:
    """What each site's robots.txt lets programs open. Remembered while the app runs."""

    def __init__(self, http: Http) -> None:
        self.http = http
        self._known: dict[str, RobotFileParser] = {}

    def check(self, url: str) -> None:
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self._known:
            if len(self._known) > 500:
                self._known.clear()
            self._known[site] = self._read(site)
        # Another name in .env does not set aside a rule that names this app.
        if not all(self._known[site].can_fetch(name, url) for name in (USER_AGENT, "genealogy-agent")):
            log.info("%s asks programs not to open a page, so it was left alone", parts.hostname)
            raise SourceError(f"{parts.hostname} asks programs not to open this page.", permanent=True)

    def _read(self, site: str) -> RobotFileParser:
        rules = RobotFileParser()
        try:
            address = f"{site}/robots.txt"
            for _ in range(4):
                public(address)
                body = bytearray()
                with (httpx.Client(timeout=20, transport=_transport(self.http, address),
                                   headers={"User-Agent": USER_AGENT}) as client, client.stream("GET", address) as r):
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > ROBOTS_BYTES:
                            del body[body.rfind(b"\n", 0, ROBOTS_BYTES) + 1:]  # half a rule could bar the whole site
                            break
                if not r.is_redirect:
                    break
                address = urljoin(address, r.headers["location"])
        except httpx.HTTPError as exc:
            raise SourceError(f"{urlsplit(site).hostname} could not be reached.", permanent=True) from exc
        if r.status_code >= 500 or r.status_code == 429:
            raise SourceError(f"{urlsplit(site).hostname} is not answering properly.", permanent=True)
        text = body.decode(r.encoding or "utf-8", "replace")
        html = text.lstrip()[:1] == "<"
        log.debug("Read the robots.txt of %s (%d)", urlsplit(site).hostname, r.status_code)
        rules.parse(text.splitlines() if r.status_code == 200 and not html else [])
        return rules
