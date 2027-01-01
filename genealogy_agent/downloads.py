"""Fetching a record by its address from a public archive."""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from .artifacts import MAX_BYTES, ArtifactError
from .connectors.base import USER_AGENT

# Public record hosts the "add by address" box may download from. Anything else must be uploaded.
RECORD_HOSTS = ("archives.gov", "loc.gov", "archive.org", "jfklibrary.org", "wikimedia.org",
                "nara-1940-census.s3.us-east-2.amazonaws.com", "nara-1950-census.s3.us-east-2.amazonaws.com")

log = logging.getLogger(__name__)


def download(url: str, allowed: Callable[[str], None] = lambda url: None) -> bytes:
    """Fetch a record from a known public archive, checking every redirect against the list too.

    ``allowed`` sees every address before it is opened, and raises to refuse it.
    """
    for _ in range(5):
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or parts.port not in (None, 443) or not any(
            host == h or host.endswith("." + h) for h in RECORD_HOSTS
        ):
            raise ArtifactError("Records can be added by address only from the National Archives, Library of Congress, "
                                "Internet Archive, JFK Library and Wikimedia. Download others and upload them.")
        allowed(url)
        try:
            with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}) as client, client.stream("GET", url) as r:
                log.debug("%s answered with %d", host, r.status_code)
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise ArtifactError(f"{host} answered with error {r.status_code}.")
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ArtifactError("That file is too large.")
        except httpx.HTTPError as exc:
            raise ArtifactError(f"{host} could not be reached.") from exc
        if body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
            raise ArtifactError("That address is a web page, not a record image. Use the address of the image itself.")
        log.info("Downloaded %s KB from %s", f"{len(body) / 1024:,.0f}", host)
        return bytes(body)
    raise ArtifactError("That address redirects too many times.")
