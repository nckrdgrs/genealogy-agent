"""What every part of the agent shares: its state, and saying what it is doing."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Callable, Hashable
from datetime import datetime
from typing import Any

from .. import extraction
from ..actions import ActionLog
from ..artifacts import Library
from ..backup import Backups
from ..balance import Balance
from ..connectors import Registry
from ..connectors.base import Connector
from ..db import Database, now
from ..health import Health
from ..judgetest import JudgeTest
from ..llm import Model
from ..payoff import Payoff
from ..review import Review
from ..settings import SettingsFile

log = logging.getLogger(__name__)


class Later(Exception):
    """A model could not do some work now. Nothing is lost, and it is tried again."""


class _Here(threading.local):
    """What the worker in this thread is on."""

    name = ""
    item: Hashable = None  # the work under way, to set aside if it fails
    fell_back = False  # whether the model asked was down and another can take over


class AgentBase:
    """The attributes that every part uses. ``Agent.__init__`` gives each of them its value."""

    db: Database
    settings: SettingsFile
    library: Library
    registry: Registry
    model: Model
    judges: JudgeTest | None  # without it, as in the benchmark, any model may decide
    clock: Callable[[], datetime]
    actions: ActionLog
    backups: Backups
    review: Review
    payoff: Payoff
    health: Health
    balance: Balance  # between reading and new searches
    blockers: dict[str, str]
    unadvised: dict[str, str]  # conflicts no judge may weigh now, and why
    unheard: dict[tuple[int, str], str]  # questions no judge may rule on now, and why
    _activities: dict[str, dict[str, Any]]  # what each worker is doing
    _stay: str  # why the search for one person is not over although nothing can be searched now, in words
    _stuck: datetime | None  # since when nothing got done because of that
    _heard: list[str]  # the conflicts that were open at the last look
    _here: _Here
    _turns: defaultdict[str, threading.RLock]  # one request at a time per model
    _doubted: int | None  # the last change looked at for doubts about what the user approved
    _reads: int  # depositions since other work had a turn
    _waits: bool  # whether the last look for a search found one that must wait for reading
    _begun: dict[tuple[str, int, int], extraction.Work]  # readings that a model left half done
    _chosen: dict[int, tuple[str, list[tuple[str, str, str]]]]  # by person: what was known, and the steps chosen
    _working: tuple[int, tuple[str, str, str]] | None  # the person and job under way

    def _doing(self, text: str, person_id: int | None = None, *, idle: bool = False) -> None:
        name = self._here.name
        if self._activities.get(name, {}).get("text") != text:
            self._activities[name] = {"text": text, "person_id": person_id, "since": now(), "idle": idle}
            log.info("Now: %s", text)

    def _safely[**P, T](self, connector: Connector, otherwise: T, work: Callable[P, T], *args: P.args,
                        **kwargs: P.kwargs) -> T:
        """Ask a source's own code something. An add-on may fail in any way, which must not hold up the others."""
        try:
            return work(*args, **kwargs)
        except Exception as exc:
            if not connector.fault:  # said once, and again after a restart
                log.exception("Source %s failed while its searches were planned", connector.id)
                connector.fault = f"The connector failed ({type(exc).__name__}) while its searches were planned."
                self.db.log("agent", "source", f"{connector.name} is left out where its code fails: {connector.fault} "
                                               "Details are on the Logs page.", source=connector.name)
            return otherwise
