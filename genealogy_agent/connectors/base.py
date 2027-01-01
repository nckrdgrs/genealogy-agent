"""What a source connector is. See docs/CONNECTORS.md for how to write one."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from ..court import Wanted
from ..settings import user_agent
from ..tree import Known
from .browser import Browser
from .policies import Policy

USER_AGENT = user_agent()  # sent to every site; .env can replace it
MAX_BYTES = 12 * 1024 * 1024
MAX_SECONDS = 300  # for one whole item, because a site that sends a trickle never times out

log = logging.getLogger(__name__)


_SHARED = {"ac", "co", "com", "edu", "gov", "net", "org"}  # what comes before a country, as in ancestry.co.uk


def on_site(url: str, sites: Iterable[str]) -> bool:
    """Whether a web page is on one of these sites.

    A name such as "ancestry" stands for ancestry.com, search.ancestry.com and ancestry.co.uk, but not for
    ancestry.example.org. One with a dot, such as "catalog.archives.gov", is that host and those below it.
    """
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    parts = host.split(".")
    ending = 2 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in _SHARED else 1
    name = parts[-ending - 1] if len(parts) > ending else ""
    return any(host == s or host.endswith(f".{s}") if "." in s else s == name for s in sites)


class SourceError(Exception):
    """A source did not answer properly. The agent waits, then tries again."""

    def __init__(self, message: str, *, retry_after: float | None = None, permanent: bool = False,
                 status: int = 0) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.permanent = permanent  # this one item is gone; do not hold up the source
        self.status = status  # the error number the site answered with, if it did


@dataclass(frozen=True)
class Credential:
    """One thing the user fills in, such as an API key."""

    name: str
    label: str
    help_url: str = ""


@dataclass
class Query:
    """One search. ``key`` identifies it for good, so the agent never repeats a dead end by accident."""

    key: str
    description: str
    params: dict[str, Any]
    page: int = 1
    more: bool = False  # set by the search when the source has more results than it gave

    def next_page(self) -> Query:
        """The same search, one page on."""
        first = self.key if self.page == 1 else self.key.rpartition("|page ")[0]
        said = self.description if self.page == 1 else self.description.rpartition(", page ")[0]
        return Query(f"{first}|page {self.page + 1}", f"{said}, page {self.page + 1}", self.params, self.page + 1)


@dataclass
class Lead:
    """Something a search found."""

    external_id: str
    title: str
    url: str = ""
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Attached:
    """A file kept beside a record, to look at or download. No model reads it."""

    name: str
    data: bytes
    url: str = ""


@dataclass
class Found:
    """The content behind a lead. Give ``text`` or ``file`` to be read, or ``reading`` if already structured."""

    title: str
    url: str = ""
    text: str = ""
    file: bytes = b""
    reading: dict[str, Any] | None = None
    kind: str = ""  # record, newspaper or clue, when it differs from the source's own kind
    attached: list[Attached] = field(default_factory=list)
    note: str = ""  # what could not be saved, for the history


def _keep_keys(request: httpx.Request, asked: httpx.URL, headers: dict[str, str]) -> None:
    """Send a source's own headers, such as its key, to that source alone and not where it redirects to."""
    if request.url.host != asked.host or (asked.scheme == "https" and request.url.scheme != "https"):
        for name in headers:
            request.headers.pop(name, None)


