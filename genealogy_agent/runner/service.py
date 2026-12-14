"""Daemon service management (Sprint 9): Linux/systemd user service.

Owner decision 2026-12-13: the daemon service commands are
**Linux-only**. There is no Windows Task Scheduler or macOS
launchd support — on other platforms install/enable/disable/
uninstall report that clearly. (Manual/cron ``run-once`` runs and
the detached ``daemon start`` remain as they were.)

Commands and semantics:

- ``daemon install`` — write the systemd *user* unit to
  ``~/.config/systemd/user/genealogy-agent.service`` and run
  ``systemctl --user daemon-reload``. Idempotent (rewrites the
  unit). Does **not** enable autostart or start the daemon.
- ``daemon enable`` — ``systemctl --user enable``: autostart at
  login. Does not start it now.
- ``daemon disable`` — ``systemctl --user disable``: no autostart
  at login. Does not stop a running daemon.
- ``daemon uninstall`` — stop + disable, remove the unit file,
  ``daemon-reload``. Idempotent.
- ``daemon start|stop|status`` — unchanged detached-process
  control; ``status`` also reports the service state on Linux.

A user service runs while the user is logged in (or from boot
with ``loginctl enable-linger`` — documented in the README, not
done for you, as it is a system-level choice).
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "SERVICE_NAME",
    "ServiceError",
    "ServiceStatus",
    "UnsupportedPlatformError",
    "daemon_service_status",
    "disable_daemon_service",
    "enable_daemon_service",
    "install_daemon_service",
    "render_unit",
    "uninstall_daemon_service",
    "unit_path",
]

SERVICE_NAME = "genealogy-agent.service"

RunCommand = Callable[..., "subprocess.CompletedProcess[str]"]


class ServiceError(RuntimeError):
    """A systemctl operation failed."""


class UnsupportedPlatformError(ServiceError):
    """Daemon service management is Linux/systemd-only."""


@dataclass(frozen=True)
class ServiceStatus:
    platform: str
    installed: bool
    enabled: bool | None  # None = could not determine / n/a
    active: bool | None
    unit_path: str


def _require_linux(system: str | None) -> str:
    name = system if system is not None else platform.system()
    if name != "Linux":
        raise UnsupportedPlatformError(
            "daemon service management (install/enable/disable/"
            f"uninstall) is Linux/systemd-only; this is {name or 'unknown'}. "
            "Use `genealogy daemon start|stop|status` for a detached "
            "daemon, or schedule `genealogy run-once` with your "
            "platform's scheduler."
        )
    return name


def unit_path(home: Path | None = None) -> Path:
    """Path of the systemd user unit file."""
    base = home if home is not None else Path.home()
    return base / ".config" / "systemd" / "user" / SERVICE_NAME


def _quote(value: str) -> str:
    """Quote one ExecStart argument for systemd."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_unit(
    *,
    config_path: Path | None,
    executable: str | None = None,
    working_dir: Path | None = None,
) -> str:
    """The systemd user unit text for this installation."""
    exe = executable or sys.executable
    args = [exe, "-m", "genealogy_agent"]
    if config_path is not None:
        args += ["--config", str(Path(config_path).resolve())]
    args += ["daemon", "run"]
    exec_start = " ".join(_quote(a) for a in args)
    workdir = working_dir or (
        Path(config_path).resolve().parent if config_path else Path.cwd()
    )
    return (
        "[Unit]\n"
        "Description=Genealogy agent daemon (research sprints)\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={workdir}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=30\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _systemctl(
    args: list[str],
    *,
    run: RunCommand,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    if shutil.which("systemctl") is None and run is subprocess.run:
        raise ServiceError(
            "systemctl not found — daemon service management needs "
            "systemd (Linux). Use `genealogy daemon start` instead."
        )
    result = run(
        ["systemctl", "--user", *args],
        capture_output=True, text=True, check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise ServiceError(
            f"systemctl --user {' '.join(args)} failed "
            f"(exit {result.returncode})"
            + (f": {detail}" if detail else "")
        )
    return result


def install_daemon_service(
    *,
    config_path: Path | None,
    home: Path | None = None,
    system: str | None = None,
    run: RunCommand = subprocess.run,
    executable: str | None = None,
) -> Path:
    """Write the unit + daemon-reload. Idempotent; no enable/start."""
    _require_linux(system)
    path = unit_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_unit(config_path=config_path, executable=executable),
        encoding="utf-8",
    )
    _systemctl(["daemon-reload"], run=run)
    return path


def _require_installed(home: Path | None) -> Path:
    path = unit_path(home)
    if not path.is_file():
        raise ServiceError(
            f"daemon service is not installed ({path} missing) — "
            "run `genealogy daemon install` first."
        )
    return path


def enable_daemon_service(
    *,
    home: Path | None = None,
    system: str | None = None,
    run: RunCommand = subprocess.run,
) -> Path:
    """Enable autostart at login (does not start it now)."""
    _require_linux(system)
    path = _require_installed(home)
    _systemctl(["enable", SERVICE_NAME], run=run)
    return path


def disable_daemon_service(
    *,
    home: Path | None = None,
    system: str | None = None,
    run: RunCommand = subprocess.run,
) -> Path:
    """Disable autostart at login (does not stop a running daemon)."""
    _require_linux(system)
    path = _require_installed(home)
    _systemctl(["disable", SERVICE_NAME], run=run)
    return path


def uninstall_daemon_service(
    *,
    home: Path | None = None,
    system: str | None = None,
    run: RunCommand = subprocess.run,
) -> Path:
    """Stop + disable, remove the unit, daemon-reload. Idempotent."""
    _require_linux(system)
    path = unit_path(home)
    if path.is_file():
        # Best-effort stop/disable: a unit systemd has forgotten
        # must not block removing the file.
        _systemctl(["disable", "--now", SERVICE_NAME], run=run, check=False)
        path.unlink()
        _systemctl(["daemon-reload"], run=run)
    return path


def daemon_service_status(
    *,
    home: Path | None = None,
    system: str | None = None,
    run: RunCommand = subprocess.run,
) -> ServiceStatus:
    """Installed/enabled/active state (never raises for non-Linux)."""
    name = system if system is not None else platform.system()
    path = unit_path(home)
    if name != "Linux":
        return ServiceStatus(
            platform=name, installed=False, enabled=None,
            active=None, unit_path=str(path),
        )
    installed = path.is_file()
    enabled: bool | None = None
    active: bool | None = None
    if installed:
        result = _systemctl(
            ["is-enabled", SERVICE_NAME], run=run, check=False
        )
        enabled = result.stdout.strip() == "enabled"
        result = _systemctl(
            ["is-active", SERVICE_NAME], run=run, check=False
        )
        active = result.stdout.strip() == "active"
    return ServiceStatus(
        platform=name, installed=installed, enabled=enabled,
        active=active, unit_path=str(path),
    )
