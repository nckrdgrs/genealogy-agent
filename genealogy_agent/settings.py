"""Settings live in a readable YAML file; keys and logins are kept apart, encrypted.

A setting's value comes from the first of these that has one: an environment variable (set in .env and passed through
compose.yaml), what was saved in the browser, and the default written in ``Settings`` below.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import __version__
from .db import Database
from .logs import protect
from .ocrmodels import MODELS

log = logging.getLogger(__name__)


def looks_local(url: str) -> bool:
    """True when an address points at this computer or the home network."""
    host = urlsplit(url).hostname or ""
    if "." not in host or host.endswith((".local", ".lan", ".home", ".internal")):
        return ":" not in host or host == "::1"
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def user_agent(env: Mapping[str, str] | None = None) -> str:
    """The name the app gives to the sites it visits: USER_AGENT from the environment, or its own."""
    given = (os.environ if env is None else env).get("USER_AGENT", "").strip()
    return given if given and given.isascii() and given.isprintable() else f"genealogy-agent/{__version__}"


class EnabledModel(BaseModel):
    """A model the user has enabled on an endpoint, so that it can be given a job."""

    name: str = Field(min_length=1, max_length=200)
    price_in: float = Field(0, ge=0, description="US dollars per million input tokens")
    price_out: float = Field(0, ge=0, description="US dollars per million output tokens")
    max_tokens: int = Field(16000, ge=256, le=128000)


@dataclass(frozen=True)
class Chosen:
    """One enabled model with everything needed to call it. ``id`` is what a job is set to: "endpoint/model"."""

    id: str
    endpoint_id: str
    name: str
    provider: str
    base_url: str
    model: str
    hosted: bool
    price_in: float
    price_out: float
    max_tokens: int
    timeout: int


class Endpoint(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    name: str = Field(min_length=1, max_length=80)
    provider: Literal["openai", "anthropic"] = "openai"
    base_url: str = ""
    hosted: bool = True
    timeout: int = Field(600, ge=10, le=3600)
    models: list[EnabledModel] = []

    @model_validator(mode="before")
    @classmethod
    def _one_model(cls, data: Any) -> Any:
        """Before version 3.2 an endpoint had one model, described by the endpoint itself."""
        if not isinstance(data, dict) or "model" not in data:
            return data
        data = dict(data)
        only = {"name": data.pop("model")}
        only |= {k: data.pop(k) for k in ("price_in", "price_out", "max_tokens") if k in data}
        return data if data.get("models") else data | {"models": [only]}

    @field_validator("models")
    @classmethod
    def _once(cls, value: list[EnabledModel]) -> list[EnabledModel]:
        return list({m.name: m for m in value}.values())

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and urlsplit(value).scheme not in ("http", "https"):
            raise ValueError("The address must start with http:// or https://")
        return value

    @model_validator(mode="after")
    def _address(self) -> Endpoint:
        if self.provider == "openai" and not self.base_url:
            raise ValueError("Enter the endpoint's address, for example http://host.docker.internal:11434/v1")
        return self

    def choose(self, model: EnabledModel) -> Chosen:
        return Chosen(id=f"{self.id}/{model.name}", endpoint_id=self.id, model=model.name, timeout=self.timeout,
                      **self.model_dump(include={"name", "provider", "base_url", "hosted"}),
                      **model.model_dump(include={"price_in", "price_out", "max_tokens"}))


JOBS = ("reading_endpoint", "reasoning_endpoint", "judge_endpoint")
# Models that step in when the one for a job is down, spent or not allowed. None is needed.
BACKUPS = ("reading_backup", "reasoning_backup", "judge_backup")
ROLES = (*JOBS, *BACKUPS, "small_endpoint", "sorting_endpoint", "second_judge_endpoint")


class SourceConfig(BaseModel):
    enabled: bool | None = None  # empty means the source's own default
    override_ai: bool = False  # let models read its records, although its rules bar that
    override_programs: bool = False  # let the agent open it, although its rules bar programs
    account: bool = False  # the user has an account or subscription there
    order: int | None = None  # its place in the user's own order
    # Limits the user sets. Empty hours mean the same as the rest of the research.
    per_day: int = Field(0, ge=0, le=100_000)  # requests and prepared searches; 0 means no limit
    work_from: int | None = Field(None, ge=0, le=23)
    work_to: int | None = Field(None, ge=1, le=24)
    who: Literal["everyone", "branch", "person"] = "everyone"  # a branch is someone and all their ancestors
    who_id: int = 0

    @model_validator(mode="before")
    @classmethod
    def _one_switch(cls, data: Any) -> Any:
        """Up to version 4.19 one switch stood for both."""
        if isinstance(data, dict) and "override" in data:
            data = dict(data)
            if data.pop("override"):
                data |= {"override_ai": True, "override_programs": True}
        return data


class OwnSource(BaseModel):
    """A site the user added. The agent prepares searches there."""

    id: str = Field(pattern=r"^own-site-[a-z0-9-]{1,60}$")
    name: str = Field(min_length=1, max_length=80)
    website: str = Field(max_length=2000)
    search: str = Field("", max_length=2000, description="A search address with places for {surname} and the like")
    about: str = Field("", max_length=400)
    records: list[str] = []
    places: list[str] = []
    first: int | None = Field(None, ge=1000, le=2200)
    last: int | None = Field(None, ge=1000, le=2200)
    cost: Literal["open", "free", "paid"] = "open"
    ai: Literal["allowed", "training", "barred", "silent", "unchecked"] = "unchecked"
    programs: Literal["allowed", "barred", "silent", "unchecked"] = "unchecked"
    bulk: Literal["allowed", "barred", "silent", "unchecked"] = "unchecked"
    terms: str = Field("", max_length=2000)

    @field_validator("name", "about")
    @classmethod
    def _tidy(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("website", "search", "terms")
    @classmethod
    def _address(cls, value: str) -> str:
        value = value.strip()
        if value and (urlsplit(value).scheme not in ("http", "https") or not urlsplit(value).hostname):
            raise ValueError("The address must start with http:// or https://")
        return value

    @model_validator(mode="after")
    def _whole(self) -> OwnSource:
        if not self.website:
            raise ValueError("Give the address of the site")
        if self.first and self.last and self.first > self.last:
            raise ValueError("The first year must come before the last")
        return self


class Settings(BaseModel):
    endpoints: list[Endpoint] = []
    # Each job is set to "endpoint/model".
    reading_endpoint: str = ""
    reasoning_endpoint: str = ""
    judge_endpoint: str = ""  # empty means the reasoning one
    reading_backup: str = ""
    reasoning_backup: str = ""
    judge_backup: str = ""  # empty means the reasoning one
    small_endpoint: str = ""  # a quick model for the easy work, whose doubts go to the reasoning one
    sorting_endpoint: str = ""  # a decision model that sorts search results; empty means the small one does
    second_judge_endpoint: str = ""  # hears the claims that hang by a thread as well; the lower verdict stands
    ocr: bool = False
    ocr_model: str = ""  # one the app downloads, or "endpoint/model"
    monthly_limit: float = Field(10.0, ge=0, description="US dollars; 0 means no limit")
    spread_budget: bool = True  # share the monthly limit out over the days, so it lasts the month
    withhold_living: bool = True
    timezone: str = "UTC"
    work_from: int = Field(0, ge=0, le=23)
    work_to: int = Field(24, ge=1, le=24)
    generations: int = Field(4, ge=1, le=6)
    recheck_days: int = Field(30, ge=1, le=365)
    open_requests: int = Field(5, ge=1, le=50)
    most_suggestions: int = Field(20, ge=0, le=500, description="Suggested parents waiting for you; 0 means no limit")
    reads_per_search: int = Field(3, ge=0, le=50, description="While records wait to be read; 0 means no balance")
    unread_limit: int = Field(50, ge=0, le=10_000, description="Unread records that stop searching; 0 means no limit")
    guided: bool = False  # let a model choose the next search among those planned
    untested_judge: bool = False  # let a model decide that has not passed the test of deciding
    check_known: bool = False  # look for proof of parents the user entered, imported or approved as well
    web_provider: Literal["searxng", "brave"] = "searxng"
    web_address: str = Field("", description="Where SearXNG answers")
    browser: bool = False  # open pages that need their scripts run in the browser container
    browser_address: str = Field("http://web-scrape:8090", description="Where the browser container answers")
    sources: dict[str, SourceConfig] = {}
    source_order: Literal["track record", "mine"] = "track record"
    own_sources: list[OwnSource] = []

    @field_validator("web_address", "browser_address")
    @classmethod
    def _web(cls, value: str) -> str:
        value = value.strip().rstrip("/").removesuffix("/search")
        if value and (urlsplit(value).scheme not in ("http", "https") or not urlsplit(value).hostname):
            raise ValueError("The address must start with http:// or https://")
        return value

    @field_validator("ocr_model")
    @classmethod
    def _ocr(cls, value: str) -> str:
        if value and "/" not in value and value not in MODELS:
            raise ValueError(f"The OCR model must be one of {', '.join(MODELS)}")
        return value

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError(f"Unknown time zone: {value}") from exc
        return value

    @model_validator(mode="after")
    def _known_endpoints(self) -> Settings:
        ids = [e.id for e in self.endpoints]
        if len(ids) != len(set(ids)):
            raise ValueError("Two endpoints have the same id")
        for job in ROLES:
            if chosen := getattr(self, job):
                found = self.chosen(chosen)
                if found is None:
                    raise ValueError(f"No enabled model is called {chosen!r}")
                setattr(self, job, found.id)
        if "/" in self.ocr_model and self.chosen(self.ocr_model) is None:
            raise ValueError(f"No enabled model is called {self.ocr_model!r}")
        return self

    def endpoint(self, endpoint_id: str) -> Endpoint | None:
        return next((e for e in self.endpoints if e.id == endpoint_id), None)

    def chosen(self, ref: str) -> Chosen | None:
        """The enabled model called "endpoint/model". An endpoint's id alone means its first model."""
        endpoint_id, _, name = ref.partition("/")
        endpoint = self.endpoint(endpoint_id)
        model = next((m for m in endpoint.models if name in ("", m.name)), None) if endpoint else None
        return endpoint.choose(model) if endpoint and model else None


