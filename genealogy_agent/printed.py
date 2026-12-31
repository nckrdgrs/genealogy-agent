"""The text of a web page that was printed to PDF, with the layout of its tables kept.

A PDF holds only pieces of text and where they sit. Pieces side by side become the cells of a row, and a cell that
ran onto a second line is put back together, so that a printed page reads the same as a copied one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

import pypdfium2 as pdfium

from .names import fold
from .pasted import DATE, EVENTS, MAX_PASTE, PasteError, is_role, is_section, starts_label

MOST_PAGES = 30
MOST_CHARACTERS = 20_000  # on one page
# What browsers print in the margins: the address and page number below, the time and title above.
FOOT = re.compile(r"(https?://\S+)?\s*(\d+\s*(/|of)\s*\d+)?")
HEAD = re.compile(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4},? \d{1,2}[:.]\d{2}.*")


@dataclass
class Printed:
    text: str
    title: str
    url: str


@dataclass
class _Cell:
    left: float
    right: float
    top: float  # measured downwards, unlike in the PDF itself
    bottom: float
    text: str

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def beside(self, other: _Cell) -> bool:
        """Whether the two share a line."""
        shared = min(self.bottom, other.bottom) - max(self.top, other.top)
        return shared > 0.6 * min(self.height, other.height)


def _cells(page: pdfium.PdfPage) -> list[_Cell]:
    """The characters on a page, joined into words and cells by the gaps between them."""
    words, tall = page.get_textpage(), page.get_height()
    count = min(words.count_chars(), MOST_CHARACTERS)
    text = words.get_text_range(0, count) if count else ""
    lines: list[list[_Cell]] = []
    for n in range(count):
        # Characters outside the basic plane take two places in the text, so then each is asked for by itself.
        char = text[n] if len(text) == count else words.get_text_range(n, 1)
        if not char.strip():
            continue
        left, bottom, right, top = words.get_charbox(n, loose=True)
        if top <= bottom:
            continue
        piece = _Cell(left, right, tall - top, tall - bottom, char)
        line = next((x for x in reversed(lines[-12:]) if x[-1].beside(piece)), None)
        if line is None:
            lines.append([piece])
        else:
            line.append(piece)
    cells = []
    for line in lines:
        line.sort(key=lambda c: c.left)
        joined = [line[0]]
        for piece in line[1:]:
            last = joined[-1]
            gap = (piece.left - last.right) / max(last.height, piece.height)
            if gap < 0.36:
                last.text += (" " if gap > 0.13 else "") + piece.text
                last.right = max(last.right, piece.right)
                last.top, last.bottom = min(last.top, piece.top), max(last.bottom, piece.bottom)
            else:
                joined.append(piece)
        cells += joined
    return cells


def _under(above: _Cell, cell: _Cell) -> bool:
    """Whether a cell starts right below another, no further off than the next line of the same text."""
    return abs(above.left - cell.left) < 2 and -2 < cell.top - above.bottom < 0.6 * cell.height


def _runs_on(above: _Cell, cell: _Cell, cells: list[_Cell]) -> bool:
    """Whether a cell is the next line of the one above it, going by the label it makes and by what is beside it."""
    if starts_label(f"{above.text} {cell.text}"):
        return True
    if starts_label(above.text) or starts_label(cell.text):
        return False
    both = _Cell(above.left, max(above.right, cell.right), above.top, cell.bottom, "")
    for c in sorted(cells, key=lambda c: c.top):  # a label can stand beside the middle of a long value
        if _under(both, c):
            both.bottom = c.bottom
    left = [c for c in cells if c.right < cell.left]
    mine, its = ({id(c) for c in left if c.beside(x)} for x in (cell, above))
    if any(c.beside(both) for c in left):
        return not (mine and its and not mine & its)
    # With nothing to the left, it is a second line only if its first word had no room on the first.
    word = len(cell.text.split()[0]) * 0.5 * cell.height
    room = [c.left - above.right for c in cells if c.left > above.right and c.beside(above)]
    return bool(room) and min(room) < word + 1.5 * cell.height


def _unwrap(cells: list[_Cell]) -> list[_Cell]:
    """Join the cells that ran onto more lines."""
    done: list[_Cell] = []
    for cell in sorted(cells, key=lambda c: c.top):
        near = [c for c in done if _under(c, cell)]
        if near and _runs_on(near[-1], cell, cells):
            above = near[-1]
            above.text += f" {cell.text}"
            above.right, above.bottom = max(above.right, cell.right), cell.bottom
        else:
            done.append(replace(cell))
    return done


def _lines(cells: list[_Cell]) -> list[str]:
    return [text for _, text in _placed(cells)]


def _placed(cells: list[_Cell]) -> list[tuple[float, str]]:
    """The rows of a page as text, each with how far down it is."""
    rows: list[list[_Cell]] = []
    for cell in sorted(cells, key=lambda c: c.top):
        row = next((r for r in reversed(rows[-8:]) if any(c.beside(cell) for c in r)), None)
        if row is None:
            rows.append([cell])
        else:
            row.append(cell)
    result = []
    columns: list[float] = []
    for row in rows:
        row.sort(key=lambda c: c.left)
        # A cell left empty must not shift the ones after it, so cells go under the heading they line up with.
        places = [min(range(len(columns)), key=lambda n: abs(columns[n] - c.left), default=-1) for c in row]
        places = [n if n >= 0 and abs(columns[n] - c.left) < 20 else -1 for n, c in zip(places, row, strict=True)]
        if len(row) > 1 and -1 not in places and len(set(places)) == len(places):
            line = [""] * len(columns)
            for place, cell in zip(places, row, strict=True):
                line[place] = cell.text
        else:
            line = [c.text for c in row]
            if len(row) > 2:
                columns = [c.left for c in row]
        result.append((min(c.top for c in row), "\t".join(line)))
    return result


@dataclass
class _Form:
    """Labels set flush right against the values beside them, as on a FamilySearch record."""

    edge: float  # where the labels end
    start: float  # where the values start
    left: float  # where the longest label starts


@dataclass
class _Entry:
    top: float
    label: str
    parts: list[str]


def _beside(cell: _Cell, cells: list[_Cell]) -> _Cell | None:
    """The nearest cell to the right on the same line, if it is close."""
    right = [c for c in cells if c.left >= cell.right and c.beside(cell)]
    near = min(right, key=lambda c: c.left, default=None)
    return near if near and near.left - cell.right < 2.5 * cell.height else None


def _forms(pages: list[list[_Cell]]) -> list[_Form]:
    groups: list[list[tuple[_Cell, _Cell]]] = []
    for cells in pages:
        for cell in cells:
            if value := _beside(cell, cells):
                group = next((g for g in groups if abs(g[0][0].right - cell.right) < 2
                              and abs(g[0][1].left - value.left) < 2), None)
                if group is None:
                    groups.append(group := [])
                group.append((cell, value))
    forms = []
    for group in groups:
        lefts = [label.left for label, _ in group]
        if sum(starts_label(label.text) for label, _ in group) >= 3 and max(lefts) - min(lefts) > 4:
            forms.append(_Form(group[0][0].right, group[0][1].left, min(lefts)))
    return forms


def _entries(form: _Form, cells: list[_Cell], used: set[int]) -> list[_Entry]:
    """The labels of a form on one page with all lines of their values. A value going on from the page before has none.

    Each line set apart from the one above it is a part of its own, as a place is below its date.
    """
    ends = [c for c in cells if abs(c.right - form.edge) < 2 and id(c) not in used]
    starts = sorted((c for c in cells if abs(c.left - form.start) < 2 and id(c) not in used), key=lambda c: c.top)
    labels: list[_Cell] = []
    for c in sorted(ends, key=lambda c: c.top):
        above = labels[-1] if labels else None
        # A label with a value starting right beside it is one of its own, unless the two lines make a known one.
        own = any(abs(v.top - c.top) < 0.3 * c.height for v in starts)
        if (above and c.top - above.bottom < 0.6 * c.height
                and (starts_label(f"{above.text} {c.text}") or not own and not starts_label(c.text))):
            above.text += f" {c.text}"
            above.left, above.bottom = min(above.left, c.left), c.bottom
        elif any(v.beside(c) for v in starts):
            labels.append(replace(c))
        else:
            continue
        used.add(id(c))
    entries = [_Entry(c.top, c.text, []) for c in labels]
    last: list[_Cell | None] = [None] * len(labels)
    first = min((c.top for c in cells), default=0)
    lead: _Cell | None = None
    for v in starts:
        at = max((n for n, c in enumerate(labels) if c.top < v.top + 0.6 * v.height), default=-1)
        above = last[at] if at >= 0 else lead
        if at < 0 and above is None and v.top > first + 2:
            continue  # not at the top of the page, so not the rest of a value
        if above and v.top - above.bottom > 1.3 * v.height:
            continue
        if above and any(c.right < form.start and c.left >= form.left - 1 and id(c) not in used and c.beside(v)
                         for c in cells):
            continue  # a row of something else that happens to line up
        if at < 0 and lead is None:
            entries.insert(0, _Entry(v.top, "", []))
        entry = entries[at + 1 if lead or at < 0 else at] if at >= 0 else entries[0]
        if (above and v.top - above.bottom < 0.6 * v.height and not DATE.fullmatch(entry.parts[-1])
                and fold(entry.parts[-1]) != "estimated"):
            entry.parts[-1] += f" {v.text}"
        else:
            entry.parts.append(v.text)
        used.add(id(v))
        line = v
        while (extra := _beside(line, cells)) and id(extra) not in used:
            entry.parts.append(extra.text)
            used.add(id(extra))
            line = extra
        if at < 0:
            lead = v
        else:
            last[at] = v
    return entries


def _paragraphs(cells: list[_Cell]) -> list[str]:
    """What stands in a narrow column beside a form, with its lines put back together."""
    done: list[_Cell] = []
    for c in sorted(cells, key=lambda c: (c.top, c.left)):
        above = next((x for x in reversed(done) if abs(x.left - c.left) < 8 and -2 < c.top - x.bottom < 0.5 * c.height),
                     None)
        if above and not starts_label(above.text) and not starts_label(c.text):
            above.text += f" {c.text}"
            above.left, above.right, above.bottom = min(above.left, c.left), max(above.right, c.right), c.bottom
        else:
            done.append(replace(c))
    # An address was cut wherever the column ended.
    return [re.sub(r"\(https?://[^()]*? : ", lambda m: "".join(m[0][:-3].split()) + " : ", c.text) for c in done]


def _sides(forms: list[_Form], cells: list[_Cell], used: set[int],
           before: list[_Cell]) -> tuple[list[_Cell], list[_Cell]]:
    """What stands to the left and to the right of the forms on a page, and is no part of the record's own column.

    ``before`` is what stood to the right on the page before, which may go on at the top of this one.
    """
    edge = min(f.left for f in forms)
    listed: list[_Cell] = []  # names in a list of relatives, which may start further left than the labels
    rest = sorted((c for c in cells if id(c) not in used), key=lambda c: c.top)
    for c in rest:
        if is_section(c.text) or any(is_role(x.text) and x.left > c.right and x.beside(c) for x in rest) or any(
                _under(x, c) for x in listed):
            listed.append(c)
    held = {id(c) for c in listed}
    left = [c for c in rest if c.right < edge and id(c) not in held]
    form = [c for c in cells if id(c) in used]
    right: list[_Cell] = []
    for c in rest:
        if id(c) in held or c.right < edge or any(x.beside(c) for x in listed):
            continue
        beside = [x for x in form if x.beside(c) or x.top < c.top < x.bottom]
        within = form and min(x.top for x in form) - 2 * c.height < c.top < max(x.bottom for x in form)
        clear = all(x.right < c.left for x in form if abs(x.top - c.top) < 60)
        onward = any(abs(x.left - c.left) < 2 and 0 <= c.top - x.bottom < 4 * c.height for x in right)
        past = c.left > min(f.start for f in forms)
        alone = not any(x.right < c.left and x.right >= edge and x.beside(c) for x in rest)
        onward = onward or any(abs(x.left - c.left) < 2 for x in before) and not any(
            x.top < c.top and id(x) not in {id(y) for y in right} for x in cells)
        if beside and all(x.right < c.left for x in beside) or within and clear and past or onward and alone:
            right.append(c)
    return left, right


def _with_forms(forms: list[_Form], pages: list[list[_Cell]]) -> list[str]:
    """The text of a page whose record is a form in the middle, with other columns beside it.

    The columns are read one after the other, so that a list of similar records does not cut through the record.
    """
    left, right = [], []
    main: list[_Entry | str] = []
    after: list[_Cell] = []
    for cells in pages:
        used: set[int] = set()
        found: list[tuple[float, _Entry | str]] = []
        for form in forms:
            found += [(e.top, e) for e in _entries(form, cells, used)]
        before, after = _sides(forms, cells, used, after)
        left += _paragraphs(before)
        right += _paragraphs(after)
        aside = {id(c) for c in before + after}
        found += _placed(_unwrap([c for c in cells if id(c) not in used and id(c) not in aside]))
        for _, item in sorted(found, key=lambda x: x[0]):
            if isinstance(item, _Entry) and not item.label and main and isinstance(main[-1], _Entry):
                parts = main[-1].parts
                if parts and parts[-1].endswith(",") and not DATE.fullmatch(item.parts[0]):
                    parts[-1] += f" {item.parts.pop(0)}"
                parts += item.parts
            else:
                main.append(item)
    lines = []
    for item in main:
        if isinstance(item, _Entry):
            event = fold(item.label) in EVENTS
            item = "\t".join([item.label, *item.parts]) if event else f"{item.label}\t{' '.join(item.parts)}"
        lines.append(item)
    return [*left, *lines, *right]


def _margin(cells: list[_Cell], pattern: re.Pattern[str], bottom: bool) -> tuple[list[_Cell], str]:
    """A page without what the browser printed above or below it, and what that was."""
    if not cells:
        return cells, ""
    outer = max(cells, key=lambda c: c.top) if bottom else min(cells, key=lambda c: c.top)
    line = sorted((c for c in cells if c is outer or c.beside(outer)), key=lambda c: c.left)
    text = " ".join(c.text for c in line)
    return ([c for c in cells if c not in line], text) if pattern.fullmatch(text) else (cells, "")


def read_print(data: bytes) -> Printed:
    url = ""
    try:
        with pdfium.PdfDocument(data) as pdf:
            title = pdf.get_metadata_value("Title").strip()
            pages = []
            for n in range(min(len(pdf), MOST_PAGES)):
                cells, foot = _margin(_cells(pdf[n]), FOOT, True)
                url = url or (foot.split()[0] if foot.startswith("http") else "")
                pages.append(_margin(cells, HEAD, False)[0])
        if forms := _forms(pages):
            lines = _with_forms(forms, pages)
        else:
            lines = [line for cells in pages for line in _lines(_unwrap(cells))]
    except pdfium.PdfiumError as exc:
        raise PasteError("This PDF is damaged or locked.") from exc
    text = "\n".join(lines)[:MAX_PASTE]
    if not text.strip():
        raise PasteError("This PDF holds a picture and no text. Print the record's page from your browser with "
                         "“Save as PDF”, or upload this file under Add a record.")
    return Printed(text, title, url)
