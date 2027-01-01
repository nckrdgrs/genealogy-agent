"""Comparing names as records actually write them."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Everyday short forms in US records. Each group is one name for matching.
_GROUPS = """
abigail abby nabby gail|abraham abram abe|albert al bert|alexander alex alec sandy|alfred alf fred
andrew andy drew|ann anna anne annie nancy hannah|anthony tony|augusta gussie|augustus gus august
barbara babs barbie|benjamin ben benny|bridget biddy delia bridie|caroline carrie lena
catherine katherine kathryn catharine cathryn kate katie kitty cathy kathy|charles chas charlie chuck
charlotte lottie|christopher chris kit|clarence clare|cornelius neil con|daniel dan danl danny
david dave davey|deborah debby|dorothy dot dolly dora|edward ed eddie ned ted teddy edw
eleanor elinor nell nellie ellen helen lena|elizabeth eliza liz lizzie beth betsy betty bess bessie libby elisabeth
emily emma em|ernest ernie|eugene gene|florence flo flora|frances fanny fannie|francis frank fran
franklin frank|frederick fred freddie fredk|geoffrey jeffrey jeff|george geo georgie|gertrude gertie trudy
harold hal harry|harriet hattie|henry harry hank hy|herbert herb bert|isaac ike|isabella isabel bella belle
jacob jake|james jas jim jimmy jamie|jane jennie jenny janet jean|jeremiah jeremy jerry|jessica jessie
john jno jack johnny jon|jonathan jon|joseph jos joe joey|josephine josie jo|joshua josh|judith judy
julia julie|lawrence laurence larry|leonard leo len|lewis louis lou|lillian lily lillie|louisa louise lou
lucy lucille lucinda|margaret maggie meg peggy marge margie greta daisy|martha mattie patty
mary marie maria molly mollie polly mamie mae may|matilda tilly mattie|matthew matt mathew|michael mike mick
mildred millie|minerva minnie|nathaniel nathan nat nate|nicholas nick|patricia pat patty tricia
patrick pat paddy|peter pete|philip phil phillip|priscilla cilla|rebecca becky|richard dick rich rick
robert rob bob bert bobby robt|ronald ron|rose rosa rosie rosemary|rosemary rosie|samuel sam saml|sarah sally sadie sara
simon si|solomon sol|sophia sophie|stephen steven steve|susan susanna susannah sue susie|theodore ted theo teddy
theresa teresa terry tess|thomas thos tom tommy|timothy tim|victoria vicky|vincent vince|virginia ginny
walter walt wat|william wm will bill billy willie|winifred winnie|zachariah zach
"""
_NICK: dict[str, set[int]] = {}
for _i, _group in enumerate(re.split(r"[|\n]", _GROUPS)):
    for _word in _group.split():
        _NICK.setdefault(_word, set()).add(_i)

_TITLES = {"mr", "mrs", "miss", "ms", "dr", "rev", "hon", "sir", "capt", "col", "sgt", "pvt", "jr", "sr",
           "ii", "iii", "iv", "junior", "senior", "the", "late", "judge", "mayor", "senator", "president"}


@lru_cache(65536)
def fold(text: str) -> str:
    """Lower case, no accents or punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"['’`]", "", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def first_name(given: str) -> str:
    """The first of someone's first names, for a key. One in another alphabet, of which folding leaves nothing, is
    kept as written."""
    return next(iter((fold(given) or given.casefold()).split()), "")


def words(text: str) -> list[str]:
    return [w for w in fold(text).split() if w not in _TITLES]


def split_full(name: str) -> tuple[str, str]:
    """Split "Given Surname", also accepting "Surname, Given"."""
    if "," in name:
        last, rest = name.split(",", 1)
        if words(rest):
            return rest.strip(), last.strip()
    parts = [p for p in name.split() if fold(p) not in _TITLES]
    if len(parts) < 2:
        return " ".join(parts), ""
    start = len(parts) - 1
    while start > 1 and fold(parts[start - 1]) in {"van", "von", "de", "der", "den", "la", "le", "di", "del"}:
        start -= 1
    return " ".join(parts[:start]), " ".join(parts[start:])


def soundex(name: str) -> str:
    word = "".join(c for c in fold(name).upper() if c.isalpha())
    if not word:
        return ""
    codes = {**dict.fromkeys("BFPV", "1"), **dict.fromkeys("CGJKQSXZ", "2"), **dict.fromkeys("DT", "3"),
             "L": "4", **dict.fromkeys("MN", "5"), "R": "6"}
    digits, previous = [], codes.get(word[0], "")
    for char in word[1:]:
        if char in "HW":
            continue
        code = codes.get(char, "")
        if code and code != previous:
            digits.append(code)
        previous = code
    return (word[0] + "".join(digits) + "000")[:4]


def _edit_distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


@lru_cache(65536)
def same_surname(a: str, b: str) -> bool:
    x, y = fold(a).replace(" ", ""), fold(b).replace(" ", "")
    if not x or not y:
        return False
    if x == y:
        return True
    distance = _edit_distance(x, y)
    if min(len(x), len(y)) < 5:
        return distance <= 1 and soundex(x) == soundex(y) and len(x) != len(y)
    return distance <= 1 or (distance <= 2 and soundex(x) == soundex(y))


def _same_word(a: str, b: str) -> bool:
    if a == b or ((len(a) == 1 or len(b) == 1) and a[0] == b[0]):
        return True
    if _NICK.get(a, set()) & _NICK.get(b, set()):
        return True
    distance = _edit_distance(a, b)
    if min(len(a), len(b)) >= 7 and soundex(a)[1:] == soundex(b)[1:]:
        return distance <= 2  # Catherine and Katharine
    return min(len(a), len(b)) >= 5 and distance <= 1


@lru_cache(65536)
def same_given(a: str, b: str) -> bool:
    """First names agree, allowing initials, short forms and one slip.

    A person recorded by their middle name matches too, but two different first
    names with different middle names do not.
    """
    x, y = words(a), words(b)
    if not x or not y:
        return False
    if _same_word(x[0], y[0]):
        # "John F" and "John P" are different people when both middles are given.
        return not (len(x) > 1 and len(y) > 1 and not _same_word(x[1], y[1]))
    # One side may give only the middle name the other lists second.
    by_middle_name = len(y) == 1 and any(len(w) > 1 and _same_word(w, y[0]) for w in x[1:])
    return by_middle_name or (len(x) == 1 and any(len(w) > 1 and _same_word(w, x[0]) for w in y[1:]))


def same_name(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """Compatible names. A missing part neither agrees nor disagrees, but one part must agree."""
    given_known, sur_known = bool(words(a[0]) and words(b[0])), bool(fold(a[1]) and fold(b[1]))
    if not given_known and not sur_known:
        return False
    return (not given_known or same_given(a[0], b[0])) and (not sur_known or same_surname(a[1], b[1]))


def full(given: str, surname: str) -> str:
    return f"{given} {surname}".strip() or "Unknown"


def search_forms(given: str, surname: str) -> list[str]:
    """Ways to search for a name, most specific first."""
    parts = given.split()
    if not parts or not surname:
        return []
    forms = [f"{given} {surname}", f"{parts[0]} {surname}"]
    if len(parts) > 1:
        forms.append(f"{parts[0]} {parts[1][0]}. {surname}")
    once: dict[str, str] = {}
    for form in forms:
        once.setdefault(fold(form), form)
    return list(once.values())
