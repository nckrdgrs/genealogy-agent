"""The text of a web page that was printed to PDF, with the layout of its tables kept.

A PDF holds only pieces of text and where they sit. Pieces side by side become the cells of a row, and a cell that
ran onto a second line is put back together, so that a printed page reads the same as a copied one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

import pypdfium2 as pdfium

from .pasted import MAX_PASTE, PasteError, starts_label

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
    rows: list[list[_Cell]] = []
    for cell in sorted(cells, key=lambda c: c.top):
        row = next((r for r in reversed(rows[-8:]) if any(c.beside(cell) for c in r)), None)
        if row is None:
            rows.append([cell])
        else:
            row.append(cell)
    result, columns = [], []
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
        result.append("\t".join(line))
    return result


def read_print(data: bytes) -> Printed:
    lines: list[str] = []
    url = ""
    try:
        with pdfium.PdfDocument(data) as pdf:
            title = pdf.get_metadata_value("Title").strip()
            for n in range(min(len(pdf), MOST_PAGES)):
                found = _lines(_unwrap(_cells(pdf[n])))
                if found and FOOT.fullmatch(foot := found[-1].replace("\t", " ").strip()):
                    url = url or foot.split()[0] if foot.startswith("http") else url
                    found.pop()
                if found and HEAD.fullmatch(found[0].replace("\t", " ")):
                    found.pop(0)
                lines += found
    except pdfium.PdfiumError as exc:
        raise PasteError("This PDF is damaged or locked.") from exc
    text = "\n".join(lines)[:MAX_PASTE]
    if not text.strip():
        raise PasteError("This PDF holds a picture and no text. Print the record's page from your browser with "
                         "“Save as PDF”, or upload this file under Add artifacts.")
    return Printed(text, title, url)