ENV_SETTINGS = {"MONTHLY_LIMIT": "monthly_limit", "SPREAD_BUDGET": "spread_budget",
                "WITHHOLD_LIVING": "withhold_living", "TZ": "timezone",
                "WORK_FROM": "work_from", "WORK_TO": "work_to", "GENERATIONS": "generations",
                "RECHECK_DAYS": "recheck_days", "OPEN_REQUESTS": "open_requests",
                "MOST_SUGGESTIONS": "most_suggestions",
                "READS_PER_SEARCH": "reads_per_search", "UNREAD_LIMIT": "unread_limit",
                "CHECK_KNOWN": "check_known", "UNTESTED_JUDGE": "untested_judge", "GUIDED": "guided",
                "OCR": "ocr", "OCR_MODEL": "ocr_model",
                "WEB_SEARCH_PROVIDER": "web_provider", "SEARXNG_URL": "web_address",
                "BROWSER": "browser", "BROWSER_URL": "browser_address"}
ENV_SECRETS = {"endpoint:env": "MODEL_API_KEY", "source:nara-catalog:api_key": "NARA_API_KEY",
               "source:web-search:brave_key": "BRAVE_API_KEY", "source:web-search:searxng_key": "SEARXNG_API_KEY",
               "source:trove:api_key": "TROVE_API_KEY",
               "source:dpla:api_key": "DPLA_API_KEY", "source:europeana:api_key": "EUROPEANA_API_KEY"}
