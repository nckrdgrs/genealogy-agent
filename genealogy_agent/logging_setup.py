"""Logging setup (GEN-003): rotating log + per-run logs + run IDs.

- ``logs/agent.log`` — rotating file handler (1 MiB, 5 backups).
- ``logs/runs/<run_id>/run.log`` — one directory per run.
- Every log line carries ``run_id`` (from a context variable, so any
  module's logger includes it) and the module name.
- Secrets are never logged: a redacting filter masks ``api_key`` /
  ``Authorization`` values and the values of known secret env vars
  before a record is emitted. Callers must still avoid logging prompt
  text or personal data beyond a person UUID.
"""

from __future__ import annotations

import contextvars
import logging
import logging.handlers
import os
import re
import uuid
from pathlib import Path

__all__ = [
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


def setup_logging(
    logs_dir: str | Path = "logs",
    run_id: str | None = None,
    level: int = logging.INFO,
) -> tuple[logging.Logger, str, Path]:
    """Configure logging and return ``(logger, run_id, run_dir)``.

    Creates ``<logs_dir>/agent.log`` (rotating) and
    ``<logs_dir>/runs/<run_id>/run.log``. Safe to call repeatedly: handlers
    are only added once per logger name.
    """
    run_id = run_id or new_run_id()
    set_run_id(run_id)
    logs_path = Path(logs_dir)
    run_dir = logs_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    logs_path.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("genealogy_agent")
    logger.setLevel(level)
    logger.propagate = False
    formatter = logging.Formatter(
        "%(asctime)s run_id=%(run_id)s %(name)s %(levelname)s %(message)s"
    )
    run_filter = _RunIdFilter()
    secret_filter = _SecretRedactingFilter()

    agent_log_path = logs_path / "agent.log"
    if not any(
        isinstance(h, logging.handlers.RotatingFileHandler)
        and getattr(h, "baseFilename", "") == str(agent_log_path)
        for h in logger.handlers
    ):
        rotating = logging.handlers.RotatingFileHandler(
            agent_log_path, maxBytes=1_048_576, backupCount=5, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        rotating.addFilter(run_filter)
        rotating.addFilter(secret_filter)
        logger.addHandler(rotating)

    run_log = run_dir / "run.log"
    if not any(
        isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", "") == str(run_log)
        for h in logger.handlers
    ):
        handler = logging.FileHandler(run_log, encoding="utf-8")
        handler.setFormatter(formatter)
        handler.addFilter(run_filter)
        handler.addFilter(secret_filter)
        logger.addHandler(handler)

    return logger, run_id, run_dir
