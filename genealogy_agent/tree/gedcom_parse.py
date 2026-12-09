"""In-house GEDCOM parser (GEN-021, Sprint 2).

Parser choice (decided here; the owner may correct it): **in-house,
no library**. Checked 2026-12-07:

- ``gedcom7`` 1.4.0 reads/writes GEDCOM 7, but it is strict by design
  ("does not attempt to parse files that are not standards compliant,
  and raises") — it cannot do the required 5.5.1 best-effort import
  of Ancestry exports, which carry custom ``_APID`` / ``_UID`` tags
  and other non-standard lines.
- ``python-gedcom`` 1.1.0 is GEDCOM 5.5.1 only and has no GEDCOM 7
  citation support.
- No single library covers both versions, and the mapping into the
  fact-centric store is project-specific anyway. The line grammar is
  trivial (``level [xref] TAG [value]`` plus ``CONT`` / ``CONC``
  continuations), so a focused parser with tests is the smaller,
  better-understood dependency: zero new packages, no network.

What it parses:

- GEDCOM 7.0 and 5.5.1 files (version read from ``HEAD / GEDC /
  VERS``; missing or unknown versions are treated as 5.5.1
  best-effort, with a warning).
- Records: ``INDI``, ``FAM``, ``SOUR``, ``NOTE`` (shared notes are
  resolved by the importer). ``HEAD`` (for the version and the
  Ancestry signal) and ``TRLR`` are handled; ``SUBM`` / ``SUBN`` are
  submitter metadata, counted and not imported; anything else at
  level 0 is dropped with an aggregated warning.
- ``CONT`` (newline + text) and ``CONC`` (text appended directly)
  continuations are folded into the parent line's value.
- Anything it does not map is collected in ``warnings`` — never
  silently dropped, but aggregated by tag/record type with counts
  and examples (Sprint 8: one warning per occurrence produced 547
  lines on a real 5.5.1 file). Metadata carrying no claim data
  (``CHAN``, ``RIN``, ``_TREE`` …) is accepted with a single counted
  summary; data-bearing tags we do not map (``OBJE`` media links,
  ``ASSO``, unknown custom tags …) warn as dropped, aggregated.
  Children of a dropped/metadata subtree are not warned separately.

The parser only builds a record tree; ``gedcom_import.py`` maps
that tree into the store.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "GedcomDocument",
    "GedcomLine",
    "GedcomNode",
    "GedcomParseError",
    "parse_gedcom",
]

_LINE_RE = re.compile(r"^(\d+) (?:(@[^@\s]+@) )?(\S+)(?: (.*))?$")

# Tags the importer maps. Anything else is reported, not silently lost.
_KNOWN_INDI_TAGS = {
    "NAME", "SEX", "BIRT", "DEAT", "BURI", "BAPM", "MARR", "DIV",
    "OCCU", "RESI", "IMMI", "FAMC", "FAMS", "NOTE", "SOUR", "REFN",
    "EVEN", "FACT", "_MILT", "ALIA", "NICK", "RESN",
    "_UID", "_APID", "_FSFTID",
}
_KNOWN_FAM_TAGS = {
    "HUSB", "WIFE", "CHIL", "MARR", "DIV", "NOTE", "SOUR", "REFN",
    "EVEN", "FACT",
}
_KNOWN_SOUR_TAGS = {"TITL", "AUTH", "PUBL", "REPO", "NOTE", "TEXT", "DATA"}
_KNOWN_EVENT_TAGS = {"DATE", "PLAC", "SOUR", "NOTE", "TYPE", "PAGE", "DATA", "TEXT"}
# Metadata with no claim data: accepted, counted once in a summary
# warning, subtree not descended into (Sprint 8). GIVN/SURN/SPFX are
# redundant with the NAME value; MAP is place coordinates (no
# structured place model yet); AGE is derived from dates.
_METADATA_TAGS = {
    "CHAN", "RIN", "_TREE", "_ENCR", "_COLOR", "AGE", "MAP",
    "GIVN", "SURN", "SPFX", "SUBM", "SUBN",
}
# Data-bearing tags the importer does not map: dropped, warned
# (aggregated). OBJE media links are not opened or stored (paths
# would leak local filesystem layout); ASSO associations and SSN
# (privacy-sensitive) are deliberately not imported in v1.
_DROPPED_TAGS = {"OBJE", "FILE", "ASSO", "SSN"}


class GedcomParseError(ValueError):
    """The file is not GEDCOM at all (bad line, no records)."""


@dataclass(frozen=True)
class GedcomLine:
    """One physical line: level, optional xref, tag, value."""

    level: int
    xref: str | None
    tag: str
    value: str


@dataclass
class GedcomNode:
    """One record or sub-record: a line plus its children."""

    line: GedcomLine
    children: list[GedcomNode] = field(default_factory=list)

    @property
    def tag(self) -> str:
        return self.line.tag

    @property
    def value(self) -> str:
        return self.line.value

    @property
    def xref(self) -> str | None:
        return self.line.xref

    def find(self, tag: str) -> GedcomNode | None:
        """First child with this tag, else None."""
        for child in self.children:
            if child.tag == tag:
                return child
        return None

    def find_all(self, tag: str) -> list[GedcomNode]:
        """All children with this tag."""
        return [c for c in self.children if c.tag == tag]

    def value_of(self, tag: str, default: str = "") -> str:
        """Value of the first child with this tag, else ``default``."""
        node = self.find(tag)
        return node.value if node is not None else default


@dataclass
class GedcomDocument:
    """A parsed file: records, detected version, warnings."""

    version: str
    records: list[GedcomNode]
    warnings: list[str]

    def records_of_type(self, tag: str) -> list[GedcomNode]:
        """Top-level records with this tag (``INDI`` / ``FAM`` / ``SOUR``)."""
        return [r for r in self.records if r.tag == tag]

    def is_ancestry(self) -> bool:
        """True when the file looks like an Ancestry.com export.

        Ancestry writes ``1 SOUR Ancestry.com`` (with
        ``2 NAME Ancestry.com Family Trees``) in the header, and its
        records carry ``_APID`` tags. Either signal is enough.
        """
        for record in self.records:
            if record.tag == "HEAD":
                if "ancestry" in record.value_of("SOUR").lower():
                    return True
                for child in record.children:
                    if "ancestry" in child.value.lower():
                        return True
            for node in _walk(record):
                if node.tag == "_APID":
                    return True
        return False


def _walk(node: GedcomNode) -> list[GedcomNode]:
    out = [node]
    for child in node.children:
        out.extend(_walk(child))
    return out


def _parse_lines(text: str) -> list[GedcomLine]:
    """Split into lines, folding CONT/CONC into the previous line."""
    lines: list[GedcomLine] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        match = _LINE_RE.match(raw.strip())
        if match is None:
            raise GedcomParseError(f"not a GEDCOM line: {raw!r}")
        level_s, xref, tag, value = match.groups()
        level = int(level_s)
        value = value or ""
        if tag == "CONT" and lines:
            prev = lines[-1]
            lines[-1] = GedcomLine(
                prev.level, prev.xref, prev.tag, prev.value + "\n" + value
            )
            continue
        if tag == "CONC" and lines:
            prev = lines[-1]
            lines[-1] = GedcomLine(
                prev.level, prev.xref, prev.tag, prev.value + value
            )
            continue
        lines.append(GedcomLine(level, xref, tag, value))
    return lines


def parse_gedcom(text: str) -> GedcomDocument:
    """Parse GEDCOM text (7.0 or 5.5.1) into a record tree.

    Raises :class:`GedcomParseError` when the text has no usable
    records at all. Everything else is best-effort with warnings.
    """
    # Windows tools often save GEDCOM with a UTF-8 BOM; strip it
    # so the first line is '0 HEAD', not '\ufeff0 HEAD'.
    text = text.lstrip("\ufeff")
    lines = _parse_lines(text)
    if not lines:
        raise GedcomParseError("empty GEDCOM file")
    if lines[0].tag != "HEAD" or lines[0].level != 0:
        raise GedcomParseError("GEDCOM file must start with '0 HEAD'")

    warnings: list[str] = []
    version = "5.5.1"  # default: treat an unversioned file as 5.5.1.
    records: list[GedcomNode] = []
    stack: list[GedcomNode] = []
    for line in lines:
        node = GedcomNode(line)
        while stack and stack[-1].line.level >= line.level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            records.append(node)
        stack.append(node)

    head = next((r for r in records if r.tag == "HEAD"), None)
    if head is not None:
        gedc = head.find("GEDC")
        if gedc is not None:
            raw_version = gedc.value_of("VERS").strip()
            if raw_version:
                version = raw_version
    if version.startswith("7"):
        version = "7.0"
    elif version.startswith("5.5"):
        version = "5.5.1"
        warnings.append(
            "GEDCOM 5.5.1 file: importing best-effort; fields with no "
            "GEDCOM 7 equivalent may lose detail (see warnings below)"
        )
    else:
        warnings.append(
            f"unknown GEDCOM version {version!r}: treating as 5.5.1 "
            "best-effort; fields may lose detail"
        )
        version = "5.5.1"

    known_by_record = {
        "INDI": _KNOWN_INDI_TAGS,
        "FAM": _KNOWN_FAM_TAGS,
        "SOUR": _KNOWN_SOUR_TAGS,
    }
    # Aggregated warning buckets: (kind, tag, record type) ->
    # [count, example xrefs]. One line per bucket, not per node.
    buckets: dict[tuple[str, str, str], list[Any]] = {}
    metadata_counts: dict[str, int] = {}

    def bucket(kind: str, tag: str, record: GedcomNode) -> None:
        entry = buckets.setdefault((kind, tag, record.tag), [0, []])
        entry[0] += 1
        if record.xref and len(entry[1]) < 3 and record.xref not in entry[1]:
            entry[1].append(record.xref)

    def walk(node: GedcomNode, record: GedcomNode, known: set[str]) -> None:
        for child in node.children:
            if child.tag in _METADATA_TAGS:
                metadata_counts[child.tag] = metadata_counts.get(child.tag, 0) + 1
                continue  # subtree counted once, not descended into
            if child.tag in _DROPPED_TAGS:
                bucket("dropped", child.tag, record)
                continue
            if child.tag not in known and child.tag not in _KNOWN_EVENT_TAGS:
                bucket("unmapped", child.tag, record)
                continue  # no cascade warnings for its children
            walk(child, record, known)

    for record in records:
        if record.tag in ("HEAD", "TRLR", "NOTE"):
            continue  # NOTE = shared note, resolved by the importer
        if record.tag in ("SUBM", "SUBN"):
            metadata_counts[record.tag] = metadata_counts.get(record.tag, 0) + 1
            continue
        known = known_by_record.get(record.tag)
        if known is None:
            bucket("record", record.tag, record)
            continue
        walk(record, record, known)

    if metadata_counts:
        detail = ", ".join(
            f"{tag} x{count}" for tag, count in sorted(metadata_counts.items())
        )
        warnings.append(
            f"ignored metadata (no claim data, counted not imported): {detail}"
        )
    for (kind, tag, record_tag), (count, examples) in sorted(buckets.items()):
        where = f" (e.g. {', '.join(examples)})" if examples else ""
        if kind == "record":
            warnings.append(
                f"unmapped top-level record {tag} x{count} dropped{where}"
            )
        elif kind == "dropped":
            warnings.append(
                f"dropped field {tag} x{count} in {record_tag} records: "
                f"not imported in v1{where}"
            )
        else:
            warnings.append(
                f"unmapped tag {tag} x{count} in {record_tag} records "
                f"dropped{where}"
            )
    return GedcomDocument(version=version, records=records, warnings=warnings)
