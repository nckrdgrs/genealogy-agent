"""The container's two addresses, over real HTTP."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest
import server
import uvicorn

GOOD = {"url": "https://family.example/", "user_agent": "my-research/1.0",
        "html": "<body><script>document.body.textContent = 'It ' + 'works'</script></body>"}
direct = build_opener(ProxyHandler({}))


@pytest.fixture(scope="module")
def address() -> Iterator[str]:
    running = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    until = time.monotonic() + 30
    while not running.started:
        assert thread.is_alive() and time.monotonic() < until
        time.sleep(0.05)
    yield f"http://127.0.0.1:{running.servers[0].sockets[0].getsockname()[1]}"
    running.should_exit = True
    thread.join(20)


def ask(url: str, body: bytes | None = None) -> tuple[int, Any]:
    try:
        with direct.open(Request(url, body), timeout=60) as answer:
            return answer.status, json.load(answer)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def test_health(address: str) -> None:
    status, said = ask(f"{address}/healthz")
    assert status == 200 and said["ok"] is True and isinstance(said["sandbox"], bool)


def test_a_page_is_finished(address: str) -> None:
    status, said = ask(f"{address}/render", json.dumps(GOOD).encode())
    assert status == 200 and "It works" in said["html"] and said["moved"] == ""


@pytest.mark.parametrize("body", [
    b"", b"not json", b"[]", *(json.dumps(x).encode() for x in (
        {}, {**GOOD, "html": 5}, {k: v for k, v in GOOD.items() if k != "user_agent"}, {**GOOD, "url": "file:///etc"},
        {**GOOD, "url": "http://"}, {**GOOD, "url": "http://[x"}, {**GOOD, "user_agent": "a\r\nb"}))])
def test_a_bad_request_is_explained(address: str, body: bytes) -> None:
    status, said = ask(f"{address}/render", body)
    assert status == 422 and said["error"]


def test_pages_over_the_limits_are_refused(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for limit in ("HTML_BYTES", "BODY_BYTES"):
        with monkeypatch.context() as m:
            m.setattr(server, limit, 50)
            assert ask(f"{address}/render", json.dumps(GOOD).encode()) == (422, {"error": "The page is too large."})
