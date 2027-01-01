"""Family file (GEDCOM) import and export. Everything imported starts out unproven."""

from __future__ import annotations

import logging
import re
import sqlite3
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import zip_longest
from typing import IO, Any

from . import __version__, stated
from .artifacts import MAX_BYTES
from .dates import DateParseError, parse_date
from .db import Change, Database
from .names import fold, split_full
from .tree import is_ancestor, maybe_living

log = logging.getLogger(__name__)

EVENTS = {"BIRT": "birth", "BAPM": "baptism", "CHR": "baptism", "DEAT": "death", "BURI": "burial",
          "RESI": "residence", "CENS": "residence", "OCCU": "occupation", "IMMI": "immigration",
          "NATU": "naturalization", "PROB": "probate", "EDUC": "education", "RELI": "religion"}
TAGS = {"birth": "BIRT", "baptism": "BAPM", "death": "DEAT", "burial": "BURI", "residence": "RESI",
        "occupation": "OCCU", "immigration": "IMMI", "naturalization": "NATU", "probate": "PROB",
        "education": "EDUC", "religion": "RELI"}
# Events the app has no type for. They come in under "other", with these words.
OTHER = {"ADOP": "Adoption", "BARM": "Bar mitzvah", "BASM": "Bat mitzvah", "BLES": "Blessing", "CHRA": "Baptism as an "
         "adult", "CONF": "Confirmation", "DSCR": "Description", "FCOM": "First communion", "GRAD": "Graduation",
         "NATI": "Nationality", "ORDN": "Ordination", "PROP": "Property", "RETI": "Retirement", "TITL": "Title",
         "EVEN": "", "FACT": ""}
ALIKE = {"CREM": ("burial", "Cremated"), "EMIG": ("immigration", "Left"), "WILL": ("probate", "Will"),
         "MILI": ("military", ""), "_MILT": ("military", ""), "_MILI": ("military", "")}
VALUED = {"OCCU", "EDUC", "RELI"}  # their own text is the fact
UNTAGGED = {"divorce", "military", "other", *stated.KINDS}  # the app's types that GEDCOM has no tag for
_LINE = re.compile(r"^\s*(\d+) +(?:(@[^@]+@) +)?([A-Za-z0-9_]+)(?: (.*))?$")
_QUIET = {"CHAN", "RIN", "_UID", "UID", "_APID", "GIVN", "SURN", "REFN", "_TREE", "EXID", "FAMC", "FAMS", "SUBM",
          "HUSB", "WIFE", "CHIL", "RESN"}
_PERSON = {"NAME", "SEX", "NOTE", "SNOTE", "SOUR", "OBJE", "ASSO"}  # dealt with by themselves
PEDIGREE = {"adopted": "adoptive", "adoptive": "adoptive", "foster": "foster", "step": "step", "guardian": "other",
            "sealing": "other", "related": "other", "private": "", "natural": "", "birth": ""}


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


@dataclass
class Media:
    """A picture or paper the file lists for someone."""

    person_id: int
    path: str
    title: str
    first: bool  # marked as the one to show


def unpack(file: IO[bytes]) -> tuple[bytes, Callable[[str], bytes | None]]:
    """A family file out of a zip that also holds its pictures, and how to get at those by the name the file gives."""
    try:
        with zipfile.ZipFile(file) as archive:
            inside = [x for x in archive.infolist() if not x.is_dir() and "__MACOSX" not in x.filename]
            trees = [x for x in inside if x.filename.lower().endswith((".ged", ".gedcom"))]
            if len(trees) != 1:
                raise GedcomError("Put one family file in the zip, together with its pictures."
                                  if trees else "There is no family file (.ged) in this zip.")
            if trees[0].file_size > MAX_BYTES:
                raise GedcomError("The family file in this zip is too large.")
            text = archive.read(trees[0])
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise GedcomError("This zip is damaged or locked with a password.") from exc
    whole = {_plain(x.filename): x for x in inside}
    short: dict[str, list[zipfile.ZipInfo]] = {}
    for x in inside:
        short.setdefault(_plain(x.filename).rpartition("/")[2], []).append(x)

    def get(path: str) -> bytes | None:
        """The file, wherever in the zip it is. A name that fits several is left alone."""
        wanted = _plain(path)
        same = short.get(wanted.rpartition("/")[2], [])
        found = whole.get(wanted) or (same[0] if len(same) == 1 else None)
        if found is None or found.file_size > MAX_BYTES:
            return None
        try:
            with zipfile.ZipFile(file) as archive:
                return archive.read(found)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            return None

    return text, get


