"""Uncertain-date parsing.

The text a source used is always kept. ``parse_date`` adds a normalised form and
the earliest and latest possible years, so uncertain dates can be compared
without pretending they are exact. Text it cannot read raises
:class:`DateParseError`; it never guesses.

Understood: ``1842``, ``1842-03``, ``1842-03-12``, ``12 Mar 1842``,
``March 12, 1842``, ``Mar 1842``, ``abt/about/c./circa/est/cal 1842`` (two years
either side), ``bef/before 1900``, ``aft/after 1850``, ``1840-1850``,
``bet 1840 and 1850``, and ``Q1 1871``. The words before a year may also stand
before a month or a day, as in ``bef 12 Mar 1900``.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import MAXYEAR, MINYEAR, date, timedelta
from typing import Literal

__all__ = ["DateParseError", "ParsedDate", "parse_date", "years"]

DateQualifier = Literal["exact", "abt", "bef", "aft", "range"]

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# ``abt`` spans this many years either side.
_ABT_SPAN_YEARS = 2

_QUALIFIED = re.compile(
    r"(?:(?P<abt>abt|about|circa|ca|c|est|cal)|(?P<bef>bef|before)|(?P<aft>aft|after))(?:\.\s*|\s+)(?P<rest>.+)"
)


class DateParseError(ValueError):
    """Raised when a date string cannot be parsed (never guessed)."""


@dataclass(frozen=True)
class ParsedDate:
    """A parsed date: raw text kept, normalised form, possible bounds."""

    raw: str
    qualifier: DateQualifier
    norm: str
    start_year: int | None = None
    end_year: int | None = None
    start: date | None = None
    end: date | None = None

    @property
    def year(self) -> int | None:
        """The single year, when the date pins down exactly one year."""
        if self.start_year is not None and self.start_year == self.end_year:
            return self.start_year
        return None


def _clean(text: str) -> str:
    cleaned = text.strip()
    for dash in ("–", "—", "−"):
        cleaned = cleaned.replace(dash, "-")
    return re.sub(r"\s+", " ", cleaned)


def _quarter_date(raw: str, year: int, quarter: int) -> ParsedDate:
    """A calendar quarter (Q1 = Jan–Mar, etc.) as a range."""
    first_month = 3 * (quarter - 1) + 1
    last_month = first_month + 2
    last_day = calendar.monthrange(year, last_month)[1]
    return ParsedDate(
        raw=raw, qualifier="range", norm=f"{year:04d}-Q{quarter}",
        start_year=year, end_year=year,
        start=date(year, first_month, 1),
        end=date(year, last_month, last_day),
    )


def _qualified(raw: str, lowered: str) -> ParsedDate | None:
    """``bef``, ``aft`` or ``abt`` before a date with a month or a day."""
    match = _QUALIFIED.fullmatch(lowered)
    if match is None:
        return None
    try:
        given = _parse(match["rest"])
    except DateParseError:
        return None
    if given.qualifier != "exact" or given.start is None or given.end is None:
        return None
    if match["bef"]:
        last = given.start - timedelta(days=1)
        return ParsedDate(raw=raw, qualifier="bef", norm=f"BEF {given.norm}", end_year=last.year, end=last)
    if match["aft"]:
        first = given.end + timedelta(days=1)
        return ParsedDate(raw=raw, qualifier="aft", norm=f"AFT {given.norm}", start_year=first.year, start=first)
    return ParsedDate(
        raw=raw, qualifier="abt", norm=f"ABT {given.norm}",
        start_year=given.start.year - _ABT_SPAN_YEARS,
        end_year=given.end.year + _ABT_SPAN_YEARS,
    )


def parse_date(raw: str) -> ParsedDate:
    """Parse an uncertain date string; raises DateParseError if unknown.

    A year no calendar has, such as the ``0000`` some programs write for an
    unknown date, is unknown here too.
    """
    try:
        parsed = _parse(raw)
    except DateParseError:
        raise
    except (ValueError, OverflowError) as exc:
        raise DateParseError(f"not a real calendar date: {raw!r}") from exc
    if any(y is not None and not MINYEAR <= y <= MAXYEAR for y in (parsed.start_year, parsed.end_year)):
        raise DateParseError(f"not a real year: {raw!r}")
    return parsed


def _parse(raw: str) -> ParsedDate:
    if not isinstance(raw, str) or not raw.strip():
        raise DateParseError("date must be a non-empty string")
    text = _clean(raw)
    lowered = text.lower()

    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if match:
        year, month, day = (int(g) for g in match.groups())
        try:
            parsed = date(year, month, day)
        except ValueError as exc:
            raise DateParseError(f"not a real calendar date: {raw!r}") from exc
        return ParsedDate(
            raw=raw, qualifier="exact", norm=text,
            start_year=year, end_year=year, start=parsed, end=parsed,
        )

    match = re.fullmatch(r"(\d{4})-(\d{2})", text)
    if match:
        ym_year, ym_month = (int(g) for g in match.groups())
        if not 1 <= ym_month <= 12:
            raise DateParseError(f"not a real calendar month: {raw!r}")
        last_day = calendar.monthrange(ym_year, ym_month)[1]
        return ParsedDate(
            raw=raw, qualifier="exact", norm=text,
            start_year=ym_year, end_year=ym_year,
            start=date(ym_year, ym_month, 1),
            end=date(ym_year, ym_month, last_day),
        )

    match = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
    if match:
        day_s, month_s, year_s = match.groups()
        month_num = _MONTHS.get(month_s.lower())
        if month_num is not None:
            try:
                parsed = date(int(year_s), month_num, int(day_s))
            except ValueError as exc:
                raise DateParseError(f"not a real calendar date: {raw!r}") from exc
            return ParsedDate(
                raw=raw, qualifier="exact", norm=parsed.isoformat(),
                start_year=int(year_s), end_year=int(year_s),
                start=parsed, end=parsed,
            )
        # Unknown month word — fall through; a later branch (or the
        # final error) decides. "12 Smarch 1842" still fails overall.

    match = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", text)
    if match and match.group(1).lower() in _MONTHS:
        return parse_date(f"{match.group(2)} {match.group(1)} {match.group(3)}")

    match = re.fullmatch(r"([A-Za-z]+)\s+(\d{4})", text)
    if match:
        month_s, year_s = match.groups()
        month_num = _MONTHS.get(month_s.lower())
        if month_num is not None:
            year = int(year_s)
            last_day = calendar.monthrange(year, month_num)[1]
            return ParsedDate(
                raw=raw, qualifier="exact", norm=f"{year:04d}-{month_num:02d}",
                start_year=year, end_year=year,
                start=date(year, month_num, 1), end=date(year, month_num, last_day),
            )
        # Not a month word — e.g. "abt 1842" belongs to a later branch.

    quarter_match = re.fullmatch(r"q([1-4])\s+(\d{4})", lowered)
    if quarter_match is not None:
        quarter, year = (int(g) for g in quarter_match.groups())
        return _quarter_date(raw, year, quarter)
    norm_match = re.fullmatch(r"(\d{4})-q([1-4])", lowered)
    if norm_match is not None:
        # The normalised form itself ("1871-Q1") must re-parse, so the
        # GEDCOM writer and privacy checks can parse stored norms.
        year, quarter = (int(g) for g in norm_match.groups())
        return _quarter_date(raw, year, quarter)

    match = re.fullmatch(r"(?:abt\.?|about|c\.?|ca\.?|circa|est\.?|cal\.?)\s*(\d{4})", lowered)
    if match:
        year = int(match.group(1))
        return ParsedDate(
            raw=raw, qualifier="abt", norm=f"ABT {year:04d}",
            start_year=year - _ABT_SPAN_YEARS,
            end_year=year + _ABT_SPAN_YEARS,
        )

    match = re.fullmatch(r"(?:bef\.?|before)\s+(\d{4})", lowered)
    if match:
        year = int(match.group(1))
        return ParsedDate(
            raw=raw, qualifier="bef", norm=f"BEF {year:04d}",
            start_year=None, end_year=year - 1,
        )

    match = re.fullmatch(r"(?:aft\.?|after)\s+(\d{4})", lowered)
    if match:
        year = int(match.group(1))
        return ParsedDate(
            raw=raw, qualifier="aft", norm=f"AFT {year:04d}",
            start_year=year + 1, end_year=None,
        )

    if (qualified := _qualified(raw, lowered)) is not None:
        return qualified

    match = re.fullmatch(
        r"(?:bet|between)\s+(\d{4})\s+and\s+(\d{4})", lowered
    ) or re.fullmatch(r"(\d{4})\s*-\s*(\d{4})", text)
    if match:
        start_year, end_year = (int(g) for g in match.groups())
        if start_year > end_year:
            raise DateParseError(f"range starts after it ends: {raw!r}")
        return ParsedDate(
            raw=raw, qualifier="range",
            norm=f"BET {start_year:04d} AND {end_year:04d}",
            start_year=start_year, end_year=end_year,
        )

    # GEDCOM range with month/day forms: "BET JAN 1871 AND MAR 1871"
    # or "BET 12 MAR 1842 AND 3 JUN 1850". Each side must parse as a
    # plain date on its own; the norm keeps the parsed side norms so
    # the result re-parses (the GEDCOM writer's quarter form lands
    # here on re-import).
    bet_match = re.fullmatch(r"(?:bet|between)\s+(.+?)\s+and\s+(.+)", lowered)
    if bet_match is not None:
        start_parsed: ParsedDate | None = None
        end_parsed: ParsedDate | None = None
        try:
            start_parsed = parse_date(bet_match.group(1))
            end_parsed = parse_date(bet_match.group(2))
        except DateParseError:
            start_parsed = end_parsed = None
        if (
            start_parsed is not None
            and end_parsed is not None
            and start_parsed.start_year is not None
            and end_parsed.end_year is not None
            and start_parsed.start_year <= end_parsed.end_year
        ):
            return ParsedDate(
                raw=raw, qualifier="range",
                norm=f"BET {start_parsed.norm} AND {end_parsed.norm}",
                start_year=start_parsed.start_year,
                end_year=end_parsed.end_year,
                start=start_parsed.start,
                end=end_parsed.end,
            )

    match = re.fullmatch(r"(\d{4})", text)
    if match:
        year = int(match.group(1))
        return ParsedDate(
            raw=raw, qualifier="exact", norm=f"{year:04d}",
            start_year=year, end_year=year,
            start=date(year, 1, 1), end=date(year, 12, 31),
        )

    raise DateParseError(f"cannot parse date: {raw!r}")


def day(raw: str | None) -> date | None:
    """The day a date gives, or None when it is any less exact."""
    try:
        parsed = parse_date(raw or "")
    except DateParseError:
        return None
    return parsed.start if parsed.start and parsed.start == parsed.end else None


def years(raw: str | None) -> tuple[int | None, int | None]:
    """Earliest and latest year for a date, or ``(None, None)`` if unreadable."""
    try:
        parsed = parse_date(raw or "")
    except DateParseError:
        found = re.findall(r"\b(1[5-9]\d{2}|20\d{2})\b", raw or "")
        if len(found) != 1:
            return None, None
        year = int(found[0])
        # A word that loosens the date still does so when the rest of it cannot be read.
        word = _QUALIFIED.fullmatch(_clean(raw or "").lower())
        if word and word["bef"]:
            return None, year
        if word and word["aft"]:
            return year, None
        if word:
            return year - _ABT_SPAN_YEARS, year + _ABT_SPAN_YEARS
        return year, year
    return parsed.start_year, parsed.end_year
