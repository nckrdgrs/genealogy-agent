"""Town directories and published histories from the Library of Congress."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from genealogy_agent import fitting
from genealogy_agent.connectors.base import Lead, SourceError
from genealogy_agent.connectors.library import Directories, FamilyHistories
from genealogy_agent.tree import Known

AMOS = Known(1, "Amos", "Reed", "M", [("Amos", "Reed")], (1870, 1870), True, (1931, 1931),
             ["Millbrook, Penfold County, Ohio", "Ohio", "Leeds, England"])
TEXT = "https://tile.loc.gov/storage-services/public/books/one/one.text.json"


def book(number: str = "101", title: str = "Millbrook city directory", places: tuple[str, ...] = ("millbrook", "ohio"),
         text: str = TEXT, date: str = "1899") -> dict[str, Any]:
    return {"title": title, "date": date, "url": f"https://www.loc.gov/item/{number}/", "location": list(places),
            "resources": [{"fulltext_derivative": text}]}


def site(answer: Any, asked: list[httpx.URL] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if asked is not None:
            asked.append(request.url)
        return httpx.Response(200, content=json.dumps(answer))
    return httpx.MockTransport(handle)


def test_directories_cover_the_working_years_in_each_town() -> None:
    books, phones = Directories().plan(AMOS)  # neither a state alone nor a town abroad
    assert books.description == "Directories of Millbrook, Ohio, 1886–1931" and phones.params["from"] == 1900
    assert not Directories().plan(replace(AMOS, death=(1880, 1880))) and not Directories().plan(replace(
        AMOS, birth=(None, None)))
    assert len(Directories().plan(replace(AMOS, death=(1895, 1895)))) == 1  # no telephone books yet
    assert not fitting.fits(Directories(), replace(AMOS, places=["Leeds, England"], death_place="Leeds, England"))


def test_only_directories_of_the_town_are_opened() -> None:
    asked: list[httpx.URL] = []
    source = Directories(site({"results": [
        book(), book("102", "Directory of poultry breeders", ()), book("103", "Millbrook directory", ("vermont",)),
        book("104", text="https://elsewhere.example/one.json"), book("105", text="")]}, asked))
    leads = source.search(source.plan(AMOS)[0])
    assert [(x.external_id, x.title) for x in leads] == [("101", "Millbrook city directory (1899)")]
    assert asked[0].params["dates"] == "1886/1931" and "/search" not in asked[0].path  # its robots.txt bars that


def test_the_pages_that_name_the_person_are_kept() -> None:
    listed = "Reed Amos, cooper, h {} Mill st.\nReed Bridget, widow of Daniel, h 9 Elm\nReeves John, clerk, h 2 Oak"
    pages = {str(n): {"fulltext": listed.format(n) if n > 3 else "Advertisements"} for n in range(1, 10)}
    lead = Lead("101", "Millbrook city directory (1899)", "https://www.loc.gov/item/101/", "", {"text": TEXT})
    found = Directories(site(pages)).fetch(lead, AMOS)
    assert found and "Image 4 of the scan\nReed Amos, cooper" in found.text and "Image 8" not in found.text
    assert found.note == "The name is on 2 more pages of this book."
    with pytest.raises(SourceError, match="not named"):
        Directories(site({"1": {"fulltext": "Nobody we know"}})).fetch(lead, AMOS)


def test_histories_are_no_older_than_the_person() -> None:
    asked: list[httpx.URL] = []
    source = FamilyHistories(site({"results": [book(title="Reed genealogy")]}, asked))
    family, town = source.plan(AMOS)
    assert town.description == "Published histories of Millbrook, Ohio" and source.kind == "clue"
    assert [x.title for x in source.search(family)] == ["Reed genealogy (1899)"]
    assert asked[0].params["dates"].startswith("1870/")
