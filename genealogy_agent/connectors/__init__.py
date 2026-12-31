"""The sources the agent can use, plus any the user drops into /data/connectors."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any

from ..names import fold
from ..settings import Secrets, Settings, SettingsFile
from . import assisted, census, library, open_sources, own, web, world
from .base import Connector, Lead
from .policies import POLICIES, Policy

log = logging.getLogger(__name__)

BUILT_IN: tuple[type[Connector], ...] = (
    assisted.OwnPapers, assisted.FamilySearch, census.Census1950, census.Census1940,
    assisted.FindAGrave, open_sources.Newspapers, library.Directories, library.FamilyHistories,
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
        self.load_own()

    def load_own(self) -> None:
        """Take in the sites the user added. The whole list is replaced at once, because the agent may be reading it."""
        found = {k: c for k, c in self.connectors.items() if not isinstance(c, own.OwnSite)}
        for site in self.settings.get().own_sources:
            found.setdefault(site.id, own.OwnSite(site))
        self.connectors = found

    def add(self, connector: Connector) -> None:
        if not connector.id or connector.id in self.connectors:
            raise ValueError(f"a connector needs its own id (got {connector.id!r})")
        if connector.policy is None:
            connector.policy = POLICIES.get(connector.id, Policy())
        self.connectors[connector.id] = connector
        if isinstance(connector, web.WebSearch | world.PublicLibrary):
            connector.barred = self.barred

    def _load(self, path: Path) -> None:
        spec = importlib.util.spec_from_file_location(f"extra_connector_{path.stem}", path)
        if spec is None or spec.loader is None:
            raise ValueError("not a Python file")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.add(module.CONNECTOR())

    # Whoever asks about many sources at once passes the settings, so that they are fetched only once.

    def enabled(self, connector: Connector, settings: Settings | None = None) -> bool:
        config = (settings or self.settings.get()).sources.get(connector.id)
        return config.enabled if config and config.enabled is not None else connector.enabled_by_default

    def missing(self, connector: Connector, settings: Settings | None = None) -> list[str]:
        """Credentials still to be filled in."""
        self.refresh(connector, settings)
        return connector.missing(lambda name: self.secrets.has(f"source:{connector.id}:{name}"))

    def overridden(self, connector: Connector, settings: Settings | None = None) -> bool:
        """Whether the user chose to set this source's own usage rules aside."""
        config = (settings or self.settings.get()).sources.get(connector.id)
        return bool(connector.rules and config and config.override)

    def ai_allowed(self, connector: Connector) -> bool:
        return connector.ai_allowed or self.overridden(connector)

    def named(self, name: str) -> Connector | None:
        """The source a user means by a name they typed or picked."""
        return next((c for c in self.connectors.values() if fold(c.name) == fold(name)), None)

    def item(self, url: str) -> tuple[Connector, Lead] | None:
        """The source and item a link leads to, where the app can copy it."""
        return next(((c, lead) for c in self.connectors.values() if (lead := c.item(url))), None)

    def barred(self, url: str) -> bool:
        """Whether a web page belongs to a source whose rules keep the agent out and are not overridden."""
        return any((c.rules or (c.policy and c.policy.programs == "barred")) and not self.overridden(c)
                   for c in self._at(url))

    def page_ai_allowed(self, url: str) -> bool:
        """Whether models may read a web page, going by the source it belongs to."""
        return all(self.ai_allowed(c) for c in self._at(url))

    def _at(self, url: str) -> list[Connector]:
        """The sources a web page belongs to."""
        parts = web.labels(url)
        return [c for c in self.connectors.values() if parts & set(c.sites)
                or (isinstance(c, own.OwnSite) and c.has(url))]

    def refresh(self, connector: Connector, settings: Settings | None = None) -> None:
        """Bring a connector up to date with the settings."""
        settings = settings or self.settings.get()
        connector.configure(settings)
        connector.overridden = self.overridden(connector, settings)

    def load_secrets(self, connector: Connector) -> None:
        self.refresh(connector)
        connector.secrets = {c.name: self.secrets.get(f"source:{connector.id}:{c.name}")
                             for c in connector.credentials}

    def ready(self, mode: str) -> list[Connector]:
        """Enabled connectors with their credentials filled in: open and free ones first, then the most useful.
        The user's own order goes before both, if they chose to use it.

        A source the user searches is also automatic once its rules are overridden, because the agent then tries it.
        """
        s = self.settings.get()
        found = [c for c in self.connectors.values() if self.enabled(c, s) and not self.missing(c, s) and (
            c.mode == mode or (mode == "automatic" and c.overridden))]
        return sorted(found, key=lambda c: self.place(c, s))

    def place(self, connector: Connector, settings: Settings | None = None) -> tuple[Any, ...]:
        """Where a source comes among the others. One the user has not placed comes after those they have."""
        s = settings or self.settings.get()
        config = s.sources.get(connector.id)
        given = config.order if s.source_order == "mine" and config else None
        return given is None, given or 0, *rank(connector)


def rank(connector: Connector) -> tuple[bool, int]:
    return connector.cost == "paid", connector.order
