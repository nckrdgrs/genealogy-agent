"""Local web UI (GEN-110, D9).

``create_app`` builds the FastAPI app; ``run_webui`` serves it on
localhost only. See ``app.py`` and ``server.py``.
"""

from __future__ import annotations

from genealogy_agent.webui.app import create_app
from genealogy_agent.webui.server import DEFAULT_PORT, LOCALHOST, run_webui

__all__ = ["DEFAULT_PORT", "LOCALHOST", "create_app", "run_webui"]
