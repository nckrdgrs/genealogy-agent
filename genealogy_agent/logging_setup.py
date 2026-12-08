"""Logging setup (GEN-003, console handler GEN-164).

- ``logs/agent.log`` — rotating file handler (1 MiB, 5 backups).
- ``logs/runs/<run_id>/run.log`` — one directory per run.
- Terminal: an additional console handler on **stderr** at the
  configured verbosity (``logging.console_level``, default INFO;
  OFF = no console handler). Stdout is never used for logs, so
  ``status --json`` and exports stay clean. The console format is
  compact (``HH:MM:SS LEVEL logger: message``); the file format
  is unchanged and keeps the full timestamp + run_id.
- Every log line carries ``run_id`` (from a context variable, so any
  module's logger includes it) and the module name.
- Secrets are never logged: a redacting filter masks ``api_key`` /
  ``Authorization`` values and the values of known secret env vars
  before a record is emitted — on the console handler too.
  Callers must still avoid logging prompt text or personal data
  beyond a person UUID.
"""

from __future__ import annotations

import contextvars
import logging
import logging.handlers
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

__all__ = [
    "console_level_value",
    "get_run_id",
    "new_run_id",
    "set_run_id",
    "setup_logging",
]

_RUN_ID: contextvars.ContextVar[str] = contextvars.ContextVar("genealogy_run_id", default="-")

