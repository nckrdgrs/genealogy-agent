"""The national collections the agent searches by itself. The answers are cut down from real ones, with other names."""

from __future__ import annotations

from typing import Any

import httpx
from conftest import World

from genealogy_agent.connectors.nations import Europeana, OldBailey, PapersPast, SwedishBirths
from genealogy_agent.court import Wanted
from genealogy_agent.tree import Known


def someone(given: str, surname: str, born: int, died: int, place: str) -> Known:
    return Known(1, given, surname, "M", [(given, surname)], (born, born), True, (died, died), [place])


def site(answers: dict[str, Any], asked: list[httpx.URL] | None = None) -> httpx.MockTransport:
    """Answers by the end of the path."""
    def answer(request: httpx.Request) -> httpx.Response:
        if asked is not None:
            asked.append(request.url)
        return httpx.Response(200, json=next(v for k, v in answers.items() if request.url.path.endswith(k)))
    return httpx.MockTransport(answer)


def birth(number: str, child: str, father: str, parish: str, date: str = "1858-06-12") -> dict[str, Any]:
    return {"type": "BirthRecord", "id": number, "metadata": {
        "date": date, "childsName": child, "fathersName": father, "mothersName": "Nilsdotter, Anna", "parish": parish}}


BIRTHS = {"records": {"items": [
    birth("a", "Erik", "Holm, Sven", "Genarp"), birth("b", "Erik", "Svensson, Per", "Hyby"),
    birth("c", "Erik", "Persson, Olof", "Maglehem"), birth("d", "Karin", "Holm, Sven", "Maglehem"),
    birth("e", "Erik", "Persson, Sven", "Maglehem"), {"type": "BirthRecord", "id": "f", "metadata": {}}]}}


def test_swedish_births_are_found_by_the_fathers_first_name_as_well() -> None:
    asked: list[httpx.URL] = []
    c, erik = SwedishBirths(site(BIRTHS, asked)), someone("Erik", "Svensson", 1858, 1920, "Maglehem, Sweden")
    queries = c.plan(erik)
    assert [q.params["text"] for q in queries] == ["Erik sven", "Erik svensson"]
    leads = c.search(queries[0])
    assert [x.external_id for x in leads] == ["e", "a", "b"]  # the right parish first, and neither Olof's nor Karin
    assert asked[0].params["year_min"] == "1857" and asked[0].params["year_max"] == "1859"
    found = c.fetch(leads[0], erik)
    assert found and found.reading and [(p["given"], p["surname"]) for p in found.reading["people"]] == [
        ("Erik", ""), ("Sven", "Persson"), ("Anna", "Nilsdotter")]
    assert all(p["quote"] in found.text for p in found.reading["people"]) and len(found.reading["relations"]) == 2
    assert not c.plan(someone("Erik", "Svensson", 1858, 1920, "Akron, Ohio"))
    wanted = Wanted("birth", "father", "Sven", "Persson", 1825, 1830, "", "")
    assert c.follow(erik, wanted)[0].params["from"] == 1825


def test_a_swedish_birth_leads_to_a_question_about_the_parents(world: World) -> None:
    source = world.registry.connectors["swedish-births"]
    source.enabled_by_default = True
    source.http.transport = site({"records": {"items": [birth("e", "Erik", "Persson, Sven", "Maglehem")]}})
    child = world.person("Erik", "Svensson", "M", "12 Jun 1858", "Maglehem, Sweden", death="1920", root=True)
    world.run()
    assert world.db.value("SELECT status FROM artifact") == "read"
    assert world.db.value("SELECT outcome FROM comparison WHERE person_id = ?", child) == "match"


def test_papers_past_keeps_the_part_near_the_name() -> None:
    record = {"id": 7, "title": "DEATHS. (Colonist, 4 May 1893)",
              "landing_url": "https://paperspast.natlib.govt.nz/newspapers/TC18930504.2.9"}
    other = {"id": 8, "landing_url": "https://x.example"}
    text = ("deaths reed at his home in nelson on the 2nd of may amos reed son of the late john reed of wakefield "
            "aged 53 years")
    asked: list[httpx.URL] = []
    c = PapersPast(site({"records.json": {"search": {"results": [record, other]}},
                         "/7.json": {"record": {"fulltext": text}}}, asked))
    amos = someone("Amos", "Reed", 1840, 1893, "Nelson, New Zealand")
    [lead] = c.search(c.plan(amos)[0])
    found = c.fetch(lead, amos)
    assert found and "son of the late john reed" in found.text
    assert asked[0].params["and[year]"] == "[1893 TO 1894]" and not c.plan(someone("A", "Reed", 1840, 1893, "Ohio"))


def test_the_old_bailey_is_only_for_london() -> None:
    hit = {"_source": {"idkey": "t17890422-35", "title": "A TRIAL. 22nd April 1789.",
                       "text": "<p>Amos Reed sworn. I am a linen-draper, and live in Newgate-street. I saw the "
                               "prisoner take them on Tuesday the 24th of last month.</p>"}}
    c = OldBailey(site({"record": {"hits": {"hits": [hit]}}, "_single": {"hits": {"hits": [hit]}}}))
    amos = someone("Amos", "Reed", 1760, 1810, "London, England")
    [lead] = c.search(c.plan(amos)[0])
    found = c.fetch(lead, amos)
    assert found and "linen-draper" in found.text and lead.url.endswith("/record/t17890422-35")
    assert not c.plan(someone("Amos", "Reed", 1760, 1810, "Leeds, England"))


def test_europeana_gives_links_and_keeps_its_key_out_of_the_address() -> None:
    asked: list[httpx.URL] = []
    c = Europeana(site({"search.json": {"items": [{"id": "/699/item_A", "title": ["Portrait of Amos Reed"]},
                                                  {"id": "/699/item_B", "title": ["A boat"]}]}}, asked))
    c.secrets = {"api_key": "hidden"}
    leads = c.search(c.plan(someone("Amos", "Reed", 1800, 1870, "Berlin, Germany"))[0])
    assert [x.url for x in leads] == ["https://www.europeana.eu/item/699/item_A"] and not c.can_open()
    assert "hidden" not in str(asked[0])
