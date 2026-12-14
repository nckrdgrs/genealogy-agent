"""Serve the local web UI (GEN-110).

The UI binds **127.0.0.1 only** — never ``0.0.0.0``. There is no auth
in v1: anyone on this machine can reach it, no one else can. That is
documented on every page and in the README. The host is a constant,
not a setting, so no config value can accidentally expose it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from genealogy_agent.config import AppConfig
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui.app import create_app

__all__ = ["DEFAULT_PORT", "LOCALHOST", "run_webui"]

logger = logging.getLogger(__name__)

LOCALHOST = "127.0.0.1"
DEFAULT_PORT = 8000


def run_webui(
    data_dir: str | Path,
    *,
    port: int = DEFAULT_PORT,
    cutoff_years: int = 110,
    include_living: bool = False,
    evidence_dir: str | Path | None = None,
    auto_add_threshold: int = 85,
    propose_threshold: int = 60,
    lead_threshold: int = 40,
    app_config: AppConfig | None = None,
    logs_dir: str | Path | None = None,
    runner_factory: Callable[[TreeStore], Any] | None = None,
) -> None:
    """Start the review UI on localhost.

    Blocks until interrupted (Ctrl+C). The host is fixed to
    127.0.0.1 by construction — callers cannot pass another host.
    The band thresholds only decide which band label a score is
    shown with (GEN-063).
    """
    import uvicorn

    app = create_app(
        data_dir,
        cutoff_years=cutoff_years,
        include_living=include_living,
        evidence_dir=evidence_dir,
        auto_add_threshold=auto_add_threshold,
        propose_threshold=propose_threshold,
        lead_threshold=lead_threshold,
        app_config=app_config,
        logs_dir=logs_dir,
        runner_factory=runner_factory,
    )
    logger.info(
        "webui: serving local only at http://%s:%d/queue "
        "(no login in v1: anyone on this machine can reach it, "
        "no one else can)",
        LOCALHOST, port,
    )
    uvicorn.run(app, host=LOCALHOST, port=port)