def _plain(path: str) -> str:
    return path.replace("\\", "/").strip().lower().removeprefix("./")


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


@dataclass(frozen=True)
class Claim:
    """One parent a family names for a child, and in what way they are a parent."""

    role: str
    parent: int
    kind: str
    family: str
    main: bool


def import_file(db: Database, c: Change, data: bytes) -> dict[str, Any]:
    """Add every person in a family file to the registry.

    Someone already here under the same full name and the same exact day of birth is reused, not added twice.
    """
    records = parse(decode(data))
    listed = {r.xref: r for r in records if r.tag == "OBJE"}
    media: list[Media] = []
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
        return "; ".join(dict.fromkeys(x for x in cited if x))

    def noted(node: Node) -> str:
        return "\n".join(x for n in node.every("NOTE", "SNOTE") if (x := notes.get(n.value, n.value).strip()))

    def pictured(node: Node, pid: int) -> None:
        for o in node.every("OBJE"):
            whole = listed.get(o.value, o)
            for f in whole.every("FILE"):
                if f.value.strip():
                    media.append(Media(pid, f.value.strip(), whole.get("TITL") or f.get("TITL"),
                                       "Y" in (o.get("_PRIM").upper()[:1], whole.get("_PRIM").upper()[:1])))

    def event(pid: int, node: Node) -> bool:
        """Enter one event with all it says. False when it is of a kind the app does not know."""
        said = "" if node.value.strip().upper() == "Y" else node.value.strip()
        named = node.get("TYPE").strip()
        if node.tag in EVENTS:
            kind, said = EVENTS[node.tag], "; ".join(x for x in (said, named) if x)
        elif node.tag in ALIKE:
            kind, word = ALIKE[node.tag]
            said = ": ".join(x for x in (word or named, said) if x)
        elif node.tag == "EVEN" and named.lower() in UNTAGGED:
            kind = named.lower()
        elif node.tag in OTHER:
            kind, said = "other", ": ".join(x for x in (OTHER[node.tag] or named, said) if x)
        else:
            return False
        address = next((" ".join(", ".join(x for x in (a.value, *(c.value for c in a.children)) if x).split())
                        for a in node.every("ADDR")), "")
        said = "; ".join(dict.fromkeys(x for x in (said, node.get("CAUS").strip(), address) if x))
        date, place, note = node.get("DATE").strip(), node.get("PLAC").strip(), noted(node)
        pictured(node, pid)
        if date or place or said or note or kind in stated.KINDS:
            c.insert("fact", person_id=pid, type=kind, date=date, place=place, value=said, note=note,
                     source=source(node), status="imported")
        return True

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
        cited = "; ".join(dict.fromkeys(x for x in (source(r), *(source(n) for n in name_nodes)) if x))
        text = "\n".join(x for x in (noted(r), f"Sources: {cited}" if cited else "") if x)
        pid = ids[r.xref] = c.insert(
            "person", given=given, surname=surname, sex=sex if sex in ("M", "F") else "", living=living,
            status="confirmed", origin="import", notes=text, xref=r.xref, created_at=_now())
        for n in name_nodes[1:]:
            g, s = _name(n.value)
            c.insert("person_name", person_id=pid, given=g, surname=s, kind=(n.get("TYPE") or "other").lower())
        pictured(r, pid)
        for node in r.children:
            if node.tag not in _PERSON | _QUIET and not event(pid, node):
                skipped[node.tag] += 1

    ties = {text: kind for kind, text in KIN.items()}
    for r in (r for r in records if r.tag == "INDI"):
        for asso in r.every("ASSO"):
            other, kind = ids.get(asso.value), ties.get((asso.get("RELA") or asso.get("ROLE")).strip().lower())
            if other is None or kind is None:
                skipped["ASSO"] += 1
            elif other != ids[r.xref] and not db.one("SELECT 1 FROM kin WHERE a_id = ? AND type = ? AND b_id = ?",
                                                     other, kind, ids[r.xref]):
                c.insert("kin", a_id=other, type=kind, b_id=ids[r.xref])

    claims: dict[int, list[Claim]] = {}
    kinds = {(r.xref, f.value): f for r in records if r.tag == "INDI" for f in r.every("FAMC")}
    for r in (r for r in records if r.tag == "FAM"):
        husb, wife = ids.get(r.get("HUSB")), ids.get(r.get("WIFE"))
        if husb and wife and husb != wife and not db.one(
            "SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", husb, wife
        ):
            marr = next(iter(r.every("MARR")), Node(1, "", "MARR", ""))
            c.insert("couple", a_id=husb, b_id=wife, date=marr.get("DATE").strip(), place=marr.get("PLAC").strip(),
                     source="; ".join(dict.fromkeys(x for x in (source(marr), source(r)) if x)),
                     note="\n".join(x for x in (noted(marr), noted(r)) if x))
            for div in r.every("DIV")[:1]:
                for pid in (husb, wife):
                    c.insert("fact", person_id=pid, type="divorce", date=div.get("DATE").strip(),
                             place=div.get("PLAC").strip(), source=source(div), note=noted(div), status="imported")
        for tag in (n.tag for n in r.children):
            if tag not in {"MARR", "DIV", "NOTE", "SNOTE", "SOUR", "OBJE"} | _QUIET:
                skipped[f"{tag} of a couple"] += 1
        for node in (r, *r.every("MARR")):
            if husb or wife:
                pictured(node, husb or wife or 0)
        for child in r.every("CHIL"):
            tie = kinds.get((child.value, r.xref), Node(1, "", "FAMC", ""))
            for role, parent, tag in (("father", husb, "_FREL"), ("mother", wife, "_MREL")):
                if (cid := ids.get(child.value)) and parent:
                    said = (child.get(tag) or tie.get("PEDI")).strip().lower()
                    claims.setdefault(cid, []).append(Claim(role, parent, PEDIGREE.get(said, "other" if said else ""),
                                                            r.xref, bool(tie.get("_PRIMARY"))))
    loops = beside = 0
    for cid, found in claims.items():
        # The line that is researched: the one marked so, or else the parents by birth, or else the first named.
        marked = [k for k in found if k.main]
        birth = [k for k in found if not k.kind]
        for k in sorted(found, key=lambda k: k not in marked):
            if any(p["parent_id"] == k.parent for p in db.all(
                    "SELECT parent_id FROM parent_link WHERE child_id = ?1 UNION SELECT parent_id FROM other_parent "
                    "WHERE child_id = ?1", cid)):
                continue
            if is_ancestor(db, cid, k.parent):
                loops += 1
                continue
            first = k in marked if marked else k in birth if birth else k.family == found[0].family
            table = "parent_link" if first and not db.one(
                "SELECT 1 FROM parent_link WHERE child_id = ? AND role = ?", cid, k.role) else "other_parent"
            c.insert(table, child_id=cid, parent_id=k.parent, role=k.role, kind=k.kind, status="imported")
            beside += table == "other_parent"
    if not ids:
        raise GedcomError("The file has no people in it.")
    warnings = [f"{tag}: {n} not imported" for tag, n in sorted(skipped.items())]
    if loops:
        warnings.append(f"{loops} links left out because they made someone their own ancestor")
    if beside:
        warnings.append(f"{beside} adoptive, step or second parent{'s were' if beside > 1 else ' was'} kept beside the "
                        "ones whose line is researched. Open a person to choose another line")
    log.info("Took in a family file of %s KB: %d people, %d of them already here, %d photos. %s",
             f"{len(data) / 1024:,.0f}", len(ids), reused, len(media), ". ".join(warnings))
    return {"people": len(ids), "reused": reused, "ids": list(ids.values()), "warnings": warnings, "media": media}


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
    if re.fullmatch(r"\d{4}-Q\d", parsed.norm):
        q = int(parsed.norm[-1])
        year = parsed.norm[:4]
        return f"BET {_MONTHS[3 * q - 3]} {year} AND {_MONTHS[3 * q - 1]} {year}"
    return re.sub(r"\d{4}(?:-\d{2}){1,2}", lambda m: plain(m[0]), parsed.norm)


