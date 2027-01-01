"""The only way out for the browser: a small proxy that refuses every address that is not public.

It connects only to an address it has just checked, because a site may give another answer the next time it is asked.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable
from urllib.parse import urlsplit

PORTS = (80, 443)
CONNECT_SECONDS = 15
HEAD_BYTES = 64 * 1024  # the longest list of headers that is read
CHUNK = 64 * 1024
STOP_SECONDS = 5

log = logging.getLogger(__name__)

Reader = asyncio.StreamReader
Writer = asyncio.StreamWriter


class Refused(Exception):
    """The address is not one that a page may open."""


class Malformed(Exception):
    """What arrived is not a request or an answer that the guard understands."""


async def addresses(host: str, port: int) -> list[str]:
    """Every address a host has now, or a refusal if any of them is on this computer or the home network."""
    if port not in PORTS:
        raise Refused(f"port {port} is not for web pages")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise Refused("it could not be found") from exc
    result = list(dict.fromkeys(str(x[4][0]) for x in found))
    for address in result:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise Refused("it is on a private network")
    if not result:
        raise Refused("it could not be found")
    return result


async def connect(ip: str, port: int) -> tuple[Reader, Writer]:
    """Open a connection. Nothing else here does, so that tests can replace it."""
    return await asyncio.wait_for(asyncio.open_connection(ip, port, limit=HEAD_BYTES), CONNECT_SECONDS)


async def _reach(host: str, port: int) -> tuple[Reader, Writer]:
    failed: Exception = OSError("no address")
    for ip in await addresses(host, port):
        try:
            return await connect(ip, port)
        except (OSError, TimeoutError) as exc:
            failed = exc
    raise failed


async def _copy(reader: Reader, writer: Writer) -> None:
    while data := await reader.read(CHUNK):
        writer.write(data)
        await writer.drain()


async def _copy_body(reader: Reader, writer: Writer, length: int) -> None:
    while length > 0 and (data := await reader.read(min(CHUNK, length))):
        length -= len(data)
        writer.write(data)
        await writer.drain()


async def _tunnel(a_reader: Reader, a_writer: Writer, b_reader: Reader, b_writer: Writer) -> None:
    """Copy both ways until either side ends. Nothing useful follows that, and a site could hold its side open."""
    ways = [asyncio.ensure_future(x) for x in (_copy(a_reader, b_writer), _copy(b_reader, a_writer))]
    try:
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for way in ways:
            way.cancel()
        await asyncio.gather(*ways, return_exceptions=True)


async def _head(reader: Reader) -> tuple[str, list[str]]:
    """The first line and the headers of a request or an answer."""
    try:
        text = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
    except asyncio.LimitOverrunError as exc:
        raise Malformed from exc
    first, *headers = text[:-4].split("\r\n")
    return first, headers


def _joined(first: str, headers: list[str]) -> bytes:
    """A head again, without what concerns only one connection, and with word that this one ends."""
    kept = [h for h in headers if not h.lower().startswith(("connection:", "keep-alive:", "proxy-"))]
    return "\r\n".join([first, *kept, "Connection: close", "", ""]).encode("latin-1")


def _body_length(headers: list[str]) -> int:
    for header in headers:
        name, _, value = header.partition(":")
        if name.lower() == "transfer-encoding":
            raise Malformed  # browsers give the length
        if name.lower() == "content-length":
            if not value.strip().isdigit():
                raise Malformed
            return int(value)
    return 0


async def _answer(writer: Writer, status: str) -> None:
    writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()


class Guard:
    """The proxy, on a free port of this container alone."""

    def __init__(self) -> None:
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task[None]] = set()
        self.address = ""

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, limit=HEAD_BYTES)
        self.address = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def stop(self) -> None:
        if self._server:
            self._server.close()
        for task in self._open:
            task.cancel()
        if self._open:
            await asyncio.wait(self._open, timeout=STOP_SECONDS)

    async def _serve(self, reader: Reader, writer: Writer) -> None:
        task = asyncio.current_task()
        assert task
        self._open.add(task)
        try:
            await self._one(reader, writer)
        except asyncio.CancelledError:
            pass  # the guard is stopping
        except (OSError, EOFError, Malformed) as exc:
            log.debug("A connection ended early (%s)", type(exc).__name__)
        finally:
            self._open.discard(task)
            writer.close()

    async def _one(self, reader: Reader, writer: Writer) -> None:
        try:
            first, headers = await _head(reader)
            method, target, _ = first.split(" ")
            tunnel = method == "CONNECT"
            parts = urlsplit(f"//{target}" if tunnel else target)
            host, port = parts.hostname or "", parts.port or (443 if tunnel else 80)
            if not host or (not tunnel and parts.scheme != "http"):
                raise Malformed
            length = 0 if tunnel else _body_length(headers)
        except (Malformed, ValueError):
            return await _answer(writer, "400 Bad Request")
        try:
            there_reader, there_writer = await _reach(host, port)
        except Refused as exc:
            log.info("A page was kept from %s, because %s", host, exc)
            return await _answer(writer, "403 Forbidden")
        except (OSError, TimeoutError):
            log.debug("%s could not be reached", host)
            return await _answer(writer, "502 Bad Gateway")
        try:
            if tunnel:
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                await _tunnel(reader, writer, there_reader, there_writer)
            else:
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                there_writer.write(_joined(f"{method} {path} HTTP/1.1", headers))
                await self._exchange(_copy_body(reader, there_writer, length), there_reader, writer)
        finally:
            there_writer.close()

    @staticmethod
    async def _exchange(body: Awaitable[None], there: Reader, writer: Writer) -> None:
        """Send a request's body while its one answer is copied back.

        The answer says that the connection ends. Otherwise the browser would send its next request down it, which may
        be for another host.
        """
        sending = asyncio.ensure_future(body)
        try:
            while True:
                first, headers = await _head(there)
                if not first.split(" ")[1:2] or not first.split(" ")[1].startswith("1"):
                    break
                writer.write("\r\n".join([first, *headers, "", ""]).encode("latin-1"))  # more is still to come
            writer.write(_joined(first, headers))
            await _copy(there, writer)
        finally:
            sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)
