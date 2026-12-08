"""Shared runner package (GEN-100–104, D8)."""

from genealogy_agent.runner.core import RunResult, SharedRunner
from genealogy_agent.runner.daemon import (
    DaemonAlreadyRunning,
    DaemonLoop,
    DaemonStatus,
    daemon_status,
    start_daemon,
    stop_daemon,
)
from genealogy_agent.runner.reports import (
    family_report_markdown,
    list_run_reports,
    render_run_report,
)

__all__ = [
    "DaemonAlreadyRunning",
    "DaemonLoop",
    "DaemonStatus",
    "RunResult",
    "SharedRunner",
    "daemon_status",
    "family_report_markdown",
    "list_run_reports",
    "render_run_report",
    "start_daemon",
    "stop_daemon",
]
