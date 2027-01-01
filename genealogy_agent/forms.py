"""What the pages send: the body of each request."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .pasted import MAX_PASTE
from .reading import RELATIONS, Reading
from .settings import OwnSource


class Password(BaseModel):
    password: str = Field(min_length=8, max_length=200)


class NewPassword(Password):
    current: str = Field(max_length=200)


class PersonIn(BaseModel):
    given: str = Field("", max_length=120)
    surname: str = Field("", max_length=120)
    sex: Literal["", "M", "F"] = ""
    living: Literal["yes", "no", "unknown"] = "unknown"
    birth_date: str = Field("", max_length=80)
    birth_place: str = Field("", max_length=200)
    death_date: str = Field("", max_length=80)
    death_place: str = Field("", max_length=200)


class PersonEdit(BaseModel):
    given: str | None = Field(None, max_length=120)
    surname: str | None = Field(None, max_length=120)
    sex: Literal["", "M", "F"] | None = None
    living: Literal["yes", "no", "unknown"] | None = None
    research_living: bool | None = None  # research them although they may be living
    notes: str | None = Field(None, max_length=20000)
    birth_date: str | None = Field(None, max_length=80)
    birth_place: str | None = Field(None, max_length=200)
    death_date: str | None = Field(None, max_length=80)
    death_place: str | None = Field(None, max_length=200)
    stated: dict[str, bool] = {}  # what they know of the life in general, from stated.KINDS, and whether it holds


class SkipIn(BaseModel):
    key: str = Field(max_length=60)


class FactIn(BaseModel):
    type: str
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    value: str = Field("", max_length=200)
    source: str = Field("", max_length=400)
    note: str = Field("", max_length=20000)


class ParentIn(PersonIn):
    role: Literal["father", "mother"]


class OtherParentIn(BaseModel):
    """A further parent, such as an adoptive one: someone here, or someone new."""

    role: Literal["father", "mother"]
    kind: Literal["", "adoptive", "foster", "step", "other"]
    person_id: int | None = None
    person: PersonIn | None = None


class ParentKind(BaseModel):
    kind: Literal["", "adoptive", "foster", "step", "other"]


class MergeIn(BaseModel):
    """The entry whose facts move to the person in the address."""

    person_id: int


class RelationIn(BaseModel):
    """What the person being added is to someone already here."""

    type: RELATIONS
    person_id: int


class NamedIn(BaseModel):
    """Someone a record names: a new person, or one already here."""

    person: PersonIn | None = None
    person_id: int | None = None
    relations: list[RelationIn] = Field([], max_length=50)


class RelativeIn(BaseModel):
    """Someone new, or already here, and what they are to people in the tree."""

    person: PersonIn | None = None
    person_id: int | None = None
    relations: list[RelationIn] = Field(min_length=1, max_length=50)


class TreeIn(BaseModel):
    name: str = Field("", max_length=120)
    person_id: int | None = None  # someone already here
    person: PersonIn | None = None  # or someone new
    activate: bool = True


class TreeEdit(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    root_id: int | None = None
    active: Literal[True] | None = None


class LinkIn(BaseModel):
    person_id: int


class Paused(BaseModel):
    paused: bool


class Approval(BaseModel):
    corrections: dict[str, str] = {}
    replace: bool = False
    only: Literal["", "father", "mother"] = ""  # to decide on one of two parents


class Denial(BaseModel):
    reason: str = Field("", max_length=1000)
    code: Literal["", "person", "relationship", "reading", "known"] = ""
    only: Literal["", "father", "mother"] = ""


class Private(BaseModel):
    private: bool


class Appeal(BaseModel):
    grounds: str = Field("", max_length=1000)


class SettleIn(BaseModel):
    """What you decided about a conflict: which side is right or wrong, the true value, or that all of it is fine."""

    action: Literal["right", "wrong", "enter", "half", "fine"]
    kind: str = Field("", max_length=20)  # with id, the side you chose
    id: int = 0
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    reason: str = Field("", max_length=1000)


class RecordUse(BaseModel):
    reading_id: int
    type: Literal["birth", "death"]


class DeductionIn(BaseModel):
    a: int
    type: str = Field(max_length=40)
    b: int
    accept: bool


class WaitingIn(BaseModel):
    """Decisions made from a list, or one at a time. Several at once can only be approved."""

    keys: list[str] = Field(min_length=1, max_length=1000)
    pages: list[Literal["cases", "conflicts", "deductions"]] = ["cases", "conflicts", "deductions"]  # where to look
    accept: bool = True
    reason: str = Field("", max_length=1000)


class CasesOpen(BaseModel):
    open: bool


class QuestionIn(BaseModel):
    action: Literal["accept", "reject", "close", "reopen"]
    answer: int = 0
    note: str = Field("", max_length=1000)


class FactEdit(BaseModel):
    """What to change about a fact. Leave out what stays."""

    set_aside: bool | None = None
    date: str | None = Field(None, max_length=80)
    place: str | None = Field(None, max_length=200)
    value: str | None = Field(None, max_length=200)
    source: str | None = Field(None, max_length=400)
    note: str | None = Field(None, max_length=20000)


class MarriageIn(BaseModel):
    """When and where someone married, and whom: someone here, or someone new."""

    person_id: int | None = None
    person: PersonIn | None = None
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)


class MarriageEdit(BaseModel):
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    source: str | None = Field(None, max_length=400)
    note: str | None = Field(None, max_length=20000)


class NameIn(BaseModel):
    """Another name someone went by."""

    given: str = Field("", max_length=120)
    surname: str = Field("", max_length=120)
    kind: Literal["married", "nickname", "other"] = "other"


class Typed(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)
    reading: Reading
    request_id: int | None = None  # the prepared search this finishes
    person_id: int | None = None  # who it was found for


class Found(BaseModel):
    """What a stored artifact turned out to be. Without a reading, it only says who and what it was found for."""

    title: str = Field("", max_length=200)
    source: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)
    reading: Reading | None = None
    request_id: int | None = None
    person_id: int | None = None


class Pasted(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PASTE)
    url: str = Field("", max_length=2000)
    title: str = Field("", max_length=500)
    source: str = Field("", max_length=200)


class PageLink(BaseModel):
    url: str = Field(max_length=2000, pattern=r"^https?://\S+$")
    person_id: int | None = None
    request_id: int | None = None


class Address(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field("", max_length=200)


class CensusPage(BaseModel):
    state: str = Field(max_length=40)
    district: str = Field(max_length=20)
    sheet: str = Field(max_length=10)


class Closed(BaseModel):
    status: Literal["open", "done", "nothing"]


class LimitsIn(BaseModel):
    per_day: int = Field(0, ge=0, le=100_000)
    work_from: int | None = Field(None, ge=0, le=23)
    work_to: int | None = Field(None, ge=1, le=24)
    who: Literal["everyone", "branch", "person"] = "everyone"
    who_id: int = 0


class SourceIn(BaseModel):
    enabled: bool | None = None
    # Allow a use the source's own rules bar.
    override_ai: bool | None = None
    override_programs: bool | None = None
    account: bool | None = None
    limits: LimitsIn | None = None
    credentials: dict[str, str] = {}


class SwitchIn(BaseModel):
    on: list[str] = Field([], max_length=500)
    off: list[str] = Field([], max_length=500)
    why: str = Field("", max_length=80)


class OrderIn(BaseModel):
    ids: list[str] = Field([], max_length=500)
    by: Literal["track record", "mine"]


class OwnSourceIn(OwnSource):
    id: str = ""


class SettingsIn(BaseModel):
    settings: dict[str, Any]
    keys: dict[str, str] = {}


class ModelIn(BaseModel):
    """Enables a model on an endpoint, changes how it is used, or turns it off."""

    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    price_in: float | None = None
    price_out: float | None = None
    max_tokens: int | None = None


class OcrIn(BaseModel):
    on: bool | None = None
    model: str | None = Field(None, max_length=300)
    accept: bool = False
