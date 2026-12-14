"""Daemon mode (GEN-101, D8): sleep between shared-runner sprints.

Cross-platform by construction — no systemd, no fork:

- ``daemon start`` spawns ``python -m genealogy_agent daemon run``
  detached (``start_new_session`` on POSIX,
  ``DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`` on Windows),
  stdout/stderr appended to ``logs/daemon.log``.
- The daemon process holds an exclusive file lock
  (``logs/daemon.lock``; fcntl / msvcrt) for its whole life, so a
  second daemon cannot run even if two starts race. It writes
  ``logs/daemon.pid`` (JSON: pid, started_at, config) for
  status/stop; a stale pidfile from a crashed daemon is detected
  (pid not alive / lock free) and replaced on the next start.
- ``daemon stop`` writes ``logs/daemon.stop``; the loop checks it
  every ``execution.daemon_poll_seconds`` while sleeping, so stop
  is graceful and prompt. If the process does not exit in time,
  stop escalates to SIGTERM (POSIX) / terminate (Windows).
- Quiet hours (``execution.quiet_hours``, local time): no sprint
  starts inside them; the daemon sleeps until they end.
- A sprint that raises is logged and reported by the runner; the
  loop continues after the interval. A killed daemon leaves
  in-progress tasks in SQLite, which the next sprint resumes.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from genealogy_agent.config import AppConfig
from genealogy_agent.runner.core import RunResult, SharedRunner

__all__ = [
    "DaemonAlreadyRunning",
    "DaemonLoop",
    "DaemonStatus",
    "daemon_status",
    "is_quiet_hours",
    "pid_alive",
    "seconds_until_quiet_end",
    "start_daemon",
    "stop_daemon",
]

logger = logging.getLogger(__name__)


class DaemonAlreadyRunning(RuntimeError):
    """A live daemon already holds the lock for this logs dir."""


@dataclass(frozen=True)
class DaemonStatus:
    running: bool
    pid: int | None
    started_at: str = ""
    stale: bool = False


def _pid_path(logs_dir: Path) -> Path:
    return logs_dir / "daemon.pid"


def _lock_path(logs_dir: Path) -> Path:
    return logs_dir / "daemon.lock"


def _stop_path(logs_dir: Path) -> Path:
    return logs_dir / "daemon.stop"


def pid_alive(pid: int) -> bool:
    """Cross-platform liveness check (never signals on Windows)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        ctypes: Any = importlib.import_module("ctypes")
        kernel32 = ctypes.windll.kernel32
        process_query_limited = 0x1000
        handle = kernel32.OpenProcess(process_query_limited, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(
                handle, ctypes.byref(exit_code)
            ):
                return False
            return bool(exit_code.value == 259)  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def daemon_status(
    logs_dir: str | Path,
    *,
    alive: Callable[[int], bool] = pid_alive,
) -> DaemonStatus:
    logs = Path(logs_dir)
    pid_file = _pid_path(logs)
    if not pid_file.is_file():
        return DaemonStatus(running=False, pid=None)
    try:
        data = json.loads(pid_file.read_text(encoding="utf-8"))
        pid = int(data["pid"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return DaemonStatus(running=False, pid=None, stale=True)
    if alive(pid):
        return DaemonStatus(
            running=True, pid=pid,
            started_at=str(data.get("started_at", "")),
        )
    return DaemonStatus(
        running=False, pid=pid,
        started_at=str(data.get("started_at", "")), stale=True,
    )


class _DaemonLock:
    """Exclusive lifetime lock; released by the OS on crash."""

    def __init__(self, logs_dir: Path) -> None:
        self.path = _lock_path(logs_dir)
        self.handle: BinaryIO | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")  # noqa: SIM115 - held for life
        try:
            handle.seek(0)
            if os.name == "nt":
                msvcrt: Any = importlib.import_module("msvcrt")
                if os.fstat(handle.fileno()).st_size == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(
                    handle.fileno(), msvcrt.LK_NBLCK, 1
                )
            else:
                fcntl: Any = importlib.import_module("fcntl")
                fcntl.flock(
                    handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB
                )
        except OSError as exc:
            handle.close()
            raise DaemonAlreadyRunning(
                f"another daemon holds {self.path}"
            ) from exc
        self.handle = handle

    def release(self) -> None:
        if self.handle is None:
            return
        try:
            if os.name == "nt":
                msvcrt: Any = importlib.import_module("msvcrt")
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl: Any = importlib.import_module("fcntl")
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
            self.handle = None


def _parse_quiet(spec: str) -> tuple[int, int] | None:
    """(start_minute, end_minute) of day, or None when disabled."""
    spec = spec.strip()
    if not spec or spec.lower() in ("off", "none"):
        return None
    start, _, end = spec.partition("-")
    def minutes(value: str) -> int:
        hour, _, minute = value.partition(":")
        return int(hour) * 60 + int(minute)
    return minutes(start), minutes(end)


def is_quiet_hours(now: datetime, spec: str) -> bool:
    parsed = _parse_quiet(spec)
    if parsed is None:
        return False
    start, end = parsed
    if start == end:
        return False
    current = now.hour * 60 + now.minute
    if start < end:
        return start <= current < end
    return current >= start or current < end  # wraps midnight


def seconds_until_quiet_end(now: datetime, spec: str) -> float:
    if not is_quiet_hours(now, spec):
        return 0.0
    parsed = _parse_quiet(spec)
    assert parsed is not None
    _start, end = parsed
    end_today = now.replace(
        hour=end // 60, minute=end % 60, second=0, microsecond=0
    )
    if end_today <= now:
        end_today += timedelta(days=1)
    return (end_today - now).total_seconds()


@dataclass
class DaemonLoop:
    """The daemon's sprint/sleep loop (injectable clock/sleep)."""

    runner: SharedRunner
    config: AppConfig
    logs_dir: Path
    now: Callable[[], datetime] = lambda: datetime.now().astimezone()
    sleep: Callable[[float], None] = time.sleep
    config_path: str = ""

    def _stop_requested(self) -> bool:
        return _stop_path(self.logs_dir).is_file()

    def _sleep_checking_stop(self, seconds: float) -> bool:
        """Sleep in poll-sized chunks; True when stop was requested."""
        poll = self.config.execution.daemon_poll_seconds
        remaining = seconds
        while remaining > 0:
            if self._stop_requested():
                return True
            chunk = min(poll, remaining)
            self.sleep(chunk)
            remaining -= chunk
        return self._stop_requested()

    def run(
        self, *, max_cycles: int | None = None
    ) -> list[RunResult]:
        """Hold the lock and sprint/sleep until stopped.

        ``max_cycles`` bounds the loop for tests (one cycle = one
        sprint or one quiet-hours wait).
        """
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        lock = _DaemonLock(self.logs_dir)
        lock.acquire()  # raises DaemonAlreadyRunning
        results: list[RunResult] = []
        logger.info(
            "daemon: loop starting (interval %.0fs, quiet hours %s)",
            self.config.execution.effective_interval_hours * 3600.0,
            self.config.execution.effective_quiet_hours or "off",
        )
        try:
            _stop_path(self.logs_dir).unlink(missing_ok=True)
            _pid_path(self.logs_dir).write_text(
                json.dumps({
                    "pid": os.getpid(),
                    "started_at": datetime.now(UTC).isoformat(),
                    "config": self.config_path,
                }) + "\n",
                encoding="utf-8",
            )
            interval = self.config.execution.effective_interval_hours * 3600.0
            quiet = self.config.execution.effective_quiet_hours
            cycles = 0
            while max_cycles is None or cycles < max_cycles:
                if self._stop_requested():
                    break
                cycles += 1
                now = self.now()
                if is_quiet_hours(now, quiet):
                    wait = seconds_until_quiet_end(now, quiet)
                    logger.info(
                        "daemon: quiet hours (%s), sleeping %.0fs",
                        quiet, wait,
                    )
                    if self._sleep_checking_stop(wait):
                        break
                    continue
                try:
                    results.append(self.runner.run_sprint(mode="daemon"))
                except Exception:
                    logger.exception("daemon sprint crashed; continuing")
                if max_cycles is not None and cycles >= max_cycles:
                    break
                logger.info(
                    "daemon: sprint done; sleeping %.0fs until "
                    "the next sprint", interval,
                )
                if self._sleep_checking_stop(interval):
                    break
        finally:
            _pid_path(self.logs_dir).unlink(missing_ok=True)
            _stop_path(self.logs_dir).unlink(missing_ok=True)
            lock.release()
        return results


def start_daemon(
    *,
    logs_dir: str | Path,
    config_path: Path | None,
    verbose: bool = False,
    quiet: bool = False,
    popen: Callable[..., Any] = subprocess.Popen,
    alive: Callable[[int], bool] = pid_alive,
    wait_seconds: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> DaemonStatus:
    """Spawn the detached daemon process; verify it took the lock."""
    logs = Path(logs_dir)
    logs.mkdir(parents=True, exist_ok=True)
    status = daemon_status(logs, alive=alive)
    if status.running:
        raise DaemonAlreadyRunning(
            f"daemon already running (pid {status.pid})"
        )
    command = [sys.executable, "-m", "genealogy_agent"]
    if config_path is not None:
        command += ["--config", str(config_path)]
    if verbose:
        command.append("-v")
    if quiet:
        command.append("-q")
    command += ["daemon", "run"]
    log_handle = open(logs / "daemon.log", "ab")  # noqa: SIM115
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        process = popen(command, **kwargs)
    finally:
        log_handle.close()
    # The child must win the lock and publish its pid; if it exits
    # (e.g. another daemon won the race) say so instead of lying.
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        current = daemon_status(logs, alive=alive)
        if current.running and current.pid == process.pid:
            return current
        if process.poll() is not None:
            current = daemon_status(logs, alive=alive)
            if current.running:
                raise DaemonAlreadyRunning(
                    f"daemon already running (pid {current.pid})"
                )
            raise RuntimeError(
                f"daemon exited immediately (code {process.returncode});"
                f" see {logs / 'daemon.log'}"
            )
        sleep(0.05)
    raise RuntimeError(
        f"daemon did not publish its pid within {wait_seconds}s;"
        f" see {logs / 'daemon.log'}"
    )


def stop_daemon(
    logs_dir: str | Path,
    *,
    alive: Callable[[int], bool] = pid_alive,
    timeout_seconds: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
    kill: Callable[[int, int], None] = os.kill,
) -> DaemonStatus:
    """Graceful stop via stop-file, escalating to a signal."""
    logs = Path(logs_dir)
    status = daemon_status(logs, alive=alive)
    if not status.running or status.pid is None:
        # Clean stale state so the next start is unambiguous.
        _pid_path(logs).unlink(missing_ok=True)
        _stop_path(logs).unlink(missing_ok=True)
        return status
    _stop_path(logs).write_text("stop\n", encoding="utf-8")
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not alive(status.pid):
            break
        sleep(0.05)
    if alive(status.pid):
        logger.warning(
            "daemon pid %s ignored stop file; signalling", status.pid
        )
        kill(status.pid, signal.SIGTERM)
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline and alive(status.pid):
            sleep(0.05)
    if alive(status.pid):
        raise RuntimeError(f"daemon pid {status.pid} did not stop")
    _pid_path(logs).unlink(missing_ok=True)
    _stop_path(logs).unlink(missing_ok=True)
    return DaemonStatus(running=False, pid=status.pid)
