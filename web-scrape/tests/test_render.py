"""Real pages in a real browser, on a made-up internet that lives on this computer."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import guard
import pytest
import render

PUBLIC = "93.184.216.34"
URL = "http://family.example/people/thomas"
AGENT = "my-research/1.0"
ROBOTS = "User-agent: *\nDisallow: /private"
LOAD = "fetch('{}').then(r => r.text()).then(t => {{ document.getElementById('a').textContent += t }})"


class Internet:
    """Answers for every made-up host, and keeps what it was asked and what the guard connected to."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []  # address, user-agent
        self.reached: list[str] = []
        internet = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # so that it offers to keep connections open

            def do_GET(self) -> None:
                host = self.headers["Host"]
                internet.asked.append((host + self.path, self.headers["User-Agent"]))
                body = (ROBOTS if self.path == "/robots.txt" else f"[{host}{self.path}]").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def pages(self) -> list[str]:
        return [x for x, _ in self.asked if not x.endswith("/robots.txt")]


@pytest.fixture
def internet(monkeypatch: pytest.MonkeyPatch) -> Iterator[Internet]:
    made = Internet()
    real = guard.addresses

    async def addresses(host: str, port: int) -> list[str]:
        return [PUBLIC] if host.endswith(".example") else await real(host, port)

    async def connect(ip: str, port: int) -> Any:
        made.reached.append(ip)
        assert ip == PUBLIC
        return await asyncio.open_connection("127.0.0.1", made.server.server_port)
    monkeypatch.setattr(guard, "addresses", addresses)
    monkeypatch.setattr(guard, "connect", connect)
    yield made
    made.server.shutdown()
    made.server.server_close()


def finish(*pages: str) -> list[render.Rendered | Exception]:
    """Finish pages one after another in the same browser."""
    async def go() -> list[render.Rendered | Exception]:
        renderer = render.Renderer()
        await renderer.start()
        found: list[render.Rendered | Exception] = []
        try:
            for html in pages:
                try:
                    found.append(await renderer.render(URL, html, AGENT))
                except render.RenderError as exc:
                    found.append(exc)
        finally:
            await renderer.stop()
        return found
    return asyncio.run(go())


def one(html: str) -> render.Rendered:
    [done] = finish(html)
    assert isinstance(done, render.Rendered), done
    return done


def script(code: str) -> str:
    return f"<body><p id=a></p><script>{code}</script></body>"


def test_text_from_a_script_appears_and_the_page_is_not_asked_for_again(internet: Internet) -> None:
    done = one(script(LOAD.format("/data?x=1")))
    assert "[family.example/data?x=1]" in done.html and not done.moved
    assert internet.pages == ["family.example/data?x=1"]
    assert {agent for _, agent in internet.asked} == {AGENT}  # robots.txt too


def test_each_request_reaches_its_own_host(internet: Internet) -> None:
    hosts = ["a", "b", "c", "a", "a", "b"]
    asks = "".join(f"await add('http://{h}.example/{n}');" for n, h in enumerate(hosts))
    done = one(script(f"const add = u => {LOAD.format('X').replace(repr('X'), 'u')}; (async () => {{{asks}}})()"))
    assert "".join(f"[{h}.example/{n}]" for n, h in enumerate(hosts)) in done.html


@pytest.mark.parametrize("html", [
    script("location.href = 'http://other.example/x'"),
    script("setTimeout(() => { location.href = 'http://other.example/x' }, 300)"),
    "<meta http-equiv=refresh content='0;url=http://other.example/x'><body>Wait"])
def test_a_page_that_leads_elsewhere_only_gives_the_address(internet: Internet, html: str) -> None:
    assert one(html) == render.Rendered("", "http://other.example/x")
    assert not internet.asked


def test_what_a_page_does_not_need_is_not_loaded(internet: Internet) -> None:
    done = one("<body>Here<img src=/a.png><iframe src=/b></iframe><video src=/c></video><script>"
               "new WebSocket('ws://family.example/d'); navigator.sendBeacon('/e')</script></body>")
    assert "Here" in done.html and not internet.asked


def test_robots_txt_is_followed_for_data(internet: Internet) -> None:
    done = one(script(LOAD.format("/private/1") + ";" + LOAD.format("/open/1")))
    assert internet.pages == ["family.example/open/1"] and "/open/1]" in done.html


def test_a_pop_up_does_not_lose_the_page(internet: Internet) -> None:
    done = one(script("window.open('http://pop.example/');" + LOAD.format("/data")))
    assert "[family.example/data]" in done.html and internet.pages == ["family.example/data"]


def test_a_page_cannot_reach_the_home_network(internet: Internet) -> None:
    hosts = ("127.0.0.1", "localhost", "192.168.1.1", "[::1]")
    done = one(script("".join(f"fetch('http://{h}/', {{mode: 'no-cors'}}).catch(() => 0);"
                              f"fetch('https://{h}/', {{mode: 'no-cors'}}).catch(() => 0);" for h in hosts)
                      + LOAD.format("/data")))
    assert "[family.example/data]" in done.html and set(internet.reached) == {PUBLIC}
    assert internet.pages == ["family.example/data"]


def test_an_endless_page_is_given_up_and_the_next_one_works(
        internet: Internet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "WHOLE_SECONDS", 3)
    monkeypatch.setattr(render, "CLOSE_SECONDS", 1)
    gone, done = finish(script("for (;;);"), "<body>Fine</body>")
    assert isinstance(gone, render.RenderError) and "too long" in str(gone)
    assert isinstance(done, render.Rendered) and "Fine" in done.html


def test_a_page_that_never_rests_is_taken_as_it_is(internet: Internet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "QUIET_SECONDS", 1)
    assert "Here" in one("<body>Here<script>setInterval(() => fetch('/data'), 100)</script></body>").html


def test_the_log_says_why_the_sandbox_failed() -> None:
    said = ("Target closed\n<launching> /chrome --many --options\n[pid=25][err] Check failed: sys_chroot\n"
            "  - [pid=25][err] Check failed: sys_chroot\n[pid=25][err] Zygote ended")
    assert render._reason(said) == "Check failed: sys_chroot | Zygote ended"
    assert render._reason("No browser here") == "No browser here"


def test_a_page_that_grows_too_large(internet: Internet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "HTML_BYTES", 1000)
    [done] = finish(script("document.body.append('x'.repeat(2000))"))
    assert isinstance(done, render.TooLarge)
