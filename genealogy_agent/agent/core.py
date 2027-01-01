"""The research loop: small saved steps, repeated until every ancestor is proven or every search is spent."""

from __future__ import annotations

import errno
import logging
import sqlite3
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .. import digest
from ..actions import ActionLog
from ..artifacts import Library
from ..backup import Backups
from ..balance import Balance
from ..connectors import Registry
from ..db import Database, now
from ..health import Health
from ..judgetest import JudgeTest
from ..llm import Model
from ..payoff import Payoff
from ..review import Review
from ..settings import SettingsFile
from ..tree import slots
from .base import _Here
from .planning import PlanningMixin

log = logging.getLogger(__name__)

READS_IN_A_ROW = 5  # depositions before other work gets a turn
BACKUP_RETRY = timedelta(hours=1)  # after a daily backup that failed
HELD_UP = timedelta(days=1)  # a model or an appeal that cannot go on for this long calls for the user
SOURCE_DOWN = timedelta(days=3)
MANY = 5  # pieces of work that keep failing before the user hears of it
SLOW_LOOK = 1.0  # seconds a stage may look for work, and find none, before the log mentions it


def _whole_app(exc: Exception) -> bool:
    """Whether a failure would stop any work, such as a full disk, rather than only the work at hand."""
    return isinstance(exc, sqlite3.OperationalError) or (
        isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EROFS, errno.EIO, errno.EDQUOT))