ENV_ENDPOINT = {"MODEL_PROVIDER": "provider", "MODEL_URL": "base_url", "MODEL_NAME": "model",
                "MODEL_HOSTED": "hosted", "MODEL_PRICE_IN": "price_in", "MODEL_PRICE_OUT": "price_out",
                "MODEL_MAX_TOKENS": "max_tokens", "MODEL_TIMEOUT": "timeout"}


class Overrides:
    """What the environment sets. A value that makes no sense is reported and skipped, so the app still starts."""

    def __init__(self, env: Mapping[str, str]) -> None:
        given = {k: v.strip() for k, v in env.items() if v.strip()}
        self.values: dict[str, Any] = {}
        self.fixed: dict[str, str] = {}  # setting -> the variable that decides it
        self.sources: dict[str, bool] = {}
        self.overrides: dict[str, set[str]] = {}  # the uses allowed against a source's own rules
        self.errors: list[str] = []
        self.endpoint: Endpoint | None = None
        for name, key in ENV_SETTINGS.items():
            if name in given:
                try:
                    self.values[key] = getattr(Settings.model_validate({key: given[name]}), key)
                    self.fixed[key] = name
                except ValidationError as exc:
                    self._bad(name, exc)
        for name, on in (("SOURCES_OFF", False), ("SOURCES_ON", True)):
            for source in given.get(name, "").split(","):
                if source.strip():
                    self.sources[source.strip()] = on
                    self.fixed[f"source:{source.strip()}"] = name
        for source in given.get("SOURCES_OVERRIDE", "").split(","):
            name, _, use = (x.strip() for x in source.partition(":"))
            if use not in ("", "ai", "programs"):
                self.errors.append(f"SOURCES_OVERRIDE in .env is not usable for {name}, so that was skipped: after the "
                                   "colon, use ai or programs.")
            elif name:
                self.overrides.setdefault(name, set()).update([use] if use else ["ai", "programs"])
                self.fixed[f"override:{name}"] = "SOURCES_OVERRIDE"
        if "WEB_SEARCH" in given:
            wanted = given["WEB_SEARCH"].lower()
            if wanted in ("true", "yes", "on", "1", "false", "no", "off", "0"):
                self.sources["web-search"] = wanted in ("true", "yes", "on", "1")
                self.fixed["source:web-search"] = "WEB_SEARCH"
            else:
                self.errors.append("WEB_SEARCH in .env is not usable, so it was skipped: use true or false.")
        if "USER_AGENT" in given and user_agent(given) != given["USER_AGENT"]:
            self.errors.append("USER_AGENT in .env is not usable, so it was skipped: use plain letters, digits and "
                               "punctuation.")
        if "MODEL_NAME" in given:
            chosen: dict[str, Any] = {key: given[name] for name, key in ENV_ENDPOINT.items() if name in given}
            chosen.setdefault("hosted", chosen.get("provider") == "anthropic"
                              or not looks_local(chosen.get("base_url", "")))
            try:
                self.endpoint = Endpoint.model_validate(
                    {"id": "env", "name": "Model from .env", **chosen})
                self.values |= dict.fromkeys(JOBS, self.endpoint.choose(self.endpoint.models[0]).id)
                self.fixed |= dict.fromkeys(JOBS, "MODEL_NAME")
            except ValidationError as exc:
                self._bad("MODEL_NAME", exc)
        elif any(name in given for name in ENV_ENDPOINT):
            self.errors.append("The MODEL_ variables in .env need MODEL_NAME as well, so they are not in use.")

    def _bad(self, name: str, exc: ValidationError) -> None:
        why = exc.errors()[0]["msg"].removeprefix("Value error, ")
        self.errors.append(f"{name} in .env is not usable, so it was skipped: {why}.")

    def over(self, saved: Settings) -> Settings:
        data = saved.model_dump() | self.values
        for source, on in self.sources.items():
            data["sources"][source] = data["sources"].get(source, {}) | {"enabled": on}
        for source, uses in self.overrides.items():
            data["sources"][source] = data["sources"].get(source, {}) | {
                f"override_{use}": use in uses for use in ("ai", "programs")}
        if self.endpoint:
            data["endpoints"] = [e for e in data["endpoints"] if e["id"] != "env"] + [self.endpoint.model_dump()]
        return Settings.model_validate(data)