_SECRET_PATTERNS = (
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)([^'\"\s,}]+)"),
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)([^\s'\"]+)"),
    re.compile(r"(?i)(password\s*[:=]\s*['\"]?)([^'\"\s,}]+)"),
)

_SECRET_ENV_VARS = ("GENEALOGY_LLM_API_KEY",)
# Any env var whose NAME looks like a credential is redacted by
# value too (GEN-130): future providers name their secret via
# sources.<name>.credential_env, and the redactor must cover it
# without a code change per provider.
_SECRET_ENV_NAME_RE = re.compile(
    r"(?i)(api[_-]?key|password|passwd|secret|token|credential)"
)


def new_run_id() -> str:
    """Generate a fresh run ID (uuid4 hex)."""
    return uuid.uuid4().hex


def set_run_id(run_id: str) -> None:
    _RUN_ID.set(run_id)


def get_run_id() -> str:
    return _RUN_ID.get()


class _RunIdFilter(logging.Filter):
    """Inject the current run_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = get_run_id()
        return True


class _SecretRedactingFilter(logging.Filter):
    """Mask secret values in log messages before they are emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = message
        for pattern in _SECRET_PATTERNS:
            redacted = pattern.sub(r"\1***", redacted)
        for var, value in os.environ.items():
            if not value or len(value) < 4:
                continue
            if var in _SECRET_ENV_VARS or _SECRET_ENV_NAME_RE.search(var):
                if value in redacted:
                    redacted = redacted.replace(value, "***")
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


class _ConsoleHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Console log handler writing to the *current* ``sys.stderr``.

    The stream is resolved at emit time, not captured at setup, so
    terminal redirection (and test capture) always sees the lines
    on stderr — never stdout (GEN-164).
    """

    # Marker so repeat setup_logging calls find and reuse this
    # handler instead of stacking duplicates.
    _genealogy_console = True

    def __init__(self, level: int) -> None:
        super().__init__(stream=sys.stderr)
        self.setLevel(level)

    @property
    def stream(self) -> Any:
        return sys.stderr

    @stream.setter
    def stream(self, value: Any) -> None:
        self._stream = value


_CONSOLE_LEVEL_VALUES = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def console_level_value(console_level: str | int | None) -> int | None:
    """Numeric level for a console_level setting; None means OFF.

    Accepts the config strings (case-insensitive) or a numeric
    ``logging`` level. Raises ValueError on anything else — config
    validation normally catches this first (GEN-164).
    """
    if console_level is None:
        return None
    if isinstance(console_level, int):
        return console_level
    level = console_level.strip().upper()
    if level == "OFF":
        return None
    try:
        return _CONSOLE_LEVEL_VALUES[level]
    except KeyError:
        raise ValueError(
            "logging.console_level must be one of "
            "DEBUG, INFO, WARNING, ERROR, CRITICAL, OFF "
            f"(got {console_level!r})"
        ) from None


def setup_logging(
    logs_dir: str | Path = "logs",
    run_id: str | None = None,
    level: int = logging.INFO,
    console_level: str | int | None = "INFO",
) -> tuple[logging.Logger, str, Path]:
    """Configure logging and return ``(logger, run_id, run_dir)``.

    Creates ``<logs_dir>/agent.log`` (rotating) and
    ``<logs_dir>/runs/<run_id>/run.log`` at ``level`` — file
    logging is exactly as before GEN-164 — plus, unless
    ``console_level`` is OFF/None, a console handler on stderr at
    that verbosity. Safe to call repeatedly: handlers are only
    added once per logger name, and a changed ``console_level``
    between calls updates (or removes) the existing console
    handler instead of stacking a second one.
    """
    console_value = console_level_value(console_level)
    run_id = run_id or new_run_id()
    set_run_id(run_id)
    logs_path = Path(logs_dir)
    run_dir = logs_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    logs_path.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("genealogy_agent")
    # The logger itself must pass the most verbose of the file and
    # console levels; each handler then filters to its own level,
    # so console DEBUG never leaks into the files and console
    # WARNING never suppresses file INFO.
    logger.setLevel(
        level if console_value is None else min(level, console_value)
    )
    logger.propagate = False
    formatter = logging.Formatter(
        "%(asctime)s run_id=%(run_id)s %(name)s %(levelname)s %(message)s"
    )
    run_filter = _RunIdFilter()
    secret_filter = _SecretRedactingFilter()

    agent_log_path = logs_path / "agent.log"
    rotating_handlers = [
        h
        for h in logger.handlers
        if isinstance(h, logging.handlers.RotatingFileHandler)
        and getattr(h, "baseFilename", "") == str(agent_log_path)
    ]
    if not rotating_handlers:
        rotating = logging.handlers.RotatingFileHandler(
            agent_log_path, maxBytes=1_048_576, backupCount=5, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        rotating.addFilter(run_filter)
        rotating.addFilter(secret_filter)
        logger.addHandler(rotating)
        rotating_handlers = [rotating]
    for rotating_handler in rotating_handlers:
        rotating_handler.setLevel(level)

    run_log = run_dir / "run.log"
    run_handlers = [
        h
        for h in logger.handlers
        if isinstance(h, logging.FileHandler)
        and not isinstance(h, logging.handlers.RotatingFileHandler)
        and getattr(h, "baseFilename", "") == str(run_log)
    ]
    if not run_handlers:
        run_handler = logging.FileHandler(run_log, encoding="utf-8")
        run_handler.setFormatter(formatter)
        run_handler.addFilter(run_filter)
        run_handler.addFilter(secret_filter)
        logger.addHandler(run_handler)
        run_handlers = [run_handler]
    for run_handler in run_handlers:
        run_handler.setLevel(level)

    console_handlers = [
        h for h in logger.handlers if getattr(h, "_genealogy_console", False)
    ]
    if console_value is None:
        for stale_console in console_handlers:
            logger.removeHandler(stale_console)
            stale_console.close()
    elif console_handlers:
        # Reuse the existing handler; a level change takes effect.
        console_handler = console_handlers[0]
        console_handler.setLevel(console_value)
        for extra in console_handlers[1:]:
            logger.removeHandler(extra)
            extra.close()
    else:
        console_handler = _ConsoleHandler(console_value)
        console_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s",
                datefmt="%H:%M:%S",
            )
        )
        console_handler.addFilter(run_filter)
        console_handler.addFilter(secret_filter)
        logger.addHandler(console_handler)

    return logger, run_id, run_dir
