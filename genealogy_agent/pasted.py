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
from .reading import DETAILS, ReadDetail, Reading, ReadPerson, ReadRelation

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
# Known labels without a field of their own, whose text is kept as other details. These say something of a person, given
# with the kind of detail each is.
PERSONAL = {
    "race": "other", "color": "other", "marital status": "other", "line number": "reference",
    "titles and terms": "other",
    "attended school": "education", "attending school": "education", "grade completed": "education",
    "highest grade completed": "education", "education": "education", "can read": "education", "can write": "education",
    "can read and write": "education", "speaks english": "other", "native language": "other", "mother tongue": "other",
    "language": "other", "hours worked": "other", "weeks worked": "other", "worker class": "other",
    "class of worker": "other", "occupation industry": "other", "industry": "other", "seeking work": "other",
    "employed": "other", "employment status": "other", "employer": "other", "income": "other", "wages": "other",
    "other income": "other", "years married": "marriage", "age at first marriage": "marriage",
    "number of marriages": "marriage", "number of children": "other", "number of living children": "other",
    "immigration year": "immigration", "year of immigration": "immigration", "citizenship": "naturalization",
    "citizenship status": "naturalization", "nationality": "other", "ethnicity": "other", "religion": "religion",
    "military service": "military", "veteran": "military", "war": "military", "military rank": "military",
    "rank": "military", "regiment": "military", "cause of death": "health", "height": "appearance",
    "weight": "appearance", "complexion": "appearance", "hair color": "appearance", "eye color": "appearance",
    "residence 5 years ago": "other", "same house": "other", "legitimacy": "other", "social security number": "other"}
# And these something of the record, or of the house and its household.
IGNORED = {"event place", "affiliate name", "affiliate publication title", "affiliate publication number",
           "sheet number", "sheet letter", "page number", "page", "household id", "household identifier",
           "familysearch household identifier number", "familysearch household identifier", "family number",
           "dwelling number", "house number", "apartment number", "street", "street address", "ward", "district",
           "farm", "home ownership", "owned or rented", "home value", "digital folder number", "image number",
           "film number", "gs film number", "microfilm number", "reference id", "indexing batch", "certificate number",
           "registration district", "enumeration district", "volume", "entry number", "cemetery"}
KNOWN = {*FIELDS, *PERSONAL, *IGNORED}
# Labels of something that happened, with its date and its place one after the other as the value.
EVENTS = {"census": "census", "birth": "birth", "death": "death", "marriage": "marriage", "burial": "burial",
          "christening": "baptism", "baptism": "baptism", "residence": "residence", "divorce": "divorce",
          "immigration": "immigration", "naturalization": "naturalization"}
DATE = re.compile(r"(?:(?:abt|about|before|after|bef|aft|from)\.? )?(?:\d{1,2} )?(?:[a-z]{3,9}\.? )?(?:\d{1,2},? )?"
                  r"\d{4}(?: ?[-–] ?\d{4})?", re.I)
AGE = re.compile(r"\d{1,3}(?: (?:years?|months?|weeks?|days?)(?: old)?)?", re.I)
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
# Lists where everyone is named by what they are to the person of the record, not to the head of the household.
KIN = {"parents and siblings", "spouse and children", "spouses and children"}
CITE = {"cite this record", "citing this record"}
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
HEADING = re.compile(r"([A-Z][A-Za-z ]{2,40}) • (.{3,150})")  # the kind of record and its collection
CITED = re.compile(r"[\"“]([^\"“”\n]{4,150}?),?[\"”],?\s*(?:,|database|index|•|FamilySearch)", re.I)


class PasteError(ValueError):
    pass


@dataclass
class Someone:
    values: dict[str, str] = field(default_factory=dict)
    role: str = ""
    lines: list[str] = field(default_factory=list)
    more: list[ReadDetail] = field(default_factory=list)
    plain: list[ReadDetail] = field(default_factory=list)  # what the values were made from, for one never named
    kin: str = ""  # what they are to the person of the record, where role says what they are to the head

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


def _add(into: list[ReadDetail], *details: ReadDetail) -> None:
    """Add details, but nothing that was said before."""
    for d in details:
        if not any((fold(x.label), x.value, x.date, x.place) == (fold(d.label), d.value, d.date, d.place)
                   for x in into):
            into.append(d)