class SettingsFile:
    """Loads config.yaml, notices when someone edits it by hand, and lays the environment over it."""

    def __init__(self, path: Path, env: Mapping[str, str] | None = None) -> None:
        self.path = path
        self.env = Overrides(os.environ if env is None else env)
        self._lock = threading.RLock()
        self._mtime = 0
        self._saved = Settings()
        self._used: Settings | None = None  # the saved settings with the environment over them, until they change
        self._good = False  # whether what is in use was ever loaded from the file or saved to it
        self.error = ""
        if not path.exists():
            self.save(self._saved)

    def _notice(self) -> None:
        """Load the file again if it was edited by hand."""
        try:
            mtime = self.path.stat().st_mtime_ns
            if mtime != self._mtime:
                self._mtime = mtime
                self._saved = Settings.model_validate(yaml.safe_load(self.path.read_text()) or {})
                self._used = None
                self._good = True
                self.error = ""
                log.info("Loaded the settings from %s", self.path)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            used = "last good" if self._good else "default"
            error = f"config.yaml could not be read, so the {used} settings are in use: {exc}"
            if error != self.error:  # the settings are asked for all the time
                log.error("%s", error)
            self.error = error

    def saved(self) -> Settings:
        """What the file says, before the environment has its say."""
        with self._lock:
            self._notice()
            return self._saved.model_copy(deep=True)

    def get(self) -> Settings:
        """The settings in use. Each caller gets a copy of their own."""
        with self._lock:
            self._notice()
            if self._used is None:
                self._used = self.env.over(self._saved)
            return self._used.model_copy(deep=True)

    def save(self, settings: Settings) -> None:
        with self._lock:
            old, new = self._saved.model_dump(), settings.model_dump()
            log.info("Saving the settings. Changed: %s", ", ".join(k for k in new if new[k] != old[k]) or "nothing")
            header = ("# Genealogy agent settings. Keys and passwords are not stored here.\n"
                      "# Variables set in .env win over what is written here.\n")
            partial = self.path.with_suffix(".partial")
            partial.write_text(header + yaml.safe_dump(settings.model_dump(), sort_keys=False))
            partial.replace(self.path)
            self._mtime = self.path.stat().st_mtime_ns
            self._saved = settings.model_copy(deep=True)
            self._used = None
            self._good = True
            self.error = ""

    def update(self, changes: dict[str, Any]) -> Settings:
        """Save changes, leaving out whatever the environment decides. A file that cannot be read is copied first."""
        with self._lock:
            changes = {k: v for k, v in changes.items() if k not in self.env.fixed}
            if "endpoints" in changes:
                changes["endpoints"] = [e for e in changes["endpoints"] if e.get("id") != "env"]
            settings = Settings.model_validate({**self.saved().model_dump(), **changes})
            if self.error and self.path.exists():
                stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
                shutil.copy2(self.path, self.path.with_name(f"{self.path.name}.broken-{stamp}"))
            self.save(settings)
            return self.get()


