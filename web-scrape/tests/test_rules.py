"""robots.txt for what a page loads."""

from __future__ import annotations

import asyncio

import rules

AGENT = "my-research/1.0"


class Site:
    def __init__(self, text: str = "", status: int = 200) -> None:
        self.text, self.status = text, status
        self.asked: list[tuple[str, str]] = []

    async def fetch(self, url: str, user_agent: str) -> tuple[int, str]:
        self.asked.append((url, user_agent))
        await asyncio.sleep(0)
        if not self.status:
            raise OSError
        return self.status, self.text


def allowed(site: Site, *urls: str) -> list[bool]:
    async def go() -> list[bool]:
        r = rules.Rules(site.fetch)
        return list(await asyncio.gather(*(r.allows(u, AGENT) for u in urls)))
    return asyncio.run(go())


def test_a_barred_path_and_one_read_for_requests_side_by_side() -> None:
    site = Site("User-agent: *\nDisallow: /api")
    assert allowed(site, "https://a.example/api/1", "https://a.example/b.js", "https://a.example/c") == [
        False, True, True]
    assert site.asked == [("https://a.example/robots.txt", AGENT)]


def test_a_rule_for_either_name_holds() -> None:
    for name in ("genealogy-agent", "my-research"):
        assert allowed(Site(f"User-agent: {name}\nDisallow: /"), "https://a.example/x") == [False]
    assert allowed(Site("User-agent: someone-else\nDisallow: /"), "https://a.example/x") == [True]


def test_a_missing_file_has_no_rules_and_a_broken_site_allows_nothing() -> None:
    assert allowed(Site(status=404), "https://a.example/x") == [True]
    assert allowed(Site("<html>User-agent: *\nDisallow: /"), "https://a.example/x") == [True]
    for status in (429, 500, 503, 0):
        assert allowed(Site(status=status), "https://a.example/x") == [False]


def test_a_broken_site_is_asked_again() -> None:
    async def go() -> None:
        site = Site(status=503)
        r = rules.Rules(site.fetch)
        assert not await r.allows("https://a.example/x", AGENT)
        site.status = 404
        assert await r.allows("https://a.example/x", AGENT)
    asyncio.run(go())


def test_a_huge_file_is_cut_at_a_whole_line() -> None:
    text = "User-agent: *\nDisallow: /private\n" + "Disallow: /" + "x" * rules.ROBOTS_BYTES
    assert allowed(Site(text), "https://a.example/private/a", "https://a.example/b") == [False, True]


def test_other_kinds_of_address() -> None:
    site = Site()
    assert allowed(site, "blob:https://a.example/1", "ftp://a.example/x", "https:///x") == [False] * 3
    assert not site.asked
