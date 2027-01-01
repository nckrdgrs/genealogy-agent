"""Downloading the scans a library shows for an item: one file, a list of them, or an IIIF manifest."""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageOps

from ..artifacts import MODEL_SIDE, ArtifactError, eight_bit, sniff
from .base import SourceError

MOST_PAGES = 40  # a longer item, such as a whole yearbook, is left on the library's site
MOST_BYTES = 40 * 1024 * 1024  # for one item
_NOT_PAGES = re.compile(r"\.(mp[34]|m4[av]|wav|mov|webm|m3u8|avi|zip)$", re.I)


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [] if value is None else [value]


def address(value: Any) -> str:
    """A web address, given as itself or as an object that holds it."""
    if isinstance(value, dict):
        value = value.get("@id") or value.get("id")
    return value if isinstance(value, str) and value.startswith(("http://", "https://")) else ""


def manifest_images(manifest: Any) -> list[str]:
    """The address of each page's image in an IIIF manifest, versions 2 and 3."""
    if not isinstance(manifest, dict):
        return []
    found = []
    first = next((s for s in _list(manifest.get("sequences")) if isinstance(s, dict)), {})
    for canvas in _list(first.get("canvases")):
        image = next((i for i in _list(canvas.get("images")) if isinstance(i, dict)), {})
        found.append(_image(image.get("resource"), "full"))
    for canvas in _list(manifest.get("items")) if not found else []:
        body = next((a.get("body") for page in _list(canvas.get("items")) for a in _list(page.get("items"))), None)
        found.append(_image(next(iter(_list(body)), None), "max"))
    return [x for x in found if x]


def _image(resource: Any, size: str) -> str:
    direct = address(resource)
    if re.search(r"(\.(jpe?g|png|tiff?|webp)|/(native|default)(\.jpg)?)$", direct, re.I):
        return direct
    service = next((address(s) for s in _list(resource.get("service")) if address(s)), "") if isinstance(
        resource, dict) else ""
    return f"{service.rstrip('/')}/full/{size}/0/default.jpg" if service else direct


def gather(urls: list[str], get: Callable[[str], bytes], rest: Callable[[], None]) -> bytes:
    """The item as one file: a file by itself is kept as it is, and several images become the pages of a PDF."""
    urls = [u for u in dict.fromkeys(urls) if not _NOT_PAGES.search(u.split("?")[0])]
    if not urls:
        raise SourceError("It has no scan to download.", permanent=True)
    if len(urls) > MOST_PAGES:
        raise SourceError(f"It has {len(urls)} pages, which is too many to download.", permanent=True)
    pages: list[Image.Image] = []
    size = 0
    for n, url in enumerate(urls):
        if n:
            rest()
        data = get(url)
        size += len(data)
        if size > MOST_BYTES:
            raise SourceError("The scans are too large to download.", permanent=True)
        try:
            mime = sniff(data)
        except ArtifactError as exc:
            raise SourceError("Its file is not a scan or PDF.", permanent=True) from exc
        if mime == "text/plain":  # most often a web page in place of the file
            raise SourceError("The library did not send the file.", permanent=True)
        if len(urls) == 1 or mime == "application/pdf":
            return data
        try:
            with Image.open(io.BytesIO(data)) as opened:
                page = eight_bit(ImageOps.exif_transpose(opened)).convert("RGB")
        except Exception as exc:  # PIL raises all kinds of errors on damaged files
            raise SourceError("One of its scans is damaged.", permanent=True) from exc
        page.thumbnail((MODEL_SIDE, MODEL_SIDE))
        pages.append(page)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=200, quality=90)
    return out.getvalue()