class Http:
    """GET requests with a timeout, a size cap and errors that never include the search terms."""

    def __init__(self, name: str, transport: httpx.BaseTransport | None = None) -> None:
        self.name = name
        self.transport = transport
        self.watch: Callable[[str], AbstractContextManager[Any]] | None = None  # the agent's action log
        self.browser: Browser | None = None  # for pages that need their scripts run. Set by the registry

    def get(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
            most: int = MAX_BYTES) -> bytes:
        address = httpx.URL(url).copy_merge_params(params or {})
        with self.watch(f"GET {address}") if self.watch else nullcontext() as action:
            body = self._get(address, headers, most)
            if action:
                action.detail = f"{len(body) / 1024:,.0f} KB"
            return body

    def _get(self, address: httpx.URL, headers: dict[str, str] | None, most: int) -> bytes:
        try:
            with (
                httpx.Client(timeout=75, follow_redirects=True, transport=self.transport,
                             event_hooks={"request": [lambda r: _keep_keys(r, address, headers or {})]},
                             headers={"User-Agent": USER_AGENT, **(headers or {})}) as client,
                client.stream("GET", address) as r,
            ):
                # Only the host, because the rest of an address may hold a key.
                log.debug("%s (%s) answered with %d, %s%s", self.name, r.url.host, r.status_code,
                          r.headers.get("content-type", "no type given"),
                          f", after {len(r.history)} redirects" if r.history else "")
                if r.status_code in (404, 410):
                    raise SourceError(f"{self.name} no longer has this item.", permanent=True)
                if r.status_code in (401, 403) and headers:
                    raise SourceError(f"{self.name} refused the key.", status=r.status_code)
                if r.status_code != 200:
                    after = r.headers.get("retry-after", "")
                    wait = float(after) if after.isdigit() else (3600.0 if r.status_code == 429 else None)
                    raise SourceError(f"{self.name} answered with error {r.status_code}.", retry_after=wait,
                                      status=r.status_code)
                body, started = bytearray(), time.monotonic()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > most:
                        raise SourceError(f"An item from {self.name} is too large.", permanent=True)
                    if time.monotonic() - started > MAX_SECONDS:
                        raise SourceError(f"{self.name} is answering too slowly.")
                return bytes(body)
        except httpx.HTTPError as exc:
            raise SourceError(f"{self.name} could not be reached ({type(exc).__name__}).") from exc

    def json(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
        import json

        try:
            return json.loads(self.get(url, params, headers))
        except ValueError as exc:
            raise SourceError(f"{self.name} did not send usable data. It may be down.") from exc


class Connector:
    """Base class. Automatic connectors implement ``plan``, ``search`` and ``fetch``; assisted ones ``link``."""

    id: str = ""
    name: str = ""
    mode: Literal["automatic", "assisted"] = "automatic"
    about: str = ""
    limits: str = ""  # shown with a full stop added
    website: str = ""
    order: int = 100  # lower is searched, or asked for, first
    kind: Literal["record", "newspaper", "clue"] = "record"
    credentials: tuple[Credential, ...] = ()
    interval: float = 5.0  # seconds between requests
    pause: float = 1.0  # and between the files of one item
    enabled_by_default: bool = True
    general: bool = True  # False where a search is prepared only for a record someone needs, not once for everyone
    same_for_everyone: bool = False  # True when a lead's content does not depend on who it was found for
    # True where women are listed under their name at birth, such as a census of children at home. Everywhere else a
    # woman is searched for under her married name first.
    birth_name: bool = False
    records: tuple[str, ...] = ()  # kinds of record it is known to hold, from court.RECORDS
    holds: tuple[str, ...] = ()  # what it is good for, if that is more than ``records`` or not in it. Only shown
    places: tuple[str, ...] = ()  # the countries or states it is limited to, in lower case
    policy: Policy | None = None  # what its terms say. Built-in sources have theirs in policies.py
    stones: bool = False  # it holds only what is on gravestones
    years: tuple[int, int] = (0, 9999)  # the first and last year its records are from
    american: bool = False  # True when it is only about the United States
    shows_living: bool = True  # False when it hides everyone who is living
    # Set where finding nothing means something, because the source should list everyone: how far that can be trusted.
    complete: str = ""
    ai_allowed: bool = True  # False keeps this source's records away from every model
    cost: Literal["open", "free", "paid"] = "open"  # free needs an account or key. Paid sources always come last
    sites: tuple[str, ...] = ()  # its web sites, as ``on_site`` takes them, which web search leaves alone
    part_of: str = ""  # the id of the source for the whole site, if this is one collection of it
    # What the source's terms ask that this app respects. Shown beside the switch that lets the user override it.
    # Leave it empty when there is nothing to override.
    rules: str = ""
    unlocks: str = ""  # what setting aside the rule on programs lets the agent do
    bars: tuple[str, ...] = ()  # the uses its rules bar, of "ai" and "programs". Set by the registry
    overridden: bool = False  # whether the rule on programs is set aside. Set by the registry
    fault: str = ""  # set by the agent when its own code failed, which only an add-on's should

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.http = Http(self.name, transport)
        self.secrets: dict[str, str] = {}

    def configure(self, settings: Any) -> None:
        """Take what this source needs from the app's settings."""

    def missing(self, has: Callable[[str], bool]) -> list[str]:
        """What the user still has to fill in. ``has`` tells whether a credential is saved."""
        return [c.label for c in self.credentials if not has(c.name)]

    def can_open(self) -> bool:
        """Whether the agent may open what a search finds. Otherwise leads are left for the user."""
        return type(self).fetch is not Connector.fetch

    # Automatic sources
    def plan(self, person: Known) -> list[Query]:
        """Every search worth trying for this person's parents, best first."""
        return []

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        """Searches for one record the judge asked for. Give a search the same key ``plan`` would."""
        return []

    def search(self, query: Query) -> list[Lead]:
        raise NotImplementedError

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        """Content for a lead. ``None`` means there is nothing the agent may read, so the user is shown the link."""
        return None

    def item(self, url: str) -> Lead | None:
        """The item a link leads to, if it is one of this source's. The user can then save it from the link alone."""
        return None

    def save(self, lead: Lead, person: Known | None) -> Found:
        """Copy an item the user chose. Unlike ``fetch`` it also keeps one that does not name the person."""
        raise NotImplementedError

    def can_save(self) -> bool:
        """Whether the user can have an item of this source copied."""
        return type(self).save is not Connector.save

    def files(self, url: str) -> list[Attached]:
        """The scans of an item that was saved without them. Empty where there is nothing to add."""
        return []

    def rest(self) -> None:
        time.sleep(self.pause)

    def test(self) -> str:
        """Make one harmless request and describe the result."""
        raise NotImplementedError

    # Assisted sources
    def link(self, person: Known) -> str:
        """An address that opens the prepared search."""
        return self.website

    def covers(self, person: Known) -> bool:
        """Whether a record of this person could be here at all, such as by country."""
        return True

    def applies(self, person: Known) -> str:
        """Why this source could name the parents, or an empty string to skip it."""
        return ""
