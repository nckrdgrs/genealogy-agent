"""Models that read only text are not sent images, and work that needs eyes goes elsewhere or waits."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from conftest import World, certificate
from test_ocr import picture

from genealogy_agent import llm
from genealogy_agent.agent import Agent
from genealogy_agent.llm import ModelClient, ModelError, NoPictures
from genealogy_agent.settings import Endpoint, Settings

# What Ollama passes on from llama.cpp when an image reaches a model that was loaded without its vision part.
REFUSAL = {"error": {"message": "image input is not supported - hint: if this is unexpected, you may need to provide "
                                "the mmproj", "type": "api_error", "param": None, "code": None}}


def ollama(world: World, monkeypatch: pytest.MonkeyPatch, show: Callable[[], httpx.Response],
           **more: Any) -> tuple[ModelClient, list[str]]:
    """A model client in front of an Ollama that refuses every image."""
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/api/show":
            return show()
        if b"image_url" in request.content:
            return httpx.Response(500, json=REFUSAL)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})

    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **k: real(**k, transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(llm.httpx, "post", lambda url, **k: real(transport=httpx.MockTransport(answer)).post(url, **k))
    home = Endpoint(id="home", name="Ollama", base_url="http://home:11434/v1", **{"hosted": False, **more},
                    models=[{"name": "words", "price_in": 1}])
    world.settings.save(Settings(endpoints=[home], reading_endpoint="home/words", reasoning_endpoint="home/words"))
    return ModelClient(world.db, world.settings, world.secrets), asked


def test_a_text_only_model_is_never_sent_an_image(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client, asked = ollama(world, monkeypatch, lambda: httpx.Response(200, json={"capabilities": ["completion"]}))
    for _ in range(2):
        with pytest.raises(NoPictures, match="words on Ollama does not accept images"):
            client.ask("read", "", "Read this.", [b"x"])
    assert asked == ["/api/show"]  # asked once, and remembered
    assert client.ask("read", "", "Read this.") == {"ok": True}


@pytest.mark.parametrize("show", [
    httpx.Response(200, json={"capabilities": ["completion", "vision"]}), httpx.Response(404, text="Not found"),
    httpx.Response(200, json=[]), httpx.Response(200, json={}), httpx.Response(200, text="hello")])
def test_a_refusal_is_understood_and_remembered(world: World, monkeypatch: pytest.MonkeyPatch,
                                                show: httpx.Response) -> None:
    client, asked = ollama(world, monkeypatch, lambda: show)
    with pytest.raises(NoPictures, match="mmproj") as caught:
        client.ask("read", "", "Read this.", [b"x"])
    assert not caught.value.temporary  # so the model does not rest, and its other work goes on
    with pytest.raises(NoPictures):
        client.transcribe("", b"x", endpoint_id="home/words")
    assert asked == ["/api/show", "/v1/chat/completions"]
    client.forget()
    with pytest.raises(NoPictures):
        client.ask("read", "", "Read this.", [b"x"])
    assert len(asked) == 4


def test_a_hosted_service_is_not_asked_the_way_ollama_is(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client, asked = ollama(world, monkeypatch, lambda: httpx.Response(500), hosted=True)
    with pytest.raises(NoPictures):
        client.ask("read", "", "Read this.", [b"x"])
    assert asked == ["/v1/chat/completions"]


def test_other_errors_are_still_the_servers_trouble(world: World) -> None:
    e = Endpoint(id="m", name="M", base_url="http://m/v1", models=[{"name": "a"}])
    chosen = e.choose(e.models[0])
    assert llm._explain(500, "out of memory", chosen, pictures=True).temporary
    assert not isinstance(llm._explain(500, "image input is not supported", chosen), NoPictures)


def scan(world: World) -> int:
    world.model.readings.append(certificate()[1])
    with world.db.change("you", "artifact", "Uploaded") as c:
        return world.library.add(c, picture(3), "A scan")[0]


def jobs(world: World, monkeypatch: pytest.MonkeyPatch, **more: str) -> list[str]:
    """Two models, and a list of which one was asked to read."""
    world.settings.save(Settings(
        endpoints=[Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "main"}, {"name": "spare"}])],
        reading_endpoint="m/main", reasoning_endpoint="m/main", **more))
    asked, ask = [], world.model.ask

    def noted(purpose: str, *args: Any, endpoint_id: str = "", **kept: Any) -> dict[str, Any]:
        if purpose == "read":
            asked.append(endpoint_id)
        return ask(purpose, *args, endpoint_id=endpoint_id, **kept)

    monkeypatch.setattr(world.model, "ask", noted)
    return asked


def test_scans_wait_while_typed_records_are_read(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = jobs(world, monkeypatch)
    world.model.blind = {"m/main"}
    doc = scan(world)
    world.model.readings.clear()
    typed = world.record(*certificate())
    world.run()
    rows = {r["id"]: r for r in world.db.all("SELECT * FROM artifact")}
    assert (rows[typed]["status"], rows[doc]["status"], rows[doc]["attempts"]) == ("read", "new", 0)
    assert "does not accept images" in world.agent.blockers["reading"] and set(asked) == {"m/main"}
    world.model.readings.append(certificate()[1])
    world.agent.retry_model()  # the settings changed, so it is found out afresh
    world.run()
    assert world.db.value("SELECT status FROM artifact WHERE id = ?", doc) == "read"
    assert "reading" not in world.agent.blockers


def test_scans_go_to_a_backup_that_accepts_images(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = jobs(world, monkeypatch, reading_backup="m/spare")
    world.model.blind = {"m/main"}
    scan(world)
    world.run()
    assert set(asked) == {"m/spare"} and not world.agent.blockers


def test_a_refusal_midway_hands_the_scan_to_the_backup(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = jobs(world, monkeypatch, reading_backup="m/spare")
    ask = world.model.ask

    def refusing(*args: Any, endpoint_id: str = "", **kept: Any) -> dict[str, Any]:
        if endpoint_id == "m/main":
            asked.append(endpoint_id)
            world.model.blind.add(endpoint_id)
            world.model.check("read", endpoint_id=endpoint_id, pictures=True)
        return ask(*args, endpoint_id=endpoint_id, **kept)

    monkeypatch.setattr(world.model, "ask", refusing)
    doc = scan(world)
    world.run()
    assert asked[0] == "m/main" and set(asked[1:]) == {"m/spare"}
    assert world.db.value("SELECT status FROM artifact WHERE id = ?", doc) == "read"


def test_scans_given_up_over_this_are_read_after_all(world: World) -> None:
    doc, other = scan(world), world.record(*certificate())
    said = f"It failed 4 times while other work succeeded. {ModelError(str(REFUSAL))}"
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET status = 'failed', attempts = 4, error = ? WHERE id = ?", (said, doc))
        conn.execute("UPDATE artifact SET status = 'failed', error = 'Nonsense.' WHERE id = ?", (other,))
    Agent(world.db, world.settings, world.library, world.registry, world.model)
    assert [r["status"] for r in world.db.all("SELECT status FROM artifact ORDER BY id")] == ["new", "failed"]
