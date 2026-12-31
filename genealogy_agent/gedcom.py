"""Family file (GEDCOM) import and export. Everything imported starts out unproven."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from . import __version__, stated
from .dates import DateParseError, parse_date
from .db import Change, Database
from .names import fold, split_full
from .tree import is_ancestor, maybe_living

EVENTS = {"BIRT": "birth", "BAPM": "baptism", "CHR": "baptism", "DEAT": "death", "BURI": "burial",
          "RESI": "residence", "CENS": "residence", "OCCU": "occupation", "IMMI": "immigration",
          "NATU": "naturalization", "PROB": "probate", "EDUC": "education", "RELI": "religion"}
TAGS = {"birth": "BIRT", "baptism": "BAPM", "death": "DEAT", "burial": "BURI", "residence": "RESI",
        "occupation": "OCCU", "immigration": "IMMI", "naturalization": "NATU", "probate": "PROB",
        "education": "EDUC", "religion": "RELI"}
UNTAGGED = {"divorce", "military", "other", *stated.KINDS}  # the app's types that GEDCOM has no tag for
_LINE = re.compile(r"^\s*(\d+) +(?:(@[^@]+@) +)?([A-Za-z0-9_]+)(?: (.*))?$")
_QUIET = {"CHAN", "RIN", "_UID", "UID", "OBJE", "_APID", "GIVN", "SURN", "REFN", "_TREE", "EXID", "FAMC", "FAMS"}


class GedcomError(ValueError):
    pass


@dataclass
class Node:
    level: int
    xref: str
    tag: str
    value: str
    children: list[Node] = field(default_factory=list)

    def get(self, tag: str) -> str:
        return next((c.value for c in self.children if c.tag == tag), "")

    def every(self, *tags: str) -> list[Node]:
        return [c for c in self.children if c.tag in tags]


def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def parse(text: str) -> list[Node]:
    records: list[Node] = []
    nodes: list[Node] = []
    stack: list[Node] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = _LINE.match(line)
        if not match:
            if not stack:
                raise GedcomError("This is not a GEDCOM family file.")
            stack[-1].value += "\n" + line  # some programs wrap notes without a tag
            continue
        level, xref, tag, value = int(match[1]), match[2] or "", match[3].upper(), match[4] or ""
        while stack and stack[-1].level >= level:
            stack.pop()
        if tag in ("CONT", "CONC") and stack:
            stack[-1].value += ("\n" if tag == "CONT" else "") + value
            continue
        if level > 0 and not stack:
            raise GedcomError(f"Line {number} is out of place, so the file may be damaged.")
        node = Node(level, xref, tag, value)
        (stack[-1].children if stack else records).append(node)
        stack.append(node)
        nodes.append(node)
    if not records or records[0].tag != "HEAD":
        raise GedcomError("This is not a GEDCOM family file: it does not begin with a header.")
    for node in nodes:  # only now, because a long value may be cut between the two signs
        node.value = node.value.replace("@@", "@")
    return records


def _name(value: str) -> tuple[str, str]:
    match = re.match(r"^(.*?)/(.*?)/(.*)$", value)
    if match:
        return " ".join(match[1].split()), " ".join(match[2].split())
    return split_full(value)


def import_file(db: Database, c: Change, data: bytes) -> dict[str, Any]:
    """Add every person in a family file to the registry.

    Someone already here under the same full name and the same exact day of birth is reused, not added twice.
    """
    records = parse(decode(data))
    titles = {r.xref: r.get("TITL") or r.get("ABBR") for r in records if r.tag == "SOUR"}
    notes = {r.xref: r.value for r in records if r.tag in ("NOTE", "SNOTE")}
    skipped: Counter[str] = Counter()
    ids: dict[str, int] = {}
    here = {}
    for f in db.all("SELECT p.id, p.given, p.surname, f.date FROM fact f JOIN person p ON p.id = f.person_id "
                    "WHERE f.type = 'birth' AND f.set_aside = 0"):
        if key := _identity(f["given"], f["surname"], f["date"]):
            here[key] = f["id"]
    reused = 0

    def source(node: Node) -> str:
        cited = []
        for s in node.every("SOUR"):
            title = titles.get(s.value, "" if s.value.startswith("@") else s.value)
            cited.append(", ".join(x for x in (title, s.get("PAGE")) if x))
        return "; ".join(x for x in cited if x)

    for r in (r for r in records if r.tag == "INDI"):
        name_nodes = r.every("NAME")
        given, surname = _name(name_nodes[0].value) if name_nodes else ("", "")
        born = next((n.get("DATE") for n in r.every("BIRT")), "")
        key = _identity(given, surname, born)
        match = here.get(key) if key else None
        if match and match not in ids.values():
            ids[r.xref] = match
            reused += 1
            continue
        sex = r.get("SEX").strip().upper()[:1]
        living = "no" if r.every("DEAT", "BURI", "PROB") else "unknown"
        text = "\n".join(notes.get(n.value, n.value) for n in r.every("NOTE", "SNOTE"))
        pid = ids[r.xref] = c.insert(
            "person", given=given, surname=surname, sex=sex if sex in ("M", "F") else "", living=living,
            status="confirmed", origin="import", notes=text, xref=r.xref, created_at=_now())
        for n in name_nodes[1:]:
            g, s = _name(n.value)
            c.insert("person_name", person_id=pid, given=g, surname=s, kind=(n.get("TYPE") or "other").lower())
        for node in r.children:
            if node.tag in EVENTS:
                value = node.value if node.tag in ("OCCU", "EDUC", "RELI") else ""
                date, place = node.get("DATE").strip(), node.get("PLAC").strip()
                if date or place or value:
                    c.insert("fact", person_id=pid, type=EVENTS[node.tag], date=date, place=place, value=value,
                             source=source(node), status="imported")
            elif node.tag == "EVEN" and (kind := node.get("TYPE").strip().lower()) in UNTAGGED:
                c.insert("fact", person_id=pid, type=kind, date=node.get("DATE").strip(),
                         place=node.get("PLAC").strip(), value=node.value, source=source(node), status="imported")
            elif node.tag not in {"NAME", "SEX", "NOTE", "SNOTE", "SOUR"} | _QUIET:
                skipped[node.tag] += 1

    loops = 0
    for r in (r for r in records if r.tag == "FAM"):
        husb, wife = ids.get(r.get("HUSB")), ids.get(r.get("WIFE"))
        if husb and wife and husb != wife and not db.one(
            "SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", husb, wife
        ):
            marr = next(iter(r.every("MARR")), Node(1, "", "MARR", ""))
            c.insert("couple", a_id=husb, b_id=wife, date=marr.get("DATE"), place=marr.get("PLAC"))
            for div in r.every("DIV")[:1]:
                for pid in (husb, wife):
                    c.insert("fact", person_id=pid, type="divorce", date=div.get("DATE").strip(),
                             place=div.get("PLAC").strip(), source=source(div), status="imported")
        for child in r.every("CHIL"):
            cid = ids.get(child.value)
            for role, parent in (("father", husb), ("mother", wife)):
                if not cid or not parent:
                    continue
                link = db.one("SELECT parent_id FROM parent_link WHERE child_id = ? AND role = ?", cid, role)
                if link and link["parent_id"] == parent:
                    continue
                if link:
                    skipped["second set of parents"] += 1
                    continue
                if is_ancestor(db, cid, parent):
                    loops += 1
                    continue
                c.insert("parent_link", child_id=cid, parent_id=parent, role=role, status="imported")
    if not ids:
        raise GedcomError("The file has no people in it.")
    warnings = [f"{tag}: {n} not imported" for tag, n in sorted(skipped.items())]
    if loops:
        warnings.append(f"{loops} links left out because they made someone their own ancestor")
    return {"people": len(ids), "reused": reused, "ids": list(ids.values()), "warnings": warnings}


def _identity(given: str, surname: str, born: str) -> tuple[str, str, str] | None:
    """A key two entries share only if they are surely one person, or None when too little is known."""
    try:
        day = parse_date(born).norm
    except DateParseError:
        return None
    if not (given and surname and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)):
        return None
    return fold(given), fold(surname), day


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()


def _date(raw: str) -> str:
    """A date in GEDCOM form, or the original words as a phrase."""

    def plain(iso: str) -> str:
        parts = iso.split("-")
        return " ".join(([str(int(parts[2]))] if len(parts) > 2 else [])
                        + ([_MONTHS[int(parts[1]) - 1]] if len(parts) > 1 else []) + [parts[0]])

    try:
        parsed = parse_date(raw)
    except DateParseError:
        return f"({raw})"
    if parsed.norm.startswith("BET ") and parsed.start and parsed.end:
        a, b = parsed.norm[4:].split(" AND ")
        return f"BET {plain(a)} AND {plain(b)}"
    if re.fullmatch(r"\d{4}-Q\d", parsed.norm):
        q = int(parsed.norm[-1])
        year = parsed.norm[:4]
        return f"BET {_MONTHS[3 * q - 3]} {year} AND {_MONTHS[3 * q - 1]} {year}"
    if re.fullmatch(r"\d{4}(-\d{2}){0,2}", parsed.norm):
        return plain(parsed.norm)
    return parsed.norm


KIN = {"sibling_of": "brother or sister", "half_sibling_of": "half-brother or half-sister",
       "step_parent_of": "step-parent", "grandparent_of": "grandparent", "aunt_uncle_of": "aunt or uncle",
       "cousin_of": "cousin", "in_law_of": "in-law", "relative_of": "relative"}


def export(db: Database, *, provisional: bool = False, living: bool = False, only: set[int] | None = None) -> str:
    """The tree, or everyone, as GEDCOM 5.5.1, which other family tree programs open."""
    people = {p["id"]: p for p in db.all("SELECT * FROM person ORDER BY id")
              if only is None or p["id"] in only}
    if not provisional:
        people = {i: p for i, p in people.items() if p["status"] == "confirmed"}
    kin: dict[int, list[sqlite3.Row]] = {}
    for k in db.all("SELECT * FROM kin ORDER BY id"):
        if k["a_id"] in people and k["b_id"] in people:
            kin.setdefault(k["b_id"], []).append(k)
    private = set() if living else {i for i in people if maybe_living(db, i)}
    links = [k for k in db.all("SELECT * FROM parent_link")
             if k["child_id"] in people and k["parent_id"] in people
             and (provisional or k["status"] != "provisional")]
    families: dict[tuple[int | None, int | None], list[int]] = {}
    pairs: dict[int, dict[str, int]] = {}
    for k in links:
        pairs.setdefault(k["child_id"], {})[k["role"]] = k["parent_id"]
    for child, pair in pairs.items():
        families.setdefault((pair.get("father"), pair.get("mother")), []).append(child)
    marriages = {}
    for m in db.all("SELECT * FROM couple"):
        if m["a_id"] in people and m["b_id"] in people:
            a, b = m["a_id"], m["b_id"]
            key = (b, a) if (b, a) in families or people[a]["sex"] == "F" else (a, b)
            marriages[key] = m
            families.setdefault(key, [])

    member_of: dict[int, list[str]] = {}
    for i, (key, children) in enumerate(families.items(), 1):
        for who in key:
            if who:
                member_of.setdefault(who, []).append(f"1 FAMS @F{i}@")
        for child in children:
            member_of.setdefault(child, []).append(f"1 FAMC @F{i}@")

    out = ["0 HEAD", "1 SOUR genealogy-agent", f"2 VERS {__version__}", "1 GEDC", "2 VERS 5.5.1",
           "2 FORM LINEAGE-LINKED", "1 CHAR UTF-8", "1 SUBM @U1@", "0 @U1@ SUBM", "1 NAME Not given"]

    def text(level: int, tag: str, value: str) -> None:
        lines = value.replace("@", "@@").splitlines() or [""]
        for i, line in enumerate(lines):
            chunks = [line[j:j + 200] for j in range(0, len(line), 200)] or [""]
            for k, chunk in enumerate(chunks):
                if i == 0 and k == 0:
                    out.append(f"{level} {tag} {chunk}" if chunk else f"{level} {tag}")
                else:
                    out.append(f"{level + 1} {'CONC' if k else 'CONT'} {chunk}")

    for pid, p in people.items():
        out.append(f"0 @I{pid}@ INDI")
        if pid in private:
            out.append("1 NAME Living //")
        else:
            text(1, "NAME", f"{p['given']} /{p['surname']}/")
            for n in db.all("SELECT * FROM person_name WHERE person_id = ?", pid):
                text(1, "NAME", f"{n['given']} /{n['surname']}/")
                out.append("2 TYPE " + n["kind"])
        if p["sex"]:
            out.append(f"1 SEX {p['sex']}")
        if pid not in private:
            for f in db.all("SELECT * FROM fact WHERE person_id = ? AND set_aside = 0", pid):
                if f["status"] == "provisional" and not provisional:
                    continue
                tag = TAGS.get(f["type"])
                if tag:
                    text(1, tag, f["value"])
                else:
                    text(1, "EVEN", f["value"])
                    out.append(f"2 TYPE {f['type']}")
                if f["date"]:
                    out.append(f"2 DATE {_date(f['date'])}")
                if f["place"]:
                    text(2, "PLAC", f["place"])
                if f["source"]:
                    text(2, "SOUR", f["source"])
            if p["notes"]:
                text(1, "NOTE", p["notes"])
            if p["status"] == "provisional":
                out.append("1 NOTE Provisional: proposed by the research agent and not yet approved.")
        out += member_of.get(pid, [])
        for k in kin.get(pid, []):  # relationships that families cannot express
            out += [f"1 ASSO @I{k['a_id']}@", f"2 RELA {KIN[k['type']]}"]
    for i, (key, children) in enumerate(families.items(), 1):
        out.append(f"0 @F{i}@ FAM")
        out += [f"1 {tag} @I{who}@" for tag, who in zip(("HUSB", "WIFE"), key, strict=True) if who]
        wed = marriages.get(key)
        if wed and (wed["date"] or wed["place"]) and not private & set(key):
            out.append("1 MARR")
            if wed["date"]:
                out.append(f"2 DATE {_date(wed['date'])}")
            if wed["place"]:
                text(2, "PLAC", wed["place"])
        out += [f"1 CHIL @I{child}@" for child in children]
    return "\n".join([*out, "0 TRLR", ""])
