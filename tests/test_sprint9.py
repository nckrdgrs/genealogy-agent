"""Sprint 9 validation fixes.

Daemon service commands (Linux/systemd only, systemctl mocked),
seed refusal before prompting, privacy.include_living flag
(default True; False restores Sprint 8 guardrails), claims
listing.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from genealogy_agent import cli as cli_module
from genealogy_agent.cli import app
from genealogy_agent.config import AppConfig
from genealogy_agent.runner import service as service_module
from genealogy_agent.runner.reports import family_report_markdown
from genealogy_agent.tree.schemas import ClaimCreate, PersonCreate
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui.app import create_app

runner = CliRunner()


def _write_config(tmp_path: Path, *, include_living: bool = True) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n"
        "privacy:\n"
        f"  include_living: {str(include_living).lower()}\n",
        encoding="utf-8",
    )
    return config


def _seed_living_tree(tmp_path: Path) -> tuple[TreeStore, str, str]:
    store = TreeStore(tmp_path / "data", auto_sync=False)
    living = store.create_person(
        PersonCreate(
            given_names="Living", surname="Relative", status="living"
        )
    )
    claim = store.add_claim(
        ClaimCreate(
            subject_id=living.id, claim_type="birth",
            date_raw="1990", place_raw="Millbrook",
            status="approved", confidence=90,
        )
    )
    return store, living.id, claim.id


# -- daemon service (mocked systemctl) -------------------------------------


class _FakeSystemctl:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.enabled = False
        self.active = False

    def __call__(self, argv: list[str], **_kwargs: Any) -> Any:
        self.calls.append(argv)
        out = ""
        if argv[2] == "enable":
            self.enabled = True
        elif argv[2] == "disable":
            self.enabled = False
            if "--now" in argv:
                self.active = False
        elif argv[2] == "is-enabled":
            out = "enabled" if self.enabled else "disabled"
        elif argv[2] == "is-active":
            out = "active" if self.active else "inactive"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")


def test_daemon_service_lifecycle_mocked(tmp_path: Path) -> None:
    fake = _FakeSystemctl()
    config = tmp_path / "config.yaml"
    config.write_text("tree: {}\n", encoding="utf-8")

    path = service_module.install_daemon_service(
        config_path=config, home=tmp_path, system="Linux",
        run=fake, executable="/usr/bin/python3",
    )
    assert path == (
        tmp_path / ".config" / "systemd" / "user" / "genealogy-agent.service"
    )
    unit = path.read_text(encoding="utf-8")
    assert "ExecStart=" in unit and "daemon" in unit and "run" in unit
    assert str(config) in unit
    assert "WantedBy=default.target" in unit
    # Install does not enable or start.
    assert ["systemctl", "--user", "daemon-reload"] in fake.calls
    assert not any(c[2] == "enable" for c in fake.calls)

    # Idempotent install.
    service_module.install_daemon_service(
        config_path=config, home=tmp_path, system="Linux",
        run=fake, executable="/usr/bin/python3",
    )

    service_module.enable_daemon_service(
        home=tmp_path, system="Linux", run=fake
    )
    status = service_module.daemon_service_status(
        home=tmp_path, system="Linux", run=fake
    )
    assert status.installed and status.enabled and not status.active

    service_module.disable_daemon_service(
        home=tmp_path, system="Linux", run=fake
    )
    status = service_module.daemon_service_status(
        home=tmp_path, system="Linux", run=fake
    )
    assert status.installed and not status.enabled

    service_module.uninstall_daemon_service(
        home=tmp_path, system="Linux", run=fake
    )
    assert not path.exists()
    # Idempotent uninstall.
    service_module.uninstall_daemon_service(
        home=tmp_path, system="Linux", run=fake
    )


def test_daemon_service_enable_requires_install(tmp_path: Path) -> None:
    fake = _FakeSystemctl()
    with pytest.raises(service_module.ServiceError, match="not installed"):
        service_module.enable_daemon_service(
            home=tmp_path, system="Linux", run=fake
        )
    assert fake.calls == []


@pytest.mark.parametrize("system", ["Windows", "Darwin"])
def test_daemon_service_unsupported_platform(
    tmp_path: Path, system: str
) -> None:
    fake = _FakeSystemctl()
    for action in (
        lambda: service_module.install_daemon_service(
            config_path=None, home=tmp_path, system=system, run=fake
        ),
        lambda: service_module.enable_daemon_service(
            home=tmp_path, system=system, run=fake
        ),
        lambda: service_module.disable_daemon_service(
            home=tmp_path, system=system, run=fake
        ),
        lambda: service_module.uninstall_daemon_service(
            home=tmp_path, system=system, run=fake
        ),
    ):
        with pytest.raises(
            service_module.UnsupportedPlatformError, match="Linux/systemd-only"
        ):
            action()
    assert fake.calls == []
    status = service_module.daemon_service_status(
        home=tmp_path, system=system, run=fake
    )
    assert not status.installed and status.enabled is None


def test_daemon_service_cli_unsupported_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(tmp_path)

    def _boom(**_kwargs: Any) -> Path:
        raise service_module.UnsupportedPlatformError(
            "daemon service management is Linux/systemd-only; this is Windows."
        )

    monkeypatch.setattr(cli_module, "install_daemon_service", _boom)
    result = runner.invoke(
        app, ["--config", str(config), "daemon", "install"]
    )
    assert result.exit_code == 1
    assert "Linux/systemd-only" in result.output


# -- seed refusal ------------------------------------------------------------


SEED_JSON = {
    "root_key": "root",
    "persons": [
        {"key": "root", "given_names": "Ada", "surname": "Hawthorne"}
    ],
}


def test_cli_seed_refuses_second_seed_both_modes(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(SEED_JSON), encoding="utf-8")
    first = runner.invoke(
        app, ["--config", str(config), "seed", "--file", str(seed_path)]
    )
    assert first.exit_code == 0, first.output

    second_file = runner.invoke(
        app, ["--config", str(config), "seed", "--file", str(seed_path)]
    )
    assert second_file.exit_code == 1
    assert "Seed refused" in second_file.output
    assert "already" in second_file.output

    # Interactive must refuse BEFORE prompting (the Sprint 9 bug:
    # refusal arrived only after every question was answered).
    second_interactive = runner.invoke(
        app, ["--config", str(config), "seed", "--interactive"], input=""
    )
    assert second_interactive.exit_code == 1
    assert "Seed refused" in second_interactive.output
    assert "Given names" not in second_interactive.output

    store = TreeStore(tmp_path / "data", auto_sync=False)
    assert store.stats()["persons"] == 1


# -- include_living flag ------------------------------------------------------


def test_include_living_config_default_and_strictness() -> None:
    assert AppConfig().privacy.include_living is True
    assert AppConfig.model_validate(
        {"privacy": {"include_living": False}}
    ).privacy.include_living is False
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppConfig.model_validate({"privacy": {"include_living": "banana"}})


def test_include_living_true_person_search_claims_export(
    tmp_path: Path,
) -> None:
    _store, living_id, claim_id = _seed_living_tree(tmp_path)
    config = _write_config(tmp_path, include_living=True)

    person = runner.invoke(
        app, ["--config", str(config), "person", living_id]
    )
    assert person.exit_code == 0, person.output
    assert "Living Relative" in person.output
    assert "1990" in person.output

    search = runner.invoke(
        app, ["--config", str(config), "search", "Living Relative"]
    )
    assert "Living Relative" in search.output

    claims = runner.invoke(
        app, ["--config", str(config), "claims", "--json"]
    )
    assert claims.exit_code == 0, claims.output
    rows = json.loads(claims.output[claims.output.index("["):])
    assert any(r["id"] == claim_id for r in rows)

    out = tmp_path / "tree.json"
    export = runner.invoke(
        app,
        ["--config", str(config), "export", "--format", "json",
         "--out", str(out)],
    )
    assert export.exit_code == 0, export.output
    assert "Living" in out.read_text(encoding="utf-8")

    report = runner.invoke(app, ["--config", str(config), "report"])
    assert "Living Relative" in report.output


def test_include_living_false_restores_guardrails(tmp_path: Path) -> None:
    store, living_id, _claim_id = _seed_living_tree(tmp_path)
    config = _write_config(tmp_path, include_living=False)

    person = runner.invoke(
        app, ["--config", str(config), "person", living_id]
    )
    assert "possibly living" in person.output
    assert "1990" not in person.output

    search = runner.invoke(
        app, ["--config", str(config), "search", "Living Relative"]
    )
    assert "No matches" in search.output

    claims = runner.invoke(
        app, ["--config", str(config), "claims", "--json"]
    )
    rows = json.loads(claims.output[claims.output.index("["):])
    assert rows == []

    out = tmp_path / "tree.json"
    export = runner.invoke(
        app,
        ["--config", str(config), "export", "--format", "json",
         "--out", str(out)],
    )
    assert export.exit_code == 2
    assert not out.exists()

    assert "Living Relative" not in family_report_markdown(
        store, include_living=False
    )
    assert "Living Relative" in family_report_markdown(
        store, include_living=True
    )


def test_include_living_webui_both_modes(tmp_path: Path) -> None:
    _store, living_id, _claim_id = _seed_living_tree(tmp_path)

    shown = TestClient(
        create_app(tmp_path / "data", include_living=True)
    ).get(f"/person/{living_id}")
    assert "Living Relative" in shown.text
    assert "1990" in shown.text

    hidden = TestClient(
        create_app(tmp_path / "data", include_living=False)
    ).get(f"/person/{living_id}")
    assert "possibly living" in hidden.text
    assert "1990" not in hidden.text


def test_include_living_tool_search_guard(tmp_path: Path) -> None:
    """Tool layer: living subject blocked only when flag is false."""
    from genealogy_agent.architectures.base import TaskBudget
    from genealogy_agent.architectures.skills import load_skill
    from genealogy_agent.research.adapters import MockAdapter
    from genealogy_agent.tools.registry import (
        GetPersonInput,
        ToolContext,
        ToolRegistry,
    )

    store, living_id, _claim_id = _seed_living_tree(tmp_path)
    for include, expect_name in ((True, True), (False, False)):
        config = AppConfig.model_validate(
            {"privacy": {"include_living": include}}
        )
        context = ToolContext(
            store=store, config=config, adapters=[MockAdapter({})],
            llm_client=None, skill=load_skill(),
            budget=TaskBudget(
                max_searches=5, max_llm_calls=10, deadline=1e18,
                clock=lambda: 0.0,
            ),
            actor="test", clock=lambda: 0.0, sleep=lambda _s: None,
        )
        registry = ToolRegistry(context)
        output = registry.get_person(GetPersonInput(person_id=living_id))
        text = output.model_dump_json()
        assert ("Living" in text) is expect_name


# -- claims listing ------------------------------------------------------------


def test_claims_filters(tmp_path: Path) -> None:
    store, living_id, claim_id = _seed_living_tree(tmp_path)
    other = store.create_person(
        PersonCreate(given_names="Samuel", surname="Hawthorne",
                     status="deceased")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=other.id, claim_type="death", date_raw="1900",
            status="proposed", confidence=50,
        )
    )
    config = _write_config(tmp_path, include_living=True)

    by_person = runner.invoke(
        app,
        ["--config", str(config), "claims", "--person", living_id,
         "--json"],
    )
    rows = json.loads(by_person.output[by_person.output.index("["):])
    assert [r["id"] for r in rows] == [claim_id]
    assert rows[0]["citations"] == 0
    assert rows[0]["person_name"] == "Living Relative"

    by_status = runner.invoke(
        app,
        ["--config", str(config), "claims", "--status", "proposed",
         "--type", "death", "--limit", "1", "--json"],
    )
    rows = json.loads(by_status.output[by_status.output.index("["):])
    assert len(rows) == 1 and rows[0]["claim_type"] == "death"

    human = runner.invoke(app, ["--config", str(config), "claims"])
    assert claim_id in human.output
    assert "genealogy citations --claim" in human.output
