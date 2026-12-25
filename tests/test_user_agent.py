"""The user-agent the app sends to sites, and replacing it in .env."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from genealogy_agent import __version__
from genealogy_agent.connectors import base, census, pages
from genealogy_agent.connectors.base import Http, SourceError
from genealogy_agent.settings import SettingsFile, user_agent

OWN = f"genealogy-agent/{__version__}"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) Example/1.0"


def test_the_environment_replaces_the_apps_own_name(tmp_path: Path) -> None:
    assert user_agent({}) == user_agent({"USER_AGENT": " "}) == OWN
    assert user_agent({"USER_AGENT": f" {BROWSER} "}) == BROWSER
    assert not SettingsFile(tmp_path / "a.yaml", env={"USER_AGENT": BROWSER}).env.errors


@pytest.mark.parametrize("bad", ["one\r\nX-Other: two", "généalogie"])
def test_a_name_that_cannot_be_sent_is_reported_and_skipped(tmp_path: Path, bad: str) -> None:
    assert user_agent({"USER_AGENT": bad}) == OWN
    assert "USER_AGENT" in SettingsFile(tmp_path / "a.yaml", env={"USER_AGENT": bad}).env.errors[0]


def test_every_request_to_a_site_carries_it(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (base, census, pages):
        monkeypatch.setattr(module, "USER_AGENT", BROWSER)
    monkeypatch.setattr(pages, "public", lambda url: None)
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers["user-agent"])
        return httpx.Response(404 if request.url.path == "/robots.txt" else 200, text="hello")

    http = Http("Example", httpx.MockTransport(answer))
    http.get("https://family.example/a")
    pages.Robots(http).check("https://family.example/a")
    pages._open(http, "https://family.example/a", lambda url: None)
    with pytest.raises(SourceError, match="no district"):
        census.page_1940("Ohio", "1-1", "5B", http.transport)
    assert sent == [BROWSER] * 4


@pytest.mark.parametrize("named", ["genealogy-agent", "Mozilla"])
def test_robots_rules_for_either_name_are_followed(monkeypatch: pytest.MonkeyPatch, named: str) -> None:
    monkeypatch.setattr(pages, "USER_AGENT", BROWSER)
    monkeypatch.setattr(pages, "public", lambda url: None)
    rules = httpx.MockTransport(lambda r: httpx.Response(200, text=f"User-agent: {named}\nDisallow: /"))
    with pytest.raises(SourceError, match="asks programs not to"):
        pages.Robots(Http("Example", rules)).check("https://family.example/a")
