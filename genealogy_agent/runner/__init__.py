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
from genealogy_agent.runner.service import (
    ServiceError,
    ServiceStatus,
    UnsupportedPlatformError,
    daemon_service_status,
    disable_daemon_service,
    enable_daemon_service,
    install_daemon_service,
    uninstall_daemon_service,
)

__all__ = [
    "DaemonAlreadyRunning",
    "DaemonLoop",
    "DaemonStatus",
    "RunResult",
    "ServiceError",
    "ServiceStatus",
    "SharedRunner",
    "UnsupportedPlatformError",
    "daemon_service_status",
    "daemon_status",
    "disable_daemon_service",
    "enable_daemon_service",
    "install_daemon_service",
    "family_report_markdown",
    "list_run_reports",
    "render_run_report",
    "start_daemon",
    "stop_daemon",
    "uninstall_daemon_service",
]