class Agent(PlanningMixin):  # which builds on all the other parts
    def __init__(self, db: Database, settings: SettingsFile, library: Library, registry: Registry, model: Model,
                 actions: ActionLog | None = None, backups: Backups | None = None, judges: JudgeTest | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.db, self.settings, self.library = db, settings, library
        self.registry, self.model, self.clock, self.judges = registry, model, clock, judges
        self.actions = actions or ActionLog(db)
        self.backups = backups or Backups(db, library)
        self._activities = {}
        self.blockers = {}
        self.review = Review(db)
        self.payoff = Payoff(db, clock)
        self.unadvised = {}
        self.unheard = {}
        self._stay = ""
        self._stuck = None
        self._heard = []
        self._stop = threading.Event()
        self._threads: dict[str, threading.Thread] = {}
        self._wakes: dict[str, threading.Event] = {}
        self.health = Health(clock, db)
        with db.tx() as conn:  # up to 4.11.0 records were given up because a model without eyes was asked
            conn.execute("UPDATE artifact SET status = 'new', attempts = 0, error = '' WHERE status = 'failed' "
                         "AND error LIKE '%image input is not supported%'")
        self._here = _Here()
        self._turns = defaultdict(threading.RLock)
        self._doubted = None
        self._reads = 0
        self.balance = Balance()
        self._waits = False
        self._begun = {}
        self._chosen = {}
        self._working = None
        self._began: dict[str, datetime] = {}  # when each worker began the step it is on
        self._backup_after: datetime | None = None  # no new try before this, because the last backup failed

    # Running --------------------------------------------------------------------

    def start(self) -> None:
        """Weigh evidence and search for it at the same time, so that a slow model never holds up a search."""
        for name, stages in (("evidence", self._evidence_stages), ("searches", lambda: [self._research_one])):
            self._wakes[name] = threading.Event()
            self._threads[name] = threading.Thread(target=self._run, args=(name, stages), name=name, daemon=True)
        for thread in self._threads.values():
            thread.start()
        log.info("The agent started")

    def stop(self, timeout: float = 8) -> None:
        log.info("Stopping the agent")
        self._stop.set()
        self.wake()
        until = time.monotonic() + timeout
        for thread in self._threads.values():
            thread.join(max(0, until - time.monotonic()))
            if thread.is_alive():
                log.warning("%s was still at work when the app closed", thread.name)

    def wake(self) -> None:
        """Look for work now instead of waiting out the pause between checks."""
        for event in self._wakes.values():
            event.set()

    def retry_model(self) -> None:
        """Forget earlier model failures, because the settings have changed."""
        self.health.reset()
        self.model.forget()
        self.blockers.clear()
        self.wake()

    def _run(self, name: str, stages: Callable[[], list[Callable[[], bool]]]) -> None:
        self._here.name = name
        failures = 0
        while not self._stop.is_set():
            pause = 0.2
            try:
                if name == "evidence":
                    self._daily_backup()
                    self._weekly_summary()
                if self.db.get("paused", False):
                    self._doing("Paused", idle=True)
                    pause = 30
                elif not self._working_hours():
                    s = self.settings.get()
                    self._doing(f"Resting until {s.work_from:02d}:00", idle=True)
                    pause = 60
                elif self.step(stages()):
                    for other, event in self._wakes.items():
                        if other != name:
                            event.set()  # what one finds is work for the other
                else:
                    pause = 5 if name == "searches" and self._stay else 20  # a source is often back in seconds
                failures = 0
            except Exception as exc:  # the service must outlive any single failure
                failures += 1
                log.exception("Research step failed")
                pause = min(30 * 2**failures, 1800)
                log.info("The next try is in %d s", pause)
                self._doing("A step failed. Trying again shortly.")
                if failures in (1, 5):
                    try:
                        self.db.log("app", "error", f"A research step failed ({type(exc).__name__}). Details are on "
                                                    "the Logs page.")
                    except Exception:
                        log.exception("Could not record the failure")
            self._wakes[name].wait(pause)
            self._wakes[name].clear()

    def _working_hours(self) -> bool:
        s = self.settings.get()
        hour = self.clock().astimezone(ZoneInfo(s.timezone)).hour
        if s.work_from < s.work_to:
            return s.work_from <= hour < s.work_to
        return hour >= s.work_from or hour < s.work_to

    def resting(self) -> bool:
        """True while the user has paused the work, or outside its hours."""
        return self.db.get("paused", False) or not self._working_hours()

    def _daily_backup(self) -> None:
        """Back up once a day. One that fails is tried again later and never holds up the work."""
        if self._backup_after and self.clock() < self._backup_after:
            return
        last = self.db.get("last_backup")
        if last and self.clock() - datetime.fromisoformat(last) < timedelta(days=1):
            return
        try:
            self.backups.run("daily")
        except (OSError, sqlite3.Error):
            log.exception("The daily backup failed")
            self._backup_after = self.clock() + BACKUP_RETRY
            return
        self._backup_after = None
        self.db.set("last_backup", self.clock().isoformat())

    def _weekly_summary(self) -> None:
        if digest.make(self.db, self.clock(), (s := self.settings.get()).timezone, s.check_known):
            self.db.log("agent", "summary", "Summed up last week. The summary is on the Results page.")

    @property
    def activity(self) -> dict[str, Any]:
        """What the agent is doing, which may be two things at once."""
        found = [self._activities[x] for x in sorted(self._activities)]
        # With both idle, the one that searches knows best whether anything is left to look for.
        busy = [x for x in found if not x["idle"]] or found[-1:]
        if not busy:
            return {"text": "Starting", "person_id": None, "since": now()}
        text = " Meanwhile: ".join(x["text"] if x is busy[-1] else x["text"].rstrip(".") + "." for x in busy)
        return {**busy[0], "text": text, "person_id": next((x["person_id"] for x in busy if x["person_id"]), None)}

    # One step -------------------------------------------------------------------

    def step(self, stages: list[Callable[[], bool]] | None = None) -> bool:
        """Do one small piece of work, of any kind or of those given. False means there is nothing to do right now."""
        name = self._here.name
        self._began[name] = self.clock()
        try:
            if stages is None:
                stages = self._evidence_stages()
                stages.insert(-1 if stages[-1] == self._read_one else len(stages), self._research_one)
            return self._step(stages)
        finally:
            self._began.pop(name, None)
            if name != "searches":  # one worker keeps the record of what is held up
                self._note_trouble()

    def _evidence_stages(self) -> list[Callable[[], bool]]:
        # What has been read is used before more is read, so that every deposition counts at once.
        stages = [self._grade, self._look_one, self._compare_one, self._interrogate_one, self._test_judges,
                  self._rule_one, self._doubt_one, self._advise_one, self._answer_one, self._screen_leads,
                  self._extend_one]
        # A large pile of records must not hold up everything else.
        after = stages.index(self._compare_one) + 1
        stages.insert(after if self._reads < READS_IN_A_ROW else len(stages), self._read_one)
        return stages

    def _step(self, stages: list[Callable[[], bool]]) -> bool:
        for stage in stages:
            if self._attempt(stage):
                self._stuck = None
                if stage not in (self._compare_one, self._look_one):
                    self._reads = self._reads + 1 if stage == self._read_one else 0
                return True
        if not slots(self.db, 1):
            self._doing("Waiting for an active tree with a starting person", idle=True)
        elif self._waits and (why := self.held_back()):
            self._doing(why, idle=True)
        elif self._stay:
            self._doing(self._stay, self.db.get("focus"), idle=True)
        else:
            self._doing("Watching for new records. Everything that can be opened now has been.", idle=True)
        return False

    def _attempt(self, stage: Callable[[], bool]) -> bool:
        """Run one stage. Work that fails in a way nobody foresaw is set aside, so the rest carries on."""
        name = stage.__name__
        if self.health.resting(name):
            return False
        self._here.item, self._here.fell_back = None, False
        try:
            # When a model turns out to be down and another can take over, there is work to do at once.
            began = time.monotonic()
            done = stage() or self._here.fell_back
            took = time.monotonic() - began
            if done or took >= SLOW_LOOK:
                log.debug("%s %s in %.2f s%s", name.strip("_"), "did some work" if done else "found nothing to do",
                          took, f", on {self._here.item}" if done and self._here.item else "")
            return done
        except Exception as exc:
            if _whole_app(exc):
                raise
            log.exception("Research step %s failed on %s", name, self._here.item)
            self.health.set_aside(self._here.item or name)
            self.db.log("app", "error", f"“{self.activity['text']}” failed ({type(exc).__name__}). It is set aside for "
                                        "a while and the other work goes on. Details are on the Logs page.")
            return True

    # Alarms ---------------------------------------------------------------------------

    def _note_trouble(self) -> None:
        """Keep the time since when each thing has been held up. A restart does not hide how long it has been."""
        held = self.db.get("held_up", {})
        found = {*list(self.blockers), *(f"source {r['source']}" for r in self.db.all(
            "SELECT source FROM source_state WHERE failures > 0"))}
        if found != set(held):
            log.info("Held up now: %s", ", ".join(sorted(found)) or "nothing")
            self.db.set("held_up", {k: held.get(k, self.clock().isoformat()) for k in sorted(found)})

    def alarms(self) -> list[str]:
        """What has been stuck for so long that the user should look at it."""
        if self.db.get("paused", False):
            return []
        found, s = [], self.settings.get()
        longest = max((e.timeout for e in s.endpoints), default=0)
        # One step may ask a model twice, each time after the other worker's request, and a source may take minutes.
        for name, began in list(self._began.items()):
            if self.clock() - began <= timedelta(hours=1, seconds=4 * longest):
                continue
            hours = int((self.clock() - began).total_seconds() // 3600)
            found.append(f"The agent has been on one step for {hours} {'hour' if hours == 1 else 'hours'}: "
                         f"{self._activities.get(name, self.activity)['text']}. Restart the app if this goes on.")
        if not self._stop.is_set() and any(not x.is_alive() for x in self._threads.values()):
            found.append("The research has stopped by itself. Restart the app to go on.")
        for key, since in self.db.get("held_up", {}).items():
            days = (waited := self.clock() - datetime.fromisoformat(since)).days
            length = f"{days} {'day' if days == 1 else 'days'}"
            if key.startswith("source "):
                source = self.registry.connectors.get(key.removeprefix("source "))
                if source and waited > SOURCE_DOWN and self.registry.enabled(source):
                    error = self.db.value("SELECT error FROM source_state WHERE source = ?", source.id)
                    found.append(f"{source.name} has not answered for {length}. {error} Turn it off in Sources if it "
                                 "no longer works.")
            elif waited > HELD_UP and key not in ("budget", "suggestions") and (why := self.blockers.get(key)):
                found.append(f"Work has been held up for {length}. {why}")
        if (count := self.health.stubborn()) >= MANY:
            found.append(f"{count} pieces of work keep failing and are left alone for now. The Action log shows why.")
        return found
