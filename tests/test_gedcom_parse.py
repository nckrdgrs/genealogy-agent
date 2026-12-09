"""GEDCOM parser tests (GEN-021): GEDCOM 7 + 5.5.1, CONT/CONC, warnings."""

from __future__ import annotations

import pytest

from genealogy_agent.tree.gedcom_parse import GedcomParseError, parse_gedcom

GEDCOM_7 = """\
0 HEAD
1 SOUR genealogy-agent
2 VERS 0.1.0
1 GEDC
2 VERS 7.0
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 SEX M
1 BIRT
2 DATE 12 MAR 1842
2 PLAC Millbrook, Alder County
2 SOUR @S1@
3 PAGE p. 3
3 DATA
4 TEXT John Smith, born 12 March 1842
1 NOTE First line
2 CONT second line
2 CONC +tail
1 FAMS @F1@
0 @S1@ SOUR
1 TITL Millbrook parish register (births)
1 TYPE register
0 TRLR
"""

ANCESTRY_551 = """\
0 HEAD
1 SOUR Ancestry.com
2 NAME Ancestry.com Family Trees
2 VERS 2024.1
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 _UID ABC123
1 _APID 1,12345::67890
1 SEX M
1 BIRT
2 DATE ABT 1842
2 PLAC Ohio, USA
1 OBJE
2 FILE photo.jpg
1 CHAN
2 DATE 1 JAN 2020
0 TRLR
"""


def test_parse_gedcom7_version_and_records() -> None:
    doc = parse_gedcom(GEDCOM_7)
    assert doc.version == "7.0"
    indis = doc.records_of_type("INDI")
    assert len(indis) == 1
    assert indis[0].xref == "@I1@"
    assert indis[0].value_of("SEX") == "M"
    birth = indis[0].find("BIRT")
    assert birth is not None
    assert birth.value_of("DATE") == "12 MAR 1842"
    assert birth.value_of("PLAC") == "Millbrook, Alder County"
    sour = birth.find("SOUR")
    assert sour is not None and sour.value == "@S1@"
    assert sour.value_of("PAGE") == "p. 3"
    assert sour.find("DATA").value_of("TEXT") == "John Smith, born 12 March 1842"


def test_parse_cont_conc_folding() -> None:
    doc = parse_gedcom(GEDCOM_7)
    indi = doc.records_of_type("INDI")[0]
    assert indi.value_of("NOTE") == "First line\nsecond line+tail"


def test_parse_551_detects_version_and_warns() -> None:
    doc = parse_gedcom(ANCESTRY_551)
    assert doc.version == "5.5.1"
    assert any("5.5.1" in w for w in doc.warnings)
    # Lossy 5.5.1 fields are warned about, not silently dropped.
    assert any("OBJE" in w for w in doc.warnings)
    assert any("CHAN" in w for w in doc.warnings)


def test_parse_ancestry_detection() -> None:
    assert parse_gedcom(ANCESTRY_551).is_ancestry()
    assert not parse_gedcom(GEDCOM_7).is_ancestry()
    # _APID alone is an Ancestry signal too.
    assert parse_gedcom(
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @I1@ INDI\n1 _APID 1,1::1\n0 TRLR\n"
    ).is_ancestry()


def test_parse_unknown_version_treated_as_551() -> None:
    doc = parse_gedcom("0 HEAD\n1 GEDC\n2 VERS 9.9\n0 TRLR\n")
    assert doc.version == "5.5.1"
    assert any("unknown GEDCOM version" in w for w in doc.warnings)


def test_parse_unmapped_tag_warned() -> None:
    doc = parse_gedcom(
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
        "0 @I1@ INDI\n1 NAME John /Smith/\n1 FOO bar\n0 TRLR\n"
    )
    assert any("FOO" in w for w in doc.warnings)


def test_parse_empty_and_headless_raise() -> None:
    with pytest.raises(GedcomParseError):
        parse_gedcom("")
    with pytest.raises(GedcomParseError):
        parse_gedcom("0 @I1@ INDI\n1 NAME John /Smith/\n")
    with pytest.raises(GedcomParseError):
        parse_gedcom("this is not gedcom\n")


def test_parse_tolerates_utf8_bom() -> None:
    """Regression: Windows-saved GEDCOM starts with a BOM."""
    doc = parse_gedcom("\ufeff" + GEDCOM_7)
    assert doc.version == "7.0"
    assert any(r.tag == "INDI" for r in doc.records)


def test_parse_warnings_aggregated_no_cascade() -> None:
    """Sprint 8: 547-warning fix — aggregate, count metadata, no cascade."""
    persons = "".join(
        f"0 @I{i}@ INDI\n1 NAME Person{i} /Smith/\n"
        "1 CHAN\n2 DATE 1 JAN 2020\n3 TIME 10:00\n"
        "1 OBJE\n2 FILE photo.jpg\n2 FORM jpg\n2 TITL Portrait\n"
        "1 _CUSTOM xyz\n2 _SUB abc\n"
        for i in range(5)
    )
    doc = parse_gedcom(
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n" + persons
        + "0 @N1@ NOTE shared note text\n0 @S1@ SUBM\n1 NAME Submitter\n0 TRLR\n"
    )
    # 5 persons x (CHAN+OBJE+custom) would be 15+ lines unaggregated.
    assert len(doc.warnings) <= 5
    joined = "\n".join(doc.warnings)
    assert "CHAN x5" in joined and "SUBM x1" in joined
    assert "OBJE x5" in joined
    assert "_CUSTOM x5" in joined
    # No cascade: children of dropped/metadata subtrees don't warn.
    assert "FILE" not in joined and "FORM" not in joined
    assert "_SUB" not in joined and "TIME" not in joined
    # Shared NOTE record is used, not warned as ignored.
    assert "NOTE" not in joined