def _label(text: str) -> tuple[tuple[str, ...], str, bool, str] | None:
    """Whose detail a label names, which field it fills, whether it is the wording of the original, and its words."""
    words = fold(text)
    original = words.endswith(" original")
    words = words.removesuffix(" original")
    owners: list[str] = []
    while words not in KNOWN:
        found = OWNED.fullmatch(words)
        if not found or len(owners) == 2:
            return None
        owners.append(found[1])
        words = found[2]
    return tuple(owners), FIELDS.get(words, ""), original, words


def starts_label(text: str) -> bool:
    """Whether some words are a label, or the start of one that goes on below."""
    words = fold(text)
    return bool(words) and (_label(text) is not None or any(x.startswith(words + " ") for x in KNOWN))


def is_section(text: str) -> str:
    """The heading of a list of people, without the name in front as in "Ann Pell's Parents and Siblings"."""
    words = fold(text)
    if words in SECTIONS:
        return words
    owned = re.search(r"['’]s? ", text) and len(text) < 150
    return next((x for x in sorted(SECTIONS) if owned and words.endswith(" " + x)), "")


def is_role(text: str) -> str:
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
        self.into = self.found  # whom the details being read are about: the main person, or one described below them
        self.described: list[dict[tuple[str, ...], Someone]] = []
        self.originals: list[tuple[Someone, str, str]] = []
        self.listed: list[Someone] = []
        self.lines: list[str] = []  # everything that was taken down, in the order of the page
        self.details = 0  # how many of the lines make this a record
        self.more: list[ReadDetail] = []  # what is said of the record itself
        self.heading = ("", "")
        self.section = ""  # the list of people being read
        self.family = ""  # the last such list, which goes on after a description of someone in it
        self.running = False  # whether the row before was a label with its value
        at = 0
        while at < len(self.rows):
            text = self._single(at)
            if len(self.rows[at]) == 1 and fold(text) in STOP:
                at += 1
                while at < len(self.rows) and is_section(self._single(at)) not in KIN:  # the family may come after them
                    at += 1
                continue
            if (named := HEADING.fullmatch(text)) and not self.heading[0]:
                self.heading = (named[1], named[2])
            if fold(text) in CITE and (cited := self._single(at + 1)) and not self._known(at + 1):
                _add(self.more, ReadDetail(type="reference", label="Citation", value=cited, quote=cited))
                self.lines.append(cited)
                at += 2
                continue
            after = (self._table(at) or self._stacked_table(at) or self._side_by_side(at) or self._event(at)
                     or self._detail(at))
            if not after:
                after = self._listed(at) or self._unknown(at)
                self.running = self.running and bool(after)
            else:
                self.running = True
            at = after or at + 1
        for who, key, value in self.originals:
            who.values.setdefault(key, value)

    def _single(self, at: int) -> str:
        """The text of a row that has just one cell."""
        filled = [c for c in self.rows[at] if c] if at < len(self.rows) else []
        return filled[0] if len(filled) == 1 else ""

    def _known(self, at: int) -> bool:
        text = self._single(at)
        return bool(is_section(text)) or fold(text) in STOP | CITE or _label(text.split(":", 1)[0]) is not None

    def _starts(self, at: int) -> bool:
        """Whether something new starts at a row: a label, an event, a heading or the end of the page."""
        if at >= len(self.rows) or self._known(at):
            return True
        first = self.rows[at][0]
        return _label(first) is not None or fold(first) in EVENTS and (
            len(self.rows[at]) > 1 or bool(DATE.fullmatch(self._single(at + 1))))

    def _list(self, columns: list[str], cells: list[str], section: str = "") -> None:
        values: dict[str, str] = {}
        for column, cell in zip(columns, cells, strict=False):
            if column and cell:
                values.setdefault(column, cell)
        role = fold(values.pop("role", ""))
        if values.get("name"):
            line = " | ".join(c for c in cells if c)
            more = [ReadDetail(type=kind, label=key.capitalize(), value=values.pop(key), quote=line)
                    for key, kind in PERSONAL.items() if key in values]
            kin = role if section in KIN else ""
            self.listed.append(Someone(values, "" if kin else role, [line], more, kin=kin))
            self.lines.append(line)
            self.details += 1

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
            if "sex" in row and fold(row["sex"]) not in SEXES or "role" in row and not is_role(row["role"]):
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

    def _whose(self, owners: tuple[str, ...] = ()) -> Someone:
        return self.into.setdefault(owners, Someone())

    def _describe(self, name: str) -> bool:
        """Turn to someone of the list whose own details follow, as on a page with every relative opened."""
        main = self.found.get((), Someone())
        if not self.family or not main.name:
            return False
        done = [x[()] for x in self.described]
        who = next((x for x in reversed(self.listed) if fold(x.name) == fold(name)
                    and not any(x is y for y in done)), None)
        if who is None and fold(name) == fold(main.name):
            self.into = self.found
            return True
        if who is None:
            who = Someone({"name": name})
            self.listed.append(who)
        self.into = {(): who}
        self.described.append(self.into)
        return True

    def _keep(self, name: str, value: str) -> None:
        label = _label(name)
        if not label:
            return
        owners, key, original, words = label
        name = name.rstrip(":")
        line = f"{name}: {value}"
        self.lines.append(line)
        if not key:
            personal = words in PERSONAL
            shown = words.capitalize() if personal else name
            into = self._whose(owners).more if personal else self.more
            _add(into, ReadDetail(type=PERSONAL.get(words, "reference"), label=shown, value=value, quote=line))
            return
        self.details += 1
        if key == "name" and not owners and not original and self._describe(value):
            return
        who = self._whose(owners)
        who.lines.append(line)
        who.plain.append(ReadDetail(label=name, value=value, quote=line))
        if original:
            self.originals.append((who, key, value))
        else:
            who.values.setdefault(key, value)

    def _event(self, at: int) -> int:
        """Something that happened, with its date and place below each other beside or under one label."""
        cells = self.rows[at]
        name = cells[0].rstrip(":")
        kind = EVENTS.get(fold(name), "")
        if not kind:
            return 0
        parts, after = [c for c in cells[1:] if c], at + 1
        if not parts and (dated := re.fullmatch(r"(.+) (Estimated)", self._single(after))):
            parts, after = [dated[1], dated[2]], after + 1
        if any(_label(c) or fold(c) in EVENTS for c in parts):
            return 0
        if not parts and DATE.fullmatch(self._single(after)):
            parts, after = [self._single(after)], after + 1
        if parts and all(DATE.fullmatch(c) or fold(c) == "estimated" for c in parts):
            if fold(self._single(after)) == "estimated":
                parts.append("Estimated")
                after += 1
            place = self._single(after)
            if place and not self._starts(after) and not re.search(r"\d", place) and ("," in place
                                                                                    or self._starts(after + 1)):
                parts.append(place)
                after += 1
        date = next((c for c in parts if DATE.fullmatch(c)), "")
        guessed = any(fold(c) == "estimated" for c in parts)
        place = ", ".join(c for c in parts if c != date and fold(c) != "estimated")
        if not date and (not place or kind == "residence" or kind != "birth" and "," not in place):
            return 0
        self.section = ""
        line = f"{name}: {', '.join(dict.fromkeys(parts))}"
        self.lines.append(line)
        self.details += 1
        who = self._whose()
        if guessed and not date.lower().startswith("abt"):
            date = f"abt {date}"
        elif kind == "birth" and re.fullmatch(r"\d{4}", date):
            date = f"abt {date}"
        said = ReadDetail(type=kind if kind in DETAILS and (place or kind != "residence") else "other", label=name,
                          date=date, place=place, quote=line)
        if kind == "residence":  # where they lived at another time than that of the record
            _add(who.more, said)
            return after
        same = True
        for key, value in ((f"{kind}_date", date), (f"{kind}_place", place)):
            if value:
                same = who.values.setdefault(key, value) == value and same
        if not same:
            _add(who.more, said)
        who.values.setdefault("event", kind)
        return after

    def _unknown(self, at: int) -> int:
        """A label nobody told this program about, going by the labels it stands among."""
        cells, after = self.rows[at], at + 1
        if self.running and len(cells) == 2 and not cells[1] and self._single(after) and not self._starts(after):
            cells, after = [cells[0], self._single(after)], after + 1  # a cell that began with an empty line
        if len(cells) != 2 or not all(cells) or not re.fullmatch(r"[A-Z][\w'’ ()/&.-]{1,59}:?", cells[0]):
            return 0
        if not self.running and (at + 1 >= len(self.rows) or _label(self.rows[at + 1][0]) is None):
            return 0
        name = cells[0].rstrip(":")
        line = f"{name}: {cells[1]}"
        self.lines.append(line)
        _add(self._whose().more, ReadDetail(label=name, value=cells[1], quote=line))
        return after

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
        self.section = ""
        if not value:
            value = self._single(at + 1)
            if not value or self._known(at + 1):
                return after
            after += 1
        self._keep(name, value)
        return after

    def _listed(self, at: int) -> int:
        """Someone listed under a heading such as "Household": a name, their role, then perhaps sex, age and birthplace,
        in one row or each on a line of its own."""
        text = self._single(at)
        if section := is_section(text):
            self.section = self.family = section
            return at + 1
        if not self.family or self._known(at):
            return 0
        filled = [c for c in self.rows[at] if c]
        if len(filled) > 1:
            if not is_role(filled[1]) or _label(filled[0]) or not self.section and len(filled) < 3:
                return 0
            told, end = filled, at + 1
        else:
            if not text or is_role(text) or not is_role(self._single(at + 1)):
                return 0
            told, end = [text, self._single(at + 1)], at + 2
            if fold(self._single(end)) in SEXES:
                told.append(self._single(end))
                end += 1
            elif not self.section and not AGE.fullmatch(self._single(end)):
                return 0
            if AGE.fullmatch(self._single(end)):
                told.append(self._single(end))
                end += 1
                place = self._single(end)
                if (place and not re.search(r"\d", place) and not self._starts(end) and not is_role(place)
                        and not is_role(self._single(end + 1))):
                    told.append(place)
                    end += 1
        columns = ["name", "role"]
        for cell in told[2:]:
            column = ("sex" if fold(cell) in SEXES else "birth_year" if re.fullmatch(r"\d{4}", cell)
                      else "age" if AGE.fullmatch(cell) else "birth_place")
            columns.append(column if column not in columns else "")
        self._list(columns, told, self.section or self.family)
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
        into.plain += who.plain
        _add(into.more, *who.more)
        if owners[-1] in ("bride", "wife"):
            into.values.setdefault("sex", "F")
        if owners[-1] in ("groom", "husband"):
            into.values.setdefault("sex", "M")
        into.role = into.role or (path[-1] if path else "")
    return result


