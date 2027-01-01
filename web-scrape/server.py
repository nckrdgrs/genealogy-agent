"""The container's HTTP interface: the app posts a page to /render and gets it back with its scripts run.

It has no password, so its port must never be published.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from render import HTML_BYTES, Renderer, RenderError, TooLarge
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

HOST = "0.0.0.0"  # inside the container
PORT = 8090
BODY_BYTES = 30 * 1024 * 1024  # text may take twice its size as JSON

log = logging.getLogger(__name__)


class BadRequest(Exception):
    """The request cannot be used, and why."""


@asynccontextmanager
async def lifespan(app: Starlette) -> AsyncIterator[None]:
    renderer = app.state.renderer = Renderer()
    try:
        await renderer.start()
        yield
    finally:
        await renderer.stop()


async def _wanted(request: Request) -> dict[str, str]:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > BODY_BYTES:
            raise BadRequest("The page is too large.")
    try:
        data: Any = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise BadRequest("Send JSON.") from exc
    names = ("url", "html", "user_agent")
    if not isinstance(data, dict) or not all(isinstance(data.get(x), str) for x in names):
        raise BadRequest("Send url, html and user_agent as text.")
    try:
        parts = urlsplit(data["url"])
        good = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        good = False
    if not good:
        raise BadRequest("The address must start with http:// or https://")
    agent = data["user_agent"]
    if not agent.strip() or not agent.isascii() or not agent.isprintable():
        raise BadRequest("The user-agent must be plain letters, digits and punctuation.")
    if len(data["html"].encode("utf-8", "replace")) > HTML_BYTES:
        raise BadRequest("The page is too large.")
    return {x: data[x] for x in names}


async def render(request: Request) -> JSONResponse:
    try:
        done = await request.app.state.renderer.render(**await _wanted(request))
    except (BadRequest, TooLarge) as exc:
        return JSONResponse({"error": str(exc)}, 422)
    except RenderError as exc:
        return JSONResponse({"error": str(exc)}, 502)
    return JSONResponse({"html": done.html, "moved": done.moved})


async def healthz(request: Request) -> JSONResponse:
    renderer = request.app.state.renderer
    return JSONResponse({"ok": renderer.ready, "sandbox": renderer.ready and renderer.sandbox},
                        200 if renderer.ready else 503)


app = Starlette(routes=[Route("/healthz", healthz), Route("/render", render, methods=["POST"])], lifespan=lifespan)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    uvicorn.run(app, host=HOST, port=PORT, access_log=False)
