"""Addresses name people, records, trees and prepared searches by their full ID, never by a row number.

Row numbers mean something in one database only, so they stay inside the app. ``in_path`` and ``in_query`` turn the
ID in an address into a row number, and ``with_ids`` puts the full ID beside each row number in an answer, so that
every page can link by it.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .db import PUBLIC_ID, Database

# Row numbers that answers mention, what each is a row of, and the name its full ID goes by.
MENTIONED = {"person_id": ("person", "personId"), "child_id": ("person", "childId"), "case": ("person", "caseId"),
             "artifact_id": ("artifact", "assetId")}


def _row_of(db: Database, table: str, full_id: str) -> int:
    found = db.value(f"SELECT id FROM {table} WHERE {PUBLIC_ID[table]} = ?", full_id) if full_id else None
    if found is None:
        raise HTTPException(404, "That no longer exists.")
    return int(found)


def in_path(table: str, name: str) -> Any:
    def find(request: Request) -> int:
        return _row_of(request.app.state.services.db, table, request.path_params[name])
    return Depends(find)


def in_query(table: str, name: str) -> Any:
    """The row an address asks about, or None when it names none."""
    def find(request: Request) -> int | None:
        given = request.query_params.get(name)
        return _row_of(request.app.state.services.db, table, given) if given else None
    return Depends(find)


PersonPath = Annotated[int, in_path("person", "pid")]
ArtifactPath = Annotated[int, in_path("artifact", "did")]
TreePath = Annotated[int, in_path("tree", "tid")]
PhotoPath = Annotated[int, in_path("photo", "uid")]
RequestPath = Annotated[int, in_path("request", "rid")]
PersonQuery = Annotated[int | None, in_query("person", "person_id")]
ArtifactQuery = Annotated[int | None, in_query("artifact", "did")]
TreeQuery = Annotated[int | None, in_query("tree", "tree_id")]
RequestQuery = Annotated[int | None, in_query("request", "request_id")]


def with_ids(db: Database, content: Any) -> Any:
    """A copy of an answer with the full ID beside each row number of a person or record."""
    known: dict[tuple[str, int], str] = {}

    def full_id(table: str, row: int) -> str:
        if (table, row) not in known:
            known[table, row] = db.value(f"SELECT {PUBLIC_ID[table]} FROM {table} WHERE id = ?", row) or ""
        return known[table, row]

    def walk(x: Any) -> Any:
        if isinstance(x, list | tuple):
            return [walk(y) for y in x]
        if not isinstance(x, dict):
            return x
        result = {k: walk(v) for k, v in x.items()}
        for key, (table, name) in MENTIONED.items():
            if type(x.get(key)) is int:
                result.setdefault(name, full_id(table, x[key]))
        if "asset_id" in x:
            result.setdefault("assetId", x["asset_id"])
        return result

    return walk(content)


def answers(db: Database) -> type[JSONResponse]:
    """The kind of response the app gives, which adds the full IDs."""
    class Answer(JSONResponse):
        def render(self, content: Any) -> bytes:
            return super().render(with_ids(db, content))
    return Answer