def _agrees(a: Someone, b: Someone) -> bool:
    """Whether a listed person can be the one already described: the same name, and no different age or sex."""
    ages = [fold(x.values.get("age", "")).removesuffix(" years") for x in (a, b)]
    return fold(a.name) == fold(b.name) and (not all(ages) or ages[0] == ages[1])


def _nameless(people: dict[tuple[str, ...], Someone]) -> None:
    """Keep what is said of a relative without a name, such as a father's birthplace, with whom they belong to."""
    for path, who in people.items():
        if path and not who.name:
            _add(people[()].more, *who.plain,
                 *(d.model_copy(update={"label": d.quote.split(":")[0]}) for d in who.more))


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

    for who in page.listed:
        if who.values.get("role"):  # said in their own details
            who.role = fold(who.values["role"])

    # Named in a table. The one described above is usually in it too.
    said = fold(main.values.get("role", ""))
    free = [x for x in order if x.name]
    members: list[Someone] = []
    for row in page.listed:
        known = next((x for x in free if _agrees(x, row) and (x is not main or not row.kin and (
            not said or not row.role or said == row.role))), None)
        if known:
            free = [x for x in free if x is not known]
            for key, value in row.values.items():
                known.values.setdefault(key, value)
            known.lines += row.lines
            _add(known.more, *row.more)
            known.role = row.role or known.role
            known.kin = row.kin or known.kin
        members.append(known or row)
    if not main.role and said:
        main.role = said
    head = next((x for x in members if x.role in HEADS), None) or (main if main.role in HEADS else None)
    household = head is not None or bool(said)
    subject = head or (None if household else main)
    if head and main not in members and main is not head:
        members.append(main)
    for who in members:
        if who.kin in ROLES:
            relate(who, ROLES[who.kin][0], main)
    for who in members:
        if subject and who is not subject and who.role in ROLES:
            relate(who, ROLES[who.role][0], subject)
        else:
            number(who)
    # The spouse of the head is probably the other parent of the children, but the record does not say so.
    if subject:
        roles = [(x, x.role or (x.kin if subject is main else "")) for x in members if x is not subject]
        partners = [x for x, role in roles if role in ("wife", "husband", "spouse")]
        for child, role in roles:
            if len(partners) == 1 and ROLES.get(role, ("",))[0] == "child_of":
                relate(partners[0], "parent_of", child, stated=False)
    # Whom the details of someone else on the page name, such as their father.
    for described in page.described:
        whose = _owned(described)
        whose[()] = next((x for x in order if x is described[()]), None) or next(
            (x for x in order if _agrees(x, described[()])), described[()])
        for path, who in sorted(whose.items(), key=lambda x: len(x[0])):
            if path and who.name and path[:-1] in whose and whose[path[:-1]].name:
                parent = whose[path[:-1]]
                others = [x for x in order if x is not parent and x is not whose[()]]
                whose[path] = next((x for x in others if _agrees(x, who)), who)
                relate(whose[path], ROLES[path[-1]][0], parent)
        _nameless(whose)
    _nameless(people)

    v = main.values
    everything = f"{text[:MAX_PASTE]}\n{page_title}"
    cited = CITED.search(everything)
    named = re.fullmatch(r"[^\"“]+, [\"“]([^\"“”]{4,150})[\"”]", page_title.strip())
    collection = v.get("collection") or (cited[1].strip() if cited else "") or page.heading[1] or (
        named[1] if named else "")
    kind = _kind(v.get("event_type", ""), page.heading[0], collection, v.get("event", ""))
    if _kind(collection) in ("obituary", "census"):
        kind = _kind(collection)
    elif kind == "other" and len(page.listed) > 1 and household:
        kind = "census"
    day = v.get("event_date", "") or v.get(f"{kind}_date", "")
    place = v.get("event_place", "") or v.get(f"{kind}_place", "")
    if kind in ("birth", "death"):
        if day:
            v.setdefault(f"{kind}_date", day)
        if place:
            v.setdefault(f"{kind}_place", place)
    if kind == "census" and place:
        v.setdefault("residence", place)
    for who in order:
        w = who.values
        if w.get("census_place"):
            w.setdefault("residence", w["census_place"])
        # What is not a field of a person is a detail of theirs, unless it is the date and place of the record itself.
        for what in ("census", "marriage", "burial", "baptism", "divorce", "immigration", "naturalization"):
            when, where = w.get(f"{what}_date", ""), w.get(f"{what}_place", "")
            if (when or where) and (when, where) != (day, place):
                quote = next((x for x in page.lines if (when or where).removeprefix("abt ") in x
                              and fold(x).startswith(("christening", what))), "")
                _add(who.more, ReadDetail(type=what if what in DETAILS else "residence", label=what.capitalize(),
                                          date=when, place=where, quote=quote))
        role = w.get("role", "")
        if role and fold(role) not in ROLES and fold(role) not in HEADS:
            _add(who.more, ReadDetail(label="Relationship to head", value=role,
                                      quote=next((x for x in page.lines if x.endswith(f": {role}")), "")))

    arks = [m[0].rstrip(":-") for m in ARK.finditer(f"{url}\n{everything}")]
    address = next((a for a in arks if "/1:1:" in a), "") or url.strip() or (arks[0] if arks else "")
    host = (urlsplit(address).hostname or "") if address else ""
    if host.endswith("familysearch.org") or not source and not host:
        source = "FamilySearch"
    source = source or host

    reading = Reading(
        transcription="\n".join([*([f"Collection: {collection}"] if collection else []), *page.lines]),
        record_type=kind, record_date=day, record_place=place,
        people=[_person(who, f"p{n + 1}") for n, who in enumerate(order) if who.name][:400],
        relations=[ReadRelation.model_validate({"a": f"p{a + 1}", "type": t, "b": f"p{b + 1}", "stated": stated,
                                                "quote": quote}) for a, t, b, stated, quote in relations][:1000],
        details=[d.model_copy(update={"about": about, "label": d.label[:300]})
                 for about, found in [*((f"p{n + 1}", who.more) for n, who in enumerate(order) if who.name),
                                      ("", page.more)] for d in found])
    name = full(*split_full(main.name))
    what = f"{kind[0].upper()}{kind[1:]} record" if kind != "other" else "Record"
    title = f"{what} of {name}" + (f", {collection}" if collection else "")
    return Draft(title[:200], source[:200], address[:1000], reading, page.details)
