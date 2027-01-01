"""What the browser may reach, and that each request goes to the host it is for."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import guard
import pytest

PUBLIC = "93.184.216.34"
Site = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


def names(monkeypatch: pytest.MonkeyPatch, known: dict[str, list[str]]) -> list[str]:
    """Make-believe names, each with its addresses. Gives the list of those looked up."""
    asked: list[str] = []
    real = socket.getaddrinfo

    def resolve(host: str, port: int, *args: Any, **kw: Any) -> Any:
        asked.append(host)
        if host in known:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in known[host]]
        return real(host, port, *args, **kw)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return asked


def talk(monkeypatch: pytest.MonkeyPatch, sent: bytes, site: Site | None = None) -> tuple[bytes, list[str]]:
    """Send bytes to a guard. Gives all it answered, and the addresses it connected to."""
    reached: list[str] = []

    async def go() -> bytes:
        served = await asyncio.start_server(site, "127.0.0.1", 0) if site else None

        async def connect(ip: str, port: int) -> Any:
            reached.append(f"{ip}:{port}")
            assert served, f"the guard let {ip} through"
            return await asyncio.open_connection("127.0.0.1", served.sockets[0].getsockname()[1])
        monkeypatch.setattr(guard, "connect", connect)
        g = guard.Guard()
        await g.start()
        reader, writer = await asyncio.open_connection("127.0.0.1", int(g.address.rpartition(":")[2]))
        writer.write(sent)
        try:
            answer = await asyncio.wait_for(reader.read(), 5)
        except ConnectionResetError:
            answer = b""  # it hung up before it had read everything
        writer.close()
        await g.stop()
        if served:
            served.close()
        return answer
    return asyncio.run(go()), reached


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "192.168.1.1", "10.0.0.5", "169.254.169.254", "[::1]",
                                  "[::ffff:10.0.0.1]", "0.0.0.0", "224.0.0.1", "mixed.example"])
def test_private_addresses_are_refused(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    names(monkeypatch, {"mixed.example": [PUBLIC, "192.168.1.1"]})
    for request in (f"CONNECT {host}:443 HTTP/1.1\r\n\r\n", f"CONNECT {host}:80 HTTP/1.1\r\n\r\n",
                    f"GET http://{host}/ HTTP/1.1\r\nHost: {host}\r\n\r\n"):
        answer, reached = talk(monkeypatch, request.encode())
        assert answer.startswith(b"HTTP/1.1 403 ") and not reached


def test_other_ports_and_unknown_names_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, {"family.example": [PUBLIC], "nowhere.example": []})
    for target in ("family.example:8080", "family.example:22", "nowhere.example:443"):
        answer, reached = talk(monkeypatch, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
        assert answer.startswith(b"HTTP/1.1 403 ") and not reached


@pytest.mark.parametrize("sent", [
    b"nonsense\r\n\r\n", b"GET /path HTTP/1.1\r\n\r\n", b"GET ftp://family.example/ HTTP/1.1\r\n\r\n",
    b"CONNECT family.example:x HTTP/1.1\r\n\r\n", b"POST http://family.example/ HTTP/1.1\r\nContent-Length: x\r\n\r\n"])
def test_what_is_not_a_request_is_refused(monkeypatch: pytest.MonkeyPatch, sent: bytes) -> None:
    names(monkeypatch, {"family.example": [PUBLIC]})
    answer, reached = talk(monkeypatch, sent)
    assert answer.startswith(b"HTTP/1.1 400 ") and not reached


def test_a_request_with_endless_headers_goes_nowhere(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, {"family.example": [PUBLIC]})
    head = b"GET http://family.example/ HTTP/1.1\r\nA: " + b"a" * 2 * guard.HEAD_BYTES + b"\r\n\r\n"
    answer, reached = talk(monkeypatch, head)
    assert answer[:12] in (b"", b"HTTP/1.1 400") and not reached


def test_it_connects_to_the_address_it_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"heard " + await reader.read(5))
        await writer.drain()
        writer.close()
    asked = names(monkeypatch, {"family.example": [PUBLIC]})
    answer, reached = talk(monkeypatch, b"CONNECT family.example:443 HTTP/1.1\r\n\r\nhello", echo)
    assert answer == b"HTTP/1.1 200 Connection Established\r\n\r\nheard hello"
    assert reached == [f"{PUBLIC}:443"] and asked.count("family.example") == 1


def test_a_plain_request_goes_through_once_and_the_connection_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bytes] = []

    async def site(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append(await reader.readuntil(b"\r\n\r\n") + await reader.readexactly(5))
        writer.write(b"HTTP/1.1 103 Early Hints\r\nLink: x\r\n\r\n"
                     b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\nContent-Length: 4\r\n\r\nDATA")
        await writer.drain()
        try:  # a site that keeps the connection open for a moment hears nothing more
            seen.append(await asyncio.wait_for(reader.read(100), 0.3))
        except TimeoutError:
            pass
        writer.close()
    names(monkeypatch, {"family.example": [PUBLIC], "other.example": [PUBLIC]})
    answer, reached = talk(monkeypatch, (
        b"POST http://family.example/a?b=c HTTP/1.1\r\nHost: family.example\r\nProxy-Connection: keep-alive\r\n"
        b"Connection: keep-alive\r\nContent-Length: 5\r\n\r\nhello"
        b"GET http://other.example/ HTTP/1.1\r\nHost: other.example\r\n\r\n"), site)
    assert seen == [b"POST /a?b=c HTTP/1.1\r\nHost: family.example\r\nContent-Length: 5\r\nConnection: close\r\n\r\n"
                    b"hello"]
    assert answer == (b"HTTP/1.1 103 Early Hints\r\nLink: x\r\n\r\n"
                      b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nDATA")
    assert reached == [f"{PUBLIC}:80"]


def test_a_site_that_cannot_be_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nobody(ip: str, port: int) -> Any:
        raise OSError

    async def go() -> None:
        monkeypatch.setattr(guard, "connect", nobody)
        with pytest.raises(OSError):
            await guard._reach("family.example", 443)
    names(monkeypatch, {"family.example": [PUBLIC]})
    asyncio.run(go())
