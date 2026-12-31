"""Keeping new searches in step with reading, so that a slow model is never buried under what a fast search finds."""

from __future__ import annotations

from enum import Enum


class Hold(Enum):
    NONE = ""
    SEARCHES = "searches"  # what earlier searches found may still be opened
    ALL = "all"


class Balance:
    """While records wait, some are read for every new search. Too large a pile stops searches and downloads alike."""

    def __init__(self) -> None:
        self._read = 0  # since the last search
        self._full_at = 0  # the limit that was reached, until half of the pile is gone

    def read(self) -> None:
        self._read += 1

    def searched(self) -> None:
        self._read = 0

    def hold(self, unread: int, reading: bool, per_search: int, limit: int) -> Hold:
        """What must wait. ``reading`` is whether anything can be read now: if not, only the limit counts."""
        full = bool(limit) and (unread >= limit or (self._full_at == limit and unread > resume_at(limit)))
        self._full_at = limit if full else 0
        if full:
            return Hold.ALL
        return Hold.SEARCHES if unread and reading and self._read < per_search else Hold.NONE


def resume_at(limit: int) -> int:
    """How small the pile must be to go on. Well below the limit, or it would stop and start with every record."""
    return limit // 2