class Secrets:
    """Encrypted key store. The encryption key is never written beside the data it protects."""

    def __init__(self, db: Database, key_file: Path, env: Mapping[str, str] | None = None) -> None:
        self.db = db
        env = os.environ if env is None else env
        self.fixed = {name: env[var].strip() for name, var in ENV_SECRETS.items() if env.get(var, "").strip()}
        for value in self.fixed.values():
            protect(value)
        key = os.environ.get("GENEALOGY_SECRET_KEY", "").encode()
        if not key:
            if not key_file.exists():
                key_file.parent.mkdir(parents=True, exist_ok=True)
                key_file.touch(mode=0o600)
                key_file.write_bytes(Fernet.generate_key())
            key = key_file.read_bytes().strip()
        try:
            self._fernet = Fernet(key)
        except ValueError as exc:
            raise RuntimeError(
                "The encryption key is not valid. It must come from the generated key file "
                "or from cryptography.fernet.Fernet.generate_key()."
            ) from exc

    def set(self, name: str, value: str) -> None:
        with self.db.tx() as conn:
            if value:
                conn.execute("INSERT OR REPLACE INTO secret VALUES (?, ?)",
                             (name, self._fernet.encrypt(value.encode())))
            else:
                conn.execute("DELETE FROM secret WHERE key = ?", (name,))
        protect(value)
        log.info("%s the key for %s", "Saved" if value else "Removed", name)

    def get(self, name: str) -> str:
        if name in self.fixed:
            return self.fixed[name]
        blob = self.db.value("SELECT value FROM secret WHERE key = ?", name)
        if blob is None:
            return ""
        try:
            value = self._fernet.decrypt(blob).decode()
            protect(value)
            return value
        except InvalidToken as exc:
            raise SecretError(
                "A saved key cannot be decrypted because the encryption key has changed. "
                "Enter it again in Settings or Sources."
            ) from exc

    def variable(self, name: str) -> str:
        """The environment variable that supplies this key, if one does."""
        return ENV_SECRETS[name] if name in self.fixed else ""

    def has(self, name: str) -> bool:
        return name in self.fixed or self.db.value("SELECT 1 FROM secret WHERE key = ?", name) is not None


class SecretError(Exception):
    pass