KIN = {"sibling_of": "brother or sister", "half_sibling_of": "half-brother or half-sister",
       "step_parent_of": "step-parent", "grandparent_of": "grandparent", "aunt_uncle_of": "aunt or uncle",
       "cousin_of": "cousin", "in_law_of": "in-law", "relative_of": "relative"}


def export(db: Database, *, provisional: bool = False, living: bool = False, only: set[int] | None = None) -> str:
    """The tree, or everyone, as GEDCOM 5.5.1, which other family tree programs open."""
    people = {p["id"]: p for p in db.all("SELECT * FROM person ORDER BY id")
              if only is None or p["id"] in only}
    if not provisional:
        people = {i: p for i, p in people.items() if p["status"] == "confirmed"}
    log.info("Exporting %d people to a family file", len(people))
    kin: dict[int, list[sqlite3.Row]] = {}
    for k in db.all("SELECT * FROM kin ORDER BY id"):
        if k["a_id"] in people and k["b_id"] in people:
            kin.setdefault(k["b_id"], []).append(k)
    private = set() if living else {i for i in people if maybe_living(db, i)}
    links = [k for k in db.all("SELECT * FROM parent_link")
             if k["child_id"] in people and k["parent_id"] in people
             and (provisional or k["status"] != "provisional")]
    further = [k for k in db.all("SELECT * FROM other_parent ORDER BY id")
               if k["child_id"] in people and k["parent_id"] in people]
    families: dict[tuple[int | None, int | None], list[int]] = {}
    pairs: dict[int, dict[str, int]] = {}
    for k in links:
        pairs.setdefault(k["child_id"], {})[k["role"]] = k["parent_id"]
    for child, pair in pairs.items():
        families.setdefault((pair.get("father"), pair.get("mother")), []).append(child)
    kinds = {(k["child_id"], k["parent_id"]): k["kind"] for k in (*links, *further)}
    second = {k["child_id"] for k in further}
    main = {child: (pair.get("father"), pair.get("mother")) for child, pair in pairs.items()}
    sets: dict[tuple[int, str], dict[str, list[int]]] = {}
    for k in further:
        sets.setdefault((k["child_id"], k["kind"]), {}).setdefault(k["role"], []).append(k["parent_id"])
    for (child, _), named in sets.items():
        both = zip_longest(named.get("father", []), named.get("mother", []))
        for pair_of in both:
            if child not in families.setdefault(pair_of, []):
                families[pair_of].append(child)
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
            lines = member_of.setdefault(child, [])
            lines.append(f"1 FAMC @F{i}@")
            pedigree = {kinds.get((child, who), "") for who in key if who}
            if len(pedigree) == 1 and (word := {"adoptive": "adopted", "foster": "foster"}.get(*pedigree)):
                lines.append(f"2 PEDI {word}")
            if child in second and main.get(child) == key:
                lines.append("2 _PRIMARY Y")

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
                if tag and tag not in VALUED:
                    out.append(f"1 {tag}")
                    if f["value"]:
                        text(2, "CAUS" if tag == "DEAT" else "TYPE", f["value"])
                elif tag:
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
                if f["note"]:
                    text(2, "NOTE", f["note"])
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
        if wed and any(wed[x] for x in ("date", "place", "source", "note")) and not private & set(key):
            out.append("1 MARR")
            if wed["date"]:
                out.append(f"2 DATE {_date(wed['date'])}")
            if wed["place"]:
                text(2, "PLAC", wed["place"])
            if wed["source"]:
                text(2, "SOUR", wed["source"])
            if wed["note"]:
                text(2, "NOTE", wed["note"])
        for child in children:
            out.append(f"1 CHIL @I{child}@")
            for tag, who in zip(("_FREL", "_MREL"), key, strict=True):
                if word := {"adoptive": "Adopted", "foster": "Foster", "step": "Step", "other": "Guardian"}.get(
                        kinds.get((child, who), "") if who else ""):
                    out.append(f"2 {tag} {word}")
    return "\n".join([*out, "0 TRLR", ""])
