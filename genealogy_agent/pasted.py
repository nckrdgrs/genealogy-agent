"""Turning a copied record page into a reading, with plain code only.

FamilySearch bars AI use of its records, so nothing here may call a model. The page layout is not promised by
anyone and changes, so labels are matched loosely, in any order, whether they came as table cells, as "label: value"
or as a label with its value on the next line. The user checks the result before anything is saved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .names import fold, full, split_full
from .reading import ReadDetail, Reading, ReadPerson, ReadRelation

MAX_PASTE = 200_000

FIELDS = {
    "name": "name", "full name": "name", "sex": "sex", "gender": "sex", "age": "age", "age at death": "age",
    "birth date": "birth_date", "date of birth": "birth_date", "birth year": "birth_year",
    "birth year estimated": "birth_year", "estimated birth year": "birth_year",
    "birthplace": "birth_place", "birth place": "birth_place", "place of birth": "birth_place",
    "death date": "death_date", "date of death": "death_date", "death year": "death_date",
    "death place": "death_place", "place of death": "death_place",
    "residence": "residence", "residence place": "residence", "occupation": "occupation",
    "event type": "event_type", "record type": "event_type", "event date": "event_date", "event year": "event_date",
    "event place": "event_place", "marriage date": "event_date", "marriage place": "event_place",
    "burial date": "burial_date", "burial place": "burial_place", "christening date": "baptism_date",
    "christening place": "baptism_place", "baptism date": "baptism_date", "baptism place": "baptism_place",
    "relationship to head of household": "role", "relationship to head": "role",
    "relation to head of household": "role", "relation to head": "role", "relation to head of house": "role",
    "collection": "collection", "record collection": "collection", "collection name": "collection",
}
# Known labels without a field of their own. What they say is kept as other details of the record.
IGNORED = {"race", "marital status", "event place", "affiliate name", "affiliate publication title", "line number",
           "sheet number", "sheet letter", "page number", "household id", "household identifier", "family number",
           "digital folder number", "image number", "film number", "gs film number", "microfilm number",
           "reference id", "indexing batch", "certificate number", "registration district", "enumeration district"}
# Of these, the ones that say something of a person. The rest are about the record.
PERSONAL = {"race": "Race", "marital status": "Marital status"}
OWNERS = "father|mother|spouse|husband|wife|bride|groom|child"
OWNED = re.compile(rf"({OWNERS})s? (.+)")
COLUMNS = {"household": "name", "name": "name", "full name": "name", "role": "role", "relationship": "role",
           "relationship to head": "role", "relationship to head of household": "role",
           "relationship to primary": "role",
           "sex": "sex", "gender": "sex", "age": "age", "birthplace": "birth_place", "birth place": "birth_place",
           "birth date": "birth_date", "birth year": "birth_year", "birth year estimated": "birth_year",
           "race": "race", "marital status": "marital status", "occupation": "occupation"}
SECTIONS = {"household", "household members", "parents and siblings", "spouse and children", "spouses and children",
            "family members", "other people on this record", "others on this record", "people on this record"}
STOP = {"similar records", "similar historical records", "more records like this"}

# What someone listed with a role is to the head of the household, or to the person the record is about.
ROLES = {
    "wife": ("spouse_of", "F"), "husband": ("spouse_of", "M"), "spouse": ("spouse_of", ""),
    "son": ("child_of", "M"), "daughter": ("child_of", "F"), "child": ("child_of", ""),
    "father": ("parent_of", "M"), "mother": ("parent_of", "F"), "parent": ("parent_of", ""),
    "brother": ("sibling_of", "M"), "sister": ("sibling_of", "F"), "sibling": ("sibling_of", ""),
    "half brother": ("half_sibling_of", "M"), "half sister": ("half_sibling_of", "F"),
    "stepson": ("step_child_of", "M"), "step son": ("step_child_of", "M"),
    "stepdaughter": ("step_child_of", "F"), "step daughter": ("step_child_of", "F"),
    "stepchild": ("step_child_of", ""), "step child": ("step_child_of", ""),
    "stepfather": ("step_parent_of", "M"), "stepmother": ("step_parent_of", "F"),
    "grandson": ("grandchild_of", "M"), "granddaughter": ("grandchild_of", "F"), "grandchild": ("grandchild_of", ""),
    "grandfather": ("grandparent_of", "M"), "grandmother": ("grandparent_of", "F"),
    "nephew": ("niece_nephew_of", "M"), "niece": ("niece_nephew_of", "F"),
    "uncle": ("aunt_uncle_of", "M"), "aunt": ("aunt_uncle_of", "F"), "cousin": ("cousin_of", ""),
    "father in law": ("in_law_of", "M"), "mother in law": ("in_law_of", "F"), "son in law": ("in_law_of", "M"),
    "daughter in law": ("in_law_of", "F"), "brother in law": ("in_law_of", "M"), "sister in law": ("in_law_of", "F"),
}
HEADS = {"head", "self", "head of household", "head of house"}
OTHERS = {"boarder", "lodger", "roomer", "servant", "employee", "partner", "visitor", "inmate", "patient", "other",
          "adopted son", "adopted daughter", "hired man", "housekeeper"}
SEXES = {"m", "f", "male", "female", "unknown"}

# The kind of record, from the words of its event type or collection. The first that fits wins.
KINDS = [("obituar", "obituary"), ("census", "census"), ("burial", "burial"), ("cemeter", "burial"),
         ("find a grave", "burial"), ("death", "death"), ("divorce", "divorce"),
         ("marriage", "marriage"), ("banns", "marriage"),
         ("baptis", "baptism"), ("christening", "baptism"), ("birth", "birth"), ("probate", "probate"),
         ("will", "probate"), ("draft", "military"), ("military", "military"), ("pension", "military"),
         ("immigration", "immigration"), ("passenger", "immigration"), ("naturalization", "immigration"),
         ("newspaper", "newspaper")]

ARK = re.compile(r"https?://(?:www\.)?familysearch\.org/(?:[a-z]{2}/)?ark:/\d+/[\w:-]+", re.I)
CITED = re.compile(r"[\"“]([^\"“”\n]{4,150}?),?[\"”],?\s*(?:,|database|index|•|FamilySearch)", re.I)


class PasteError(ValueError):
    pass


@dataclass
class Someone:
    values: dict[str, str] = field(default_factory=dict)
    role: str = ""
    lines: list[str] = field(default_factory=list)
    more: list[tuple[str, str, str]] = field(default_factory=list)  # label, value and the line it was on

    @property
    def name(self) -> str:
        return self.values.get("name", "")


@dataclass
class Draft:
    title: str
    source: str
    url: str
    reading: Reading
    details: int  # how many labelled details or listed people it was made from


def _label(text: str) -> tuple[tuple[str, ...], str, bool] | None:
    """Whose detail a label names, which detail, and whether it is the wording of the original."""
    words = fold(text)
    original = words.endswith(" original")
    words = words.removesuffix(" original")
    owners: list[str] = []
    while words not in FIELDS and words not in IGNORED:
        found = OWNED.fullmatch(words)
        if not found or len(owners) == 2:
            return None
        owners.append(found[1])
        words = found[2]
    return tuple(owners), FIELDS.get(words, ""), original


def starts_label(text: str) -> bool:
    """Whether some words are a label, or the start of one that goes on below."""
    words = fold(text)
    return bool(words) and (_label(text) is not None or any(x.startswith(words + " ") for x in {*FIELDS, *IGNORED}))


def _role(text: str) -> str:
    words = fold(text)
    return words if words in ROLES or words in HEADS or words in OTHERS else ""


def _rows(text: str) -> list[list[str]]:
    text = re.sub(r"\r\n?|[\u2028\u2029]", "\n", text).replace("\u00a0", " ")
    text = re.sub(r"\n[ ]*\t", "\t", text)  # a table cell that held its own line
    rows = []
    for line in text.split("\n"):
        cells = [" ".join(c.split()) for c in line.split("\t")]
        if any(cells):
            rows.append(cells)
    return rows


class _Page:
    def __init__(self, text: str) -> None:
        self.rows = _rows(text)
        self.found: dict[tuple[str, ...], Someone] = {}
        self.originals: list[tuple[Someone, str, str]] = []
        self.listed: list[Someone] = []
        self.kept: list[str] = []
        self.extra: list[str] = []  # lines that say something, but by themselves do not make a record
        self.more: list[tuple[str, str, str]] = []  # what they say of the record itself
        self.section = False
        at = 0
        while at < len(self.rows):
            if len(self.rows[at]) == 1 and fold(self.rows[at][0]) in STOP:
                break
            at = (self._table(at) or self._stacked_table(at) or self._side_by_side(at) or self._detail(at)
                  or self._listed(at) or at + 1)
        for who, key, value in self.originals:
            who.values.setdefault(key, value)

    def _single(self, at: int) -> str:
        """The text of a row that has just one cell."""
        filled = [c for c in self.rows[at] if c] if at < len(self.rows) else []
        return filled[0] if len(filled) == 1 else ""

    def _known(self, at: int) -> bool:
        text = self._single(at)
        return fold(text) in SECTIONS or fold(text) in STOP or _label(text.split(":", 1)[0]) is not None

    def _list(self, columns: list[str], cells: list[str]) -> None:
        values: dict[str, str] = {}
        for column, cell in zip(columns, cells, strict=False):
            if column and cell:
                values.setdefault(column, cell)
        role = fold(values.pop("role", ""))
        if values.get("name"):
            line = " | ".join(c for c in cells if c)
            more = [(label, values.pop(key), line) for key, label in PERSONAL.items() if key in values]
            self.listed.append(Someone(values, role, [line], more))
            self.kept.append(line)

    def _table(self, at: int) -> int:
        """People in a table with a row of headings."""
        head = [fold(c) for c in self.rows[at]]
        columns = [COLUMNS.get(c) for c in head]
        strange = any(c is None and h for c, h in zip(columns, head, strict=True))
        if strange or "name" not in columns or not {"role", "age", "sex"} & set(columns):
            return 0
        # Labels side by side with their values below look the same, so a list must name a role or a household.
        if "role" not in columns and "household" not in head:
            return 0
        at += 1
        while at < len(self.rows) and len(self.rows[at]) > 1 and _label(self.rows[at][0]) is None:
            self._list([c or "" for c in columns], self.rows[at])
            at += 1
        return at

    def _stacked_table(self, at: int) -> int:
        """The same table when every cell came on a line of its own."""
        columns: list[str] = []
        end = at
        while (word := fold(self._single(end))) in COLUMNS:
            if COLUMNS[word] == "name" and columns == ["name"]:
                columns = []  # "Household" was the heading above the table
            if COLUMNS[word] and COLUMNS[word] in columns:
                break
            columns.append(COLUMNS[word])
            end += 1
        if len(columns) < 3 or columns[0] != "name" or not {"role", "sex"} & set(columns):
            return 0
        while end + len(columns) <= len(self.rows):
            cells = [self._single(end + n) for n in range(len(columns))]
            row = dict(zip(columns, cells, strict=True))
            if "sex" in row and fold(row["sex"]) not in SEXES or "role" in row and not _role(row["role"]):
                break
            self._list(columns, cells)
            end += len(columns)
        return end

    def _side_by_side(self, at: int) -> int:
        """Labels next to each other, with their values in the row below."""
        labels, below = self.rows[at], self.rows[at + 1] if at + 1 < len(self.rows) else []
        if not 2 <= len(labels) == len(below) or not all(_label(x) for x in labels) or any(_label(x) for x in below):
            return 0
        for name, value in zip(labels, below, strict=True):
            if value:
                self._keep(name, value)
        return at + 2

    def _keep(self, name: str, value: str) -> None:
        label = _label(name)
        if not label:
            return
        owners, key, original = label
        if not key:
            line = f"{name.rstrip(':')}: {value}"
            self.extra.append(line)
            words = fold(name).removesuffix(" original")
            what = next((said for word, said in PERSONAL.items() if words.endswith(word)), "")
            into = self.found.setdefault(owners, Someone()).more if what else self.more
            into.append((what or name.rstrip(":"), value, line))
            return
        self.kept.append(f"{name.rstrip(':')}: {value}")
        who = self.found.setdefault(owners, Someone())
        who.lines.append(self.kept[-1])
        if original:
            self.originals.append((who, key, value))
        else:
            who.values.setdefault(key, value)

    def _detail(self, at: int) -> int:
        """One label with its value."""
        cells = self.rows[at]
        name, value, after = cells[0], next((c for c in cells[1:] if c), ""), at + 1
        if not value and ":" in name and _label(name.split(":", 1)[0]):
            name, value = (x.strip() for x in name.split(":", 1))
        if _label(name) is None:
            return 0
        if value and _label(value):
            return after  # two labels side by side, with no telling which value is whose
        self.section = False
        if not value:
            value = self._single(at + 1)
            if not value or self._known(at + 1):
                return after
            after += 1
        self._keep(name, value)
        return after

    def _listed(self, at: int) -> int:
        """Someone listed under a heading such as "Household": a name, their role, then perhaps sex and age."""
        text = self._single(at)
        if fold(text) in SECTIONS:
            self.section = True
            return at + 1
        if not self.section or not text or _role(text):
            return 0
        role = self._single(at + 1)
        if not _role(role):
            return 0
        cells, columns, end = [text, role], ["name", "role"], at + 2
        for column, fits in (("sex", lambda t: fold(t) in SEXES), ("age", lambda t: re.fullmatch(r"\d{1,3}", t))):
            if fits(self._single(end)):
                cells.append(self._single(end))
                columns.append(column)
                end += 1
        self._list(columns, cells)
        return end


def _kind(*sources: str) -> str:
    for text in sources:
        words = f" {fold(text)}"
        for part, kind in KINDS:
            if f" {part}" in words:
                return kind
    return "other"


def _person(who: Someone, key: str) -> ReadPerson:
    v = who.values
    given, surname = split_full(v.get("name", ""))
    year = v.get("birth_year", "")
    born = v.get("birth_date") or (f"abt {year}" if re.fullmatch(r"\d{4}", year) else year)
    sex = v.get("sex", "") if fold(v.get("sex", "")) in SEXES - {"unknown"} else ROLES.get(who.role, ("", ""))[1]
    return ReadPerson(id=key, given=given, surname=surname, sex=sex, age=v.get("age", ""), birth_date=born,
                      birth_place=v.get("birth_place", ""), death_date=v.get("death_date", ""),
                      death_place=v.get("death_place", ""), residence=v.get("residence", ""),
                      occupation=v.get("occupation", ""),
                      quote=next((x for x in who.lines if v.get("name", "") in x), ""))


def _owned(found: dict[tuple[str, ...], Someone]) -> dict[tuple[str, ...], Someone]:
    """People by what they are to the main person, with a bride or groom folded into the person or the spouse."""
    main = found.get((), Someone())
    couple = [o for o in ("groom", "bride") if found.get((o,), Someone()).name]
    same = next((o for o in couple if fold(found[(o,)].name) == fold(main.name)), "")
    if not main.name and couple:
        same = couple[0]
    result: dict[tuple[str, ...], Someone] = {(): main}
    for owners, who in found.items():
        if not owners:
            continue
        # "Bride's father's name" gives (bride, father); a husband, wife, bride or groom who is not the person is
        # their spouse.
        path = tuple("spouse" if o in ("husband", "wife", "bride", "groom") else o for o in owners)
        if owners[0] == same:
            path = path[1:]
        into = result.setdefault(path, Someone())
        for key, value in who.values.items():
            into.values.setdefault(key, value)
        into.lines += who.lines
        into.more += who.more
        if owners[-1] in ("bride", "wife"):
            into.values.setdefault("sex", "F")
        if owners[-1] in ("groom", "husband"):
            into.values.setdefault("sex", "M")
        into.role = into.role or (path[-1] if path else "")
    return result


def _agrees(a: Someone, b: Someone) -> bool:
    """Whether a listed person can be the one already described: the same name, and no different age or sex."""
    ages = [x.values.get("age", "") for x in (a, b)]
    return fold(a.name) == fold(b.name) and (not all(ages) or ages[0] == ages[1])


def read_page(text: str, url: str = "", page_title: str = "", source: str = "") -> Draft:
    """Read what was copied from a record's page. Raises when it holds no record."""
    page = _Page(text[:MAX_PASTE])
    people = _owned(page.found)
    main = people[()]
    titled = re.match(r"([^\"“,•|]{3,80}),? [\"“]", page_title)
    if not main.name and page.found and titled:
        main.values["name"] = titled[1].strip(" ,")
    if not main.name and page.listed and not page.found:
        main = people[()] = page.listed.pop(0)
    if not main.name:
        raise PasteError("No record was found in that text. Open one record, not the list of results, then select and "
                         "copy the whole page.")

    relations: list[tuple[int, str, int, bool, str]] = []
    order: list[Someone] = [main]

    def number(who: Someone) -> int:
        for n, known in enumerate(order):
            if known is who:
                return n
        order.append(who)
        return len(order) - 1

    def relate(who: Someone, kind: str, to: Someone, stated: bool = True) -> None:
        a, b = number(who), number(to)
        if a != b and not any({a, b} == {x[0], x[2]} for x in relations):
            relations.append((a, kind, b, stated, who.lines[0] if who.lines else ""))

    # Named by a label such as "Father's name".
    for path, who in sorted(people.items(), key=lambda x: len(x[0])):
        if path and who.name:
            parent = people.get(path[:-1])
            if parent and parent.name:
                relate(who, ROLES[path[-1]][0], parent)

    # Named in a table. The one described above is usually in it too.
    said = fold(main.values.get("role", ""))
    free = [x for x in order if x.name]
    members: list[Someone] = []
    for row in page.listed:
        known = next((x for x in free if _agrees(x, row) and (x is not main or not said or not row.role
                                                              or said == row.role)), None)
        if known:
            free = [x for x in free if x is not known]
            for key, value in row.values.items():
                known.values.setdefault(key, value)
            known.lines += row.lines
            known.more += [x for x in row.more if x[:2] not in {y[:2] for y in known.more}]
            known.role = row.role or known.role
        members.append(known or row)
    if not main.role and said:
        main.role = said
    head = next((x for x in members if x.role in HEADS), None) or (main if main.role in HEADS else None)
    household = head is not None or bool(said)
    subject = head or (None if household else main)
    if head and main not in members and main is not head:
        members.append(main)
    for who in members:
        if subject and who is not subject and who.role in ROLES:
            relate(who, ROLES[who.role][0], subject)
        else:
            number(who)
    # The spouse of the head is probably the other parent of the children, but the record does not say so.
    if subject:
        partners = [x for x in members if x.role in ("wife", "husband", "spouse") and x is not subject]
        for child in members:
            if len(partners) == 1 and ROLES.get(child.role, ("",))[0] == "child_of" and child is not subject:
                relate(partners[0], "parent_of", child, stated=False)

    v = main.values
    everything = f"{text[:MAX_PASTE]}\n{page_title}"
    cited = CITED.search(everything)
    collection = v.get("collection") or (cited[1].strip() if cited else "")
    kind = _kind(v.get("event_type", ""), collection)
    if _kind(collection) in ("obituary", "census"):
        kind = _kind(collection)
    elif kind == "other" and len(page.listed) > 1 and household:
        kind = "census"
    day, place = v.get("event_date", ""), v.get("event_place", "")
    if kind in ("burial", "baptism"):
        day, place = day or v.get(f"{kind}_date", ""), place or v.get(f"{kind}_place", "")
    if kind in ("birth", "death"):
        if day:
            v.setdefault(f"{kind}_date", day)
        if place:
            v.setdefault(f"{kind}_place", place)
        day, place = day or v.get(f"{kind}_date", ""), place or v.get(f"{kind}_place", "")
    if kind == "census" and place:
        v.setdefault("residence", place)

    arks = [m[0].rstrip(":-") for m in ARK.finditer(f"{url}\n{everything}")]
    address = next((a for a in arks if "/1:1:" in a), "") or url.strip() or (arks[0] if arks else "")
    host = (urlsplit(address).hostname or "") if address else ""
    if host.endswith("familysearch.org") or not source and not host:
        source = "FamilySearch"
    source = source or host

    reading = Reading(
        transcription="\n".join([*([f"Collection: {collection}"] if collection else []), *page.kept, *page.extra]),
        record_type=kind, record_date=day, record_place=place,
        people=[_person(who, f"p{n + 1}") for n, who in enumerate(order) if who.name][:400],
        relations=[ReadRelation.model_validate({"a": f"p{a + 1}", "type": t, "b": f"p{b + 1}", "stated": stated,
                                                "quote": quote}) for a, t, b, stated, quote in relations][:1000],
        details=[ReadDetail(about=about, type="reference" if not about else "other", label=label[:300], value=value,
                            quote=line)
                 for about, found in [*((f"p{n + 1}", who.more) for n, who in enumerate(order) if who.name),
                                      ("", page.more)] for label, value, line in found])
    name = full(*split_full(main.name))
    what = f"{kind[0].upper()}{kind[1:]} record" if kind != "other" else "Record"
    title = f"{what} of {name}" + (f", {collection}" if collection else "")
    return Draft(title[:200], source[:200], address[:1000], reading, len(page.kept))
