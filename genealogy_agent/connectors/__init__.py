"""The sources the agent can use, plus any the user drops into /data/connectors."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

from ..names import fold
from ..settings import Secrets, SettingsFile
from . import assisted, census, open_sources, web, world
from .base import Connector

log = logging.getLogger(__name__)

BUILT_IN: tuple[type[Connector], ...] = (
    assisted.OwnPapers, assisted.FamilySearch, census.Census1950, census.Census1940,
    assisted.FindAGrave, open_sources.Newspapers,
    open_sources.NationalArchives, open_sources.WikiTree, open_sources.InternetArchive, assisted.Ancestry,
    assisted.NewspapersCom, assisted.MyHeritage, *assisted.FREE, world.OpenArchives, world.Trove, world.UkArchives,
    world.Wikidata, world.PublicLibrary, web.WebSearch)


class Registry:
    def __init__(self, settings: SettingsFile, secrets: Secrets, extra: Path | None = None) -> None:
        self.settings, self.secrets = settings, secrets
        self.connectors: dict[str, Connector] = {}
        self.errors: list[str] = []
        for cls in BUILT_IN:
            self.add(cls())
        for path in sorted(extra.glob("*.py")) if extra and extra.is_dir() else []:
            try:
                self._load(path)
            except Exception as exc:  # one bad add-on must not stop the app
                log.exception("Could not load connector %s", path.name)
                self.errors.append(f"{path.name} could not be loaded: {exc}")

    def add(self, connector: Connector) -> None:
        if not connector.id or connector.id in self.connectors:
            raise ValueError(f"a connector needs its own id (got {connector.id!r})")
        self.connectors[connector.id] = connector
        if isinstance(connector, web.WebSearch):
            connector.barred = self.barred

    def _load(self, path: Path) -> None:
        spec = importlib.util.spec_from_file_location(f"extra_connector_{path.stem}", path)
        if spec is None or spec.loader is None:
            raise ValueError("not a Python file")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.add(module.CONNECTOR())

    def enabled(self, connector: Connector) -> bool:
        config = self.settings.get().sources.get(connector.id)
        return config.enabled if config and config.enabled is not None else connector.enabled_by_default

    def missing(self, connector: Connector) -> list[str]:
        """Credentials still to be filled in."""
        self.refresh(connector)
        return connector.missing(lambda name: self.secrets.has(f"source:{connector.id}:{name}"))

    def overridden(self, connector: Connector) -> bool:
        """Whether the user chose to set this source's own usage rules aside."""
        config = self.settings.get().sources.get(connector.id)
        return bool(connector.rules and config and config.override)

    def ai_allowed(self, connector: Connector) -> bool:
        return connector.ai_allowed or self.overridden(connector)

    def named(self, name: str) -> Connector | None:
        """The source a user means by a name they typed or picked."""
        return next((c for c in self.connectors.values() if fold(c.name) == fold(name)), None)

    def barred(self, url: str) -> bool:
        """Whether a web page belongs to a source whose rules keep the agent out and are not overridden."""
        parts = web.labels(url)
        return any(c.rules and parts & set(c.sites) and not self.overridden(c) for c in self.connectors.values())

    def page_ai_allowed(self, url: str) -> bool:
        """Whether models may read a web page, going by the source it belongs to."""
        parts = web.labels(url)
        return all(self.ai_allowed(c) for c in self.connectors.values() if parts & set(c.sites))

    def refresh(self, connector: Connector) -> None:
        """Bring a connector up to date with the settings."""
        connector.configure(self.settings.get())
        connector.overridden = self.overridden(connector)

    def load_secrets(self, connector: Connector) -> None:
        self.refresh(connector)
        connector.secrets = {c.name: self.secrets.get(f"source:{connector.id}:{c.name}")
                             for c in connector.credentials}

    def ready(self, mode: str) -> list[Connector]:
        """Enabled connectors with their credentials filled in: open and free ones first, then the most useful.

        A source the user searches is also automatic once its rules are overridden, because the agent then tries it.
        """
        found = [c for c in self.connectors.values() if self.enabled(c) and not self.missing(c) and (
            c.mode == mode or (mode == "automatic" and c.overridden))]
        return sorted(found, key=rank)


def rank(connector: Connector) -> tuple[bool, int]:
    return connector.cost == "paid", connector.order
