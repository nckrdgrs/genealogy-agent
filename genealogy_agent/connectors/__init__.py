"""The sources the agent can use, plus any the user drops into /data/connectors."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

from ..settings import Secrets, SettingsFile
from . import assisted, census, open_sources
from .base import Connector

log = logging.getLogger(__name__)

BUILT_IN: tuple[type[Connector], ...] = (
    assisted.OwnPapers, assisted.FamilySearch, census.Census1950, census.Census1940,
    assisted.FindAGrave, open_sources.Newspapers,
    open_sources.NationalArchives, open_sources.WikiTree, open_sources.InternetArchive, assisted.Ancestry,
    assisted.NewspapersCom, assisted.MyHeritage)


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

    def _load(self, path: Path) -> None:
        spec = importlib.util.spec_from_file_location(f"extra_connector_{path.stem}", path)
        if spec is None or spec.loader is None:
            raise ValueError("not a Python file")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.add(module.CONNECTOR())

    def enabled(self, connector: Connector) -> bool:
        config = self.settings.get().sources.get(connector.id)
        return config.enabled if config else connector.enabled_by_default

    def missing(self, connector: Connector) -> list[str]:
        """Credentials still to be filled in."""
        return [c.label for c in connector.credentials if not self.secrets.has(f"source:{connector.id}:{c.name}")]

    def load_secrets(self, connector: Connector) -> None:
        connector.secrets = {c.name: self.secrets.get(f"source:{connector.id}:{c.name}")
                             for c in connector.credentials}

    def ready(self, mode: str) -> list[Connector]:
        """Enabled connectors with their credentials filled in, most useful first."""
        found = [c for c in self.connectors.values()
                 if c.mode == mode and self.enabled(c) and not self.missing(c)]
        return sorted(found, key=lambda c: c.order)
