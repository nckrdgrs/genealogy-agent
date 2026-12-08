"""Date parser tests (GEN-012): uncertain dates, edge cases."""

from __future__ import annotations

import pytest

from genealogy_agent.tree.dates import DateParseError, parse_date


def test_exact_year() -> None:
    parsed = parse_date("1842")
    assert parsed.qualifier == "exact"
    assert parsed.norm == "1842"
    assert parsed.year == 1842
    assert parsed.start_year == 1842 and parsed.end_year == 1842


def test_exact_iso_date() -> None:
    parsed = parse_date("1842-03-12")
    assert parsed.qualifier == "exact"
    assert parsed.norm == "1842-03-12"
    assert parsed.start is not None and parsed.start.isoformat() == "1842-03-12"


def test_exact_day_month_year() -> None:
    parsed = parse_date("12 Mar 1842")
    assert parsed.norm == "1842-03-12"
    assert parsed.year == 1842
    assert parse_date("12 March 1842").norm == "1842-03-12"


def test_exact_month_year() -> None:
    parsed = parse_date("Mar 1842")
    assert parsed.norm == "1842-03"
    assert parsed.start is not None and parsed.start.day == 1
    assert parsed.end is not None and parsed.end.day == 31


@pytest.mark.parametrize("text", ["abt 1842", "ABT 1842", "about 1842", "c. 1842", "circa 1842"])
def test_abt_variants(text: str) -> None:
    parsed = parse_date(text)
    assert parsed.qualifier == "abt"
    assert parsed.norm == "ABT 1842"
    # Documented v1 convention: abt spans ±2 years.
    assert parsed.start_year == 1840 and parsed.end_year == 1844
    assert parsed.year is None


@pytest.mark.parametrize("text", ["bef 1900", "before 1900", "BEF 1900"])
def test_bef(text: str) -> None:
    parsed = parse_date(text)
    assert parsed.qualifier == "bef"
    assert parsed.norm == "BEF 1900"
    assert parsed.start_year is None
    assert parsed.end_year == 1899


@pytest.mark.parametrize("text", ["aft 1850", "after 1850", "AFT 1850"])
def test_aft(text: str) -> None:
    parsed = parse_date(text)
    assert parsed.qualifier == "aft"
    assert parsed.norm == "AFT 1850"
    assert parsed.start_year == 1851
    assert parsed.end_year is None


@pytest.mark.parametrize(
    "text", ["1840-1850", "1840–1850", "1840—1850", "bet 1840 and 1850", "between 1840 and 1850"]
)
def test_range(text: str) -> None:
    parsed = parse_date(text)
    assert parsed.qualifier == "range"
    assert parsed.norm == "BET 1840 AND 1850"
    assert parsed.start_year == 1840 and parsed.end_year == 1850


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("Q1 1871", "1871-01-01", "1871-03-31"),
        ("Q2 1871", "1871-04-01", "1871-06-30"),
        ("Q3 1871", "1871-07-01", "1871-09-30"),
        ("Q4 1871", "1871-10-01", "1871-12-31"),
    ],
)
def test_quarters(text: str, start: str, end: str) -> None:
    parsed = parse_date(text)
    assert parsed.qualifier == "range"
    assert parsed.norm == "1871-Q" + text[1]
    assert parsed.start is not None and parsed.start.isoformat() == start
    assert parsed.end is not None and parsed.end.isoformat() == end


def test_round_trip_preserves_raw() -> None:
    parsed = parse_date("  abt   1842 ")
    assert parsed.raw == "  abt   1842 "
    assert parsed.norm == "ABT 1842"


@pytest.mark.parametrize(
    "text",
    ["", "   ", "yesterday", "1842-13-01", "31 Feb 1842", "1850-1840",
     "Q5 1871", "abt", "Smarch 1842", "1842/03/12", "12 Smarch 1842"],
)
def test_unparseable_raises(text: str) -> None:
    with pytest.raises(DateParseError):
        parse_date(text)


def test_gedcom_bet_month_forms() -> None:
    """BET with month/day forms (what the GEDCOM writer emits)."""
    parsed = parse_date("BET JAN 1871 AND MAR 1871")
    assert parsed.qualifier == "range"
    assert parsed.start_year == 1871 and parsed.end_year == 1871
    assert parsed.start is not None and parsed.start.month == 1
    assert parsed.end is not None and parsed.end.month == 3
    # The norm re-parses (round-trip through GEDCOM).
    assert parse_date(parsed.norm).qualifier == "range"
    parsed = parse_date("BET 12 MAR 1842 AND 3 JUN 1850")
    assert parsed.qualifier == "range"
    assert parsed.start_year == 1842 and parsed.end_year == 1850


def test_year_month_iso() -> None:
    parsed = parse_date("1842-03")
    assert parsed.qualifier == "exact"
    assert parsed.norm == "1842-03"
    assert parsed.start_year == 1842 and parsed.end_year == 1842
