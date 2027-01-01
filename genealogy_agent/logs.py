"""The app's own log: everything the code reports, kept in files under /data/logs and shown on the Logs page.

It is kept apart from the database, so that writing it can never hold up or break the work it describes. Modules report
with Python's own ``logging``. Keys are taken out here, whoever logs them, but passwords must never be logged at all.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from collections.abc import Iterable
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

KEEP = 20_000  # entries the Logs page can show
FILE_BYTES = 5_000_000
OLD_FILES = 2  # kept beside the one being written
LONGEST = 4_000  # characters of one message
LONGEST_TRACE = 20_000
SHORTEST_KEY = 8  # anything shorter could be an ordinary word

LEVELS = {"detail": logging.DEBUG, "normal": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}
# The parts of the app as the page names them, and the modules that belong to each. The rest are "App".
AREAS = {
    "Agent": ("agent", "health", "digest", "guided", "strategy"),
    "Jobs": ("actions",),
    "Sources": ("connectors", "downloads", "fitting", "sourcebook"),
    "Models": ("llm", "judgetest", "modeltest", "benchmark"),
    "Records": ("artifacts", "extraction", "inbox", "ocr", "private"),
    "Database": ("db", "backup", "gedcom"),
    "Settings": ("settings", "sign_in"),
    "Pages": ("app", "routes")}
_AREA = {module: area for area, modules in AREAS.items() for module in modules}

_keys: set[str] = set()


def protect(key: str) -> None:
    """Keep a key out of everything logged from now on."""
    if len(key) >= SHORTEST_KEY:
        _keys.add(key)


def hide(text: str, secrets: Iterable[str]) -> str:
    """Take keys out of a text, also as they are written in an address."""
    for secret in secrets:
        for form in {secret, quote(secret, safe=""), quote_plus(secret)} - {""}:
            text = text.replace(form, "•••")
    return text


def _area(logger: str) -> str:
    package, _, rest = logger.partition(".")
    return _AREA.get(rest.partition(".")[0], "App") if package == "genealogy_agent" else "App"


class _Plain(logging.Formatter):
    """One line for the container's log, without keys."""

    def format(self, record: logging.LogRecord) -> str:
        return hide(super().format(record), tuple(_keys))


class _File(RotatingFileHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        """Say nothing of a full disk here. Whatever else fails because of it says so."""


class Journal(logging.Handler):
    """The latest entries in memory for the page, and all of them in files until these have grown too large."""

    def __init__(self, folder: Path) -> None:
        super().__init__(logging.DEBUG)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "app.log"
        self._trace = logging.Formatter()
        self._entries: deque[dict[str, Any]] = deque(maxlen=KEEP)
        for n in range(OLD_FILES, -1, -1):
            self._load(path.with_name(f"{path.name}.{n}") if n else path)
        self._last: int = self._entries[-1]["id"] if self._entries else 0
        self._file = _File(path, maxBytes=FILE_BYTES, backupCount=OLD_FILES, encoding="utf-8")

    def _load(self, path: Path) -> None:
        """Take in what was logged before the app was restarted."""
        if not path.is_file():
            return
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                    self._entries.append({"id": int(entry["id"]), **{
                        k: str(entry[k]) for k in ("at", "level", "area", "worker", "text", "trace")}})
                except (ValueError, KeyError, TypeError):  # a line cut short when the app was stopped
                    continue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            keys = tuple(_keys)
            trace = self._trace.formatException(record.exc_info) if record.exc_info and record.exc_info[0] else ""
            self._last += 1
            entry = {
                "id": self._last,
                "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
                "level": next((name for name, n in reversed(LEVELS.items()) if record.levelno >= n), "detail"),
                "area": _area(record.name), "worker": record.threadName or "",
                "text": hide(record.getMessage(), keys)[:LONGEST],
                # The end of a trace says what went wrong.
                "trace": hide(trace, keys)[-LONGEST_TRACE:]}
            self._entries.append(entry)
            self._file.emit(logging.makeLogRecord({"msg": json.dumps(entry, ensure_ascii=True)}))
        except Exception:  # the log must never break the work it describes
            self.handleError(record)

    def _matching(self, level: str, area: str, text: str) -> list[dict[str, Any]]:
        """Entries at a level or above, newest first."""
        self.acquire()
        try:
            entries = list(self._entries)
        finally:
            self.release()
        least, words = LEVELS.get(level, logging.DEBUG), text.casefold().split()
        return [x for x in reversed(entries) if LEVELS.get(x["level"], 0) >= least and area in ("", x["area"])
                and all(w in f"{x['text']} {x['worker']} {x['trace']}".casefold() for w in words)]

    def page(self, *, level: str = "", area: str = "", text: str = "", before: int = 0, after: int = 0,
             limit: int = 200) -> dict[str, Any]:
        """Some entries, newest first: those older than ``before``, or only those newer than ``after``."""
        latest = self._last
        found = [x for x in self._matching(level, area, text) if x["id"] > after and (not before or x["id"] < before)]
        return {"entries": found[:limit], "more": len(found) > limit, "latest": latest, "areas": [*AREAS, "App"]}

    def as_text(self, *, level: str = "", area: str = "", text: str = "") -> str:
        """The same as a plain text, oldest first."""
        return "".join(f"{x['at']} {x['level'].upper():7} {x['area']:8} [{x['worker']}] {x['text']}\n"
                       + (f"{x['trace']}\n" if x["trace"] else "") for x in reversed(self._matching(level, area, text)))

    def close(self) -> None:
        self._file.close()
        super().close()


_handlers: list[logging.Handler] = []


def start(folder: Path) -> Journal:
    """Keep everything the app reports from now on. Only errors also go to the container's log, which has no limit
    to its size and is easily passed on with the names in it.
    """
    stop()
    journal = Journal(folder)
    console = logging.StreamHandler()
    console.setFormatter(_Plain("%(levelname)s: %(message)s"))
    console.addFilter(lambda r: r.levelno >= logging.ERROR or r.name.startswith("uvicorn"))
    root = logging.getLogger()
    for handler in (journal, console):
        root.addHandler(handler)
        _handlers.append(handler)
    # The libraries stay at warnings. httpx would otherwise log every address whole, with the key in it.
    logging.getLogger("genealogy_agent").setLevel(logging.DEBUG)
    logging.getLogger("uvicorn").setLevel(logging.INFO)
    return journal


def stop() -> None:
    while _handlers:
        handler = _handlers.pop()
        logging.getLogger().removeHandler(handler)
        handler.close()
