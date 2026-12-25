"""Settings live in a readable YAML file; keys and logins are kept apart, encrypted."""

from __future__ import annotations

import ipaddress
import os
import threading
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, field_validator, model_validator

from .db import Database


def looks_local(url: str) -> bool:
    """True when an address points at this computer or the home network."""
    host = urlsplit(url).hostname or ""
    if "." not in host or host.endswith((".local", ".lan", ".home", ".internal")):
        return ":" not in host or host == "::1"
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


class Endpoint(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    name: str = Field(min_length=1, max_length=80)
    provider: Literal["openai", "anthropic"] = "openai"
    base_url: str = ""
    model: str = Field(min_length=1)
    hosted: bool = True
    price_in: float = Field(0, ge=0, description="US dollars per million input tokens")
    price_out: float = Field(0, ge=0, description="US dollars per million output tokens")
    max_tokens: int = Field(16000, ge=256, le=128000)
    timeout: int = Field(600, ge=10, le=3600)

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


class SourceConfig(BaseModel):
    enabled: bool = True


class Settings(BaseModel):
    endpoints: list[Endpoint] = []
    reading_endpoint: str = ""
    reasoning_endpoint: str = ""
    monthly_limit: float = Field(10.0, ge=0, description="US dollars; 0 means no limit")
    withhold_living: bool = True
    timezone: str = "UTC"
    work_from: int = Field(0, ge=0, le=23)
    work_to: int = Field(24, ge=1, le=24)
    generations: int = Field(4, ge=1, le=6)
    recheck_days: int = Field(30, ge=1, le=365)
    open_requests: int = Field(5, ge=1, le=50)
    sources: dict[str, SourceConfig] = {}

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
        for chosen in (self.reading_endpoint, self.reasoning_endpoint):
            if chosen and chosen not in ids:
                raise ValueError(f"No endpoint is called {chosen!r}")
        return self

    def endpoint(self, endpoint_id: str) -> Endpoint | None:
        return next((e for e in self.endpoints if e.id == endpoint_id), None)


def _first_start() -> Settings:
    """Initial values from the environment, used only when no settings file exists."""
    env = os.environ
    settings = Settings(timezone=env.get("TZ") or "UTC")
    if env.get("MODEL_NAME"):
        provider = env.get("MODEL_PROVIDER") or "openai"
        url = env.get("MODEL_URL", "")
        endpoint = Endpoint.model_validate({
            "id": "default", "name": env["MODEL_NAME"], "provider": provider, "base_url": url,
            "model": env["MODEL_NAME"], "hosted": provider == "anthropic" or not looks_local(url)})
        settings = settings.model_copy(update={
            "endpoints": [endpoint], "reading_endpoint": "default", "reasoning_endpoint": "default"})
    return settings


class SettingsFile:
    """Loads config.yaml, and notices when someone edits it by hand."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._mtime = 0
        self._value = Settings()
        self.error = ""
        if not path.exists():
            self.save(_first_start())

    def get(self) -> Settings:
        with self._lock:
            try:
                mtime = self.path.stat().st_mtime_ns
                if mtime != self._mtime:
                    self._mtime = mtime
                    self._value = Settings.model_validate(yaml.safe_load(self.path.read_text()) or {})
                    self.error = ""
            except (OSError, ValueError, yaml.YAMLError) as exc:
                self.error = f"config.yaml could not be read, so the last good settings are in use: {exc}"
            return self._value.model_copy(deep=True)

    def save(self, settings: Settings) -> None:
        with self._lock:
            header = "# Genealogy agent settings. Keys and passwords are not stored here.\n"
            partial = self.path.with_suffix(".partial")
            partial.write_text(header + yaml.safe_dump(settings.model_dump(), sort_keys=False))
            partial.replace(self.path)
            self._mtime = self.path.stat().st_mtime_ns
            self._value = settings.model_copy(deep=True)
            self.error = ""

    def update(self, changes: dict[str, Any]) -> Settings:
        with self._lock:
            merged = Settings.model_validate({**self.get().model_dump(), **changes})
            self.save(merged)
            return merged


class Secrets:
    """Encrypted key store. The encryption key is never written beside the data it protects."""

    def __init__(self, db: Database, key_file: Path) -> None:
        self.db = db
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

    def get(self, name: str) -> str:
        blob = self.db.value("SELECT value FROM secret WHERE key = ?", name)
        if blob is None:
            return ""
        try:
            return self._fernet.decrypt(blob).decode()
        except InvalidToken as exc:
            raise SecretError(
                "A saved key cannot be decrypted because the encryption key has changed. "
                "Enter it again in Settings or Sources."
            ) from exc

    def has(self, name: str) -> bool:
        return self.db.value("SELECT 1 FROM secret WHERE key = ?", name) is not None


class SecretError(Exception):
    pass
