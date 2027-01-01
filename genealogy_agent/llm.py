"""Talking to whichever model is configured. One connector for OpenAI-style endpoints, one for Anthropic."""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import anthropic
import httpx

from .actions import ActionLog
from .db import Database, now
from .settings import Chosen, Endpoint, Secrets, SettingsFile

log = logging.getLogger(__name__)


class ModelError(Exception):
    """A model call failed.

    ``temporary`` means the endpoint is the trouble, not what it was asked, so the same request may work later.
    ``too_long`` means the answer did not fit.
    """

    def __init__(self, message: str, *, temporary: bool = False, too_long: bool = False) -> None:
        super().__init__(message)
        self.temporary = temporary
        self.too_long = too_long


class NotAvailable(ModelError):
    """No call was made: nothing is configured, or a limit or privacy rule prevents it."""


class NoPictures(NotAvailable):
    """The model reads only text, and the work has an image."""

    def __init__(self, endpoint: Chosen, more: str = "") -> None:
        super().__init__(f"{endpoint.model} on {endpoint.name} does not accept images, so it cannot read scans or "
                         f"photos. Give that job to a model that does, in Settings.{more}")


# How servers say that a model has no eyes. llama.cpp, and so Ollama, says it with error 500, as if it were down.
NO_PICTURES = re.compile(r"image input is not supported|mmproj|not support (?:image|vision)|support image input|"
                         r"image_url is only supported|at most 0 image", re.I)
SIGHT = 3600  # seconds for which it is remembered whether a model accepts images
IMAGE_TOKENS = 1500  # a rough guess at what one image counts for, where the service does not say


@dataclass
class Reply:
    text: str
    tokens_in: int
    tokens_out: int
    truncated: bool = False
    counted: bool = True  # whether the service said how many tokens it used


# An answer is streamed, so trouble at Anthropic may come after the status said all was well. These pass by themselves.
PASSING = {"overloaded_error": 529, "api_error": 500, "rate_limit_error": 429, "timeout_error": 504}


def _status(exc: anthropic.APIStatusError) -> int:
    """The status an error stands for, which is not always the one it came with."""
    error = exc.body.get("error") if isinstance(exc.body, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None
    return PASSING.get(kind, exc.status_code) if isinstance(kind, str) else exc.status_code


def _explain(status: int, body: str, endpoint: Chosen, *, pictures: bool = False) -> ModelError:
    detail = " ".join(re.sub(r"<[^>]+>", " ", body).split())[:300]
    if pictures and NO_PICTURES.search(detail):
        return NoPictures(endpoint, " If it should accept them, its copy there may lack the part that sees images "
                                    "(mmproj).")
    if status == 403 and re.search(r"moderation|flagged", detail, re.I):
        return ModelError(f"{endpoint.name} declined to answer this request.")
    if status in (401, 403):
        return ModelError(f"{endpoint.name} refused the key.", temporary=True)
    if status == 404:
        return ModelError(f"{endpoint.name} does not know the model {endpoint.model!r}, or the address is wrong.",
                          temporary=True)
    if status == 402 or (status == 400 and re.search(r"credit balance|billing", detail, re.I)):
        return ModelError(f"{endpoint.name} says the account has run out of credit.", temporary=True)
    return ModelError(f"{endpoint.name} answered with error {status}: {detail}",
                      temporary=status in (408, 409, 429) or status >= 500)


def _openai(endpoint: Chosen, key: str, system: str, prompt: str, images: list[bytes], *,
            as_json: bool = True) -> Reply:
    content: list[dict[str, Any]] = [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(i).decode()}}
        for i in images]
    if prompt:
        content.append({"type": "text", "text": prompt})
    # OpenAI's own service renamed this field; most compatible servers kept the first name.
    limit = "max_completion_tokens" if "api.openai.com" in endpoint.base_url else "max_tokens"
    body: dict[str, Any] = {
        "model": endpoint.model, limit: endpoint.max_tokens,
        "messages": [{"role": "user", "content": content if images else prompt}]}
    if system:
        body["messages"].insert(0, {"role": "system", "content": system})
    if as_json:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        with httpx.Client(timeout=httpx.Timeout(endpoint.timeout, connect=15)) as client:
            url = f"{endpoint.base_url}/chat/completions"
            r = client.post(url, json=body, headers=headers)
            if r.status_code == 400 and "response_format" in r.text:
                log.info("%s does not take the JSON setting, so it is asked again without", endpoint.name)
                body.pop("response_format")
                r = client.post(url, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise ModelError(f"{endpoint.name} could not be reached at {endpoint.base_url} ({type(exc).__name__}).",
                         temporary=True) from exc
    if r.status_code != 200:
        raise _explain(r.status_code, r.text, endpoint, pictures=bool(images))
    try:
        data = r.json()
        choice = data["choices"][0]
        text = choice["message"].get("content") or ""
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ModelError(f"{endpoint.name} sent an answer that is not in the expected format.") from exc
    usage = data.get("usage") or {}
    return Reply(text, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0,
                 choice.get("finish_reason") == "length", counted=usage.get("prompt_tokens") is not None)


def _anthropic(endpoint: Chosen, key: str, system: str, prompt: str, images: list[bytes], *,
               as_json: bool = True) -> Reply:
    if not key:
        raise NotAvailable(f"{endpoint.name} needs an API key. Add it in Settings.")
    content: list[Any] = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                     "data": base64.standard_b64encode(i).decode()}} for i in images]
    content.append({"type": "text", "text": prompt})
    client = anthropic.Anthropic(api_key=key, base_url=endpoint.base_url or "https://api.anthropic.com",
                                 timeout=float(endpoint.timeout), max_retries=1)
    try:
        # Streaming keeps long answers from hitting a connection timeout.
        with client.messages.stream(model=endpoint.model, max_tokens=endpoint.max_tokens,
                                    system=system or anthropic.omit,
                                    messages=[{"role": "user", "content": content}]) as stream:
            message = stream.get_final_message()
    except anthropic.APIStatusError as exc:
        raise _explain(_status(exc), exc.message, endpoint, pictures=bool(images)) from exc
    except anthropic.APIConnectionError as exc:
        raise ModelError(f"{endpoint.name} could not be reached.", temporary=True) from exc
    if message.stop_reason == "refusal":
        raise ModelError(f"{endpoint.name} declined to answer this request.")
    text = "".join(block.text for block in message.content if block.type == "text")
    u = message.usage
    tokens_in = u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
    return Reply(text, tokens_in, u.output_tokens, message.stop_reason == "max_tokens")


def _decisions(endpoint: Chosen, key: str, state: dict[str, Any], questions: dict[str, Any]) -> Reply:
    """Ask a decision model, which writes nothing and gives each question a probability.

    Ollama, llama.cpp, vLLM, SGLang, OpenRouter and TypeSafe all take this one format.
    """
    try:
        r = httpx.post(f"{endpoint.base_url}/systemone", timeout=httpx.Timeout(endpoint.timeout, connect=15),
                       json={"model": endpoint.model, "state": state, "questions": questions},
                       headers={"Authorization": f"Bearer {key}"} if key else {})
    except httpx.HTTPError as exc:
        raise ModelError(f"{endpoint.name} could not be reached at {endpoint.base_url} ({type(exc).__name__}).",
                         temporary=True) from exc
    if r.status_code != 200:
        raise _explain(r.status_code, r.text, endpoint)
    try:
        data = r.json()
        answers, usage = data["answers"], data.get("usage") or {}
        tokens_in, tokens_out = usage.get("input_tokens"), usage.get("output_tokens") or 0
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ModelError(f"{endpoint.name} sent an answer that is not in the expected format.") from exc
    return Reply(json.dumps(answers), tokens_in or 0, tokens_out, counted=tokens_in is not None)


def list_models(endpoint: Endpoint, key: str) -> list[dict[str, Any]]:
    """The models an endpoint says it offers, with prices per million tokens where it gives them."""
    if endpoint.provider == "anthropic" and not key:
        raise NotAvailable(f"{endpoint.name} needs an API key before it can list its models.")
    if endpoint.provider == "anthropic":
        url = f"{endpoint.base_url or 'https://api.anthropic.com'}/v1/models?limit=1000"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        # OpenRouter leaves decision models out unless asked for them.
        more = "?output_modalities=text,decisions" if urlsplit(endpoint.base_url).hostname == "openrouter.ai" else ""
        url, headers = f"{endpoint.base_url}/models{more}", {"Authorization": f"Bearer {key}"} if key else {}
    try:
        r = httpx.get(url, headers=headers, timeout=15)
    except httpx.HTTPError as exc:
        raise ModelError(f"{endpoint.name} could not be reached at {url} ({type(exc).__name__}).",
                         temporary=True) from exc
    if r.status_code in (401, 403):
        raise ModelError(f"{endpoint.name} refused the key.")
    if r.status_code != 200:
        raise ModelError(f"{endpoint.name} does not list its models (error {r.status_code}).")
    try:
        data = r.json()
    except ValueError:
        data = None
    rows = data.get("data") or data.get("models") or [] if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ModelError(f"{endpoint.name} sent a list of models that is not in the expected format.")
    found: dict[str, dict[str, Any]] = {}
    for x in rows:
        name = x if isinstance(x, str) else (x.get("id") or x.get("name")) if isinstance(x, dict) else None
        if isinstance(name, str) and name:
            prices = x.get("pricing") if isinstance(x, dict) else None
            prices = prices if isinstance(prices, dict) else {}
            found[name] = {"name": name, "price_in": _price(prices.get("prompt")),
                           "price_out": _price(prices.get("completion"))}
    log.info("%s offers %d models", endpoint.name, len(found))
    return sorted(found.values(), key=lambda m: m["name"].lower())


def _asks_ollama(endpoint: Chosen, key: str) -> tuple[bool | None, float]:
    """Whether Ollama says a model accepts images, and for how many seconds to go by that. None when nobody says."""
    try:
        r = httpx.post(f"{endpoint.base_url.removesuffix('/v1')}/api/show", json={"model": endpoint.model},
                       headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=5)
        able = r.json().get("capabilities") if r.status_code == 200 else None
    except httpx.HTTPError:
        return None, 60
    except (ValueError, AttributeError):
        able = None  # another kind of server
    return ("vision" in able if isinstance(able, list) and able else None), SIGHT


def _price(per_token: Any) -> float:
    """OpenRouter gives dollars per token, as text. It uses -1 where the price varies."""
    try:
        return max(0.0, round(float(per_token) * 1e6, 6))
    except (TypeError, ValueError):
        return 0.0


def parse_json(text: str) -> dict[str, Any]:
    """The JSON object in a reply, ignoring thinking text and code fences."""
    text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", text, flags=re.S)
    decoder = json.JSONDecoder(strict=False)
    best: dict[str, Any] | None = None
    position = text.find("{")
    while position != -1:
        try:
            value, end = decoder.raw_decode(text, position)
        except ValueError:
            position = text.find("{", position + 1)
            continue
        if isinstance(value, dict) and (best is None or len(value) >= len(best)):
            best = value
        position = text.find("{", end)
    if best is None:
        raise ValueError("no JSON object in the reply")
    return best


class Model(Protocol):
    def check(self, purpose: str, *, private: bool = False, endpoint_id: str = "", pictures: bool = False) -> Any: ...

    def forget(self) -> None: ...

    def name(self, purpose: str, endpoint_id: str = "") -> str: ...

    def share_spent(self, endpoint_id: str) -> str: ...

    def ask(self, purpose: str, system: str, prompt: str, images: list[bytes] | None = None,
            *, private: bool = False, endpoint_id: str = "") -> dict[str, Any]: ...

    def decide(self, purpose: str, state: dict[str, Any], questions: dict[str, str], means: dict[str, str], *,
               private: bool = False, endpoint_id: str = "") -> dict[str, float]: ...


class ModelClient:
    """Chooses the endpoint for a job, applies the privacy and spending rules, and records usage."""

    def __init__(self, db: Database, settings: SettingsFile, secrets: Secrets,
                 actions: ActionLog | None = None) -> None:
        self.db, self.settings, self.secrets = db, settings, secrets
        self.actions = actions or ActionLog(db)
        self._sight: dict[str, tuple[bool | None, float]] = {}  # model: whether it accepts images, and until when

    def spent(self) -> float:
        month = datetime.now(UTC).strftime("%Y-%m")
        return float(self.db.value("SELECT coalesce(sum(cost), 0) FROM usage WHERE at LIKE ?", month + "%"))

    def share_spent(self, endpoint_id: str) -> str:
        """Why a hosted model should rest until tomorrow, or empty. Each day gets an equal share of what is left.

        Only the agent's own work keeps to this. What the user starts, such as a test, needs only the monthly limit.
        """
        s = self.settings.get()
        endpoint = s.chosen(endpoint_id) if endpoint_id else None
        if not (endpoint and endpoint.hosted and s.monthly_limit and s.spread_budget):
            return ""
        at = datetime.now(UTC)
        today = float(self.db.value("SELECT coalesce(sum(cost), 0) FROM usage WHERE at LIKE ?", f"{at:%Y-%m-%d}%"))
        left = s.monthly_limit - (self.spent() - today)
        share = left / (monthrange(at.year, at.month)[1] - at.day + 1)
        if left <= 0 or today < share:  # with nothing left for the month, the monthly limit gives the reason
            return ""
        return (f"Today’s share of the monthly limit, ${share:.2f}, is spent, so hosted models rest until midnight "
                "UTC. Searches go on.")

    def sees(self, endpoint: Chosen) -> bool | None:
        """Whether a model accepts images, or None while that is not known."""
        known = self._sight.get(endpoint.id)
        if known and time.monotonic() < known[1]:
            return known[0]
        if endpoint.provider == "anthropic" or endpoint.hosted:
            return None
        able, lasts = _asks_ollama(endpoint, self.secrets.get(f"endpoint:{endpoint.endpoint_id}"))
        self._sight[endpoint.id] = able, time.monotonic() + lasts
        log.debug("Whether %s on %s accepts images: %s", endpoint.model, endpoint.name,
                  {True: "yes", False: "no"}.get(able, "not known"))  # type: ignore[arg-type]
        return able

    def forget(self) -> None:
        """Find out afresh which models accept images, because one may have been changed or downloaded again."""
        self._sight.clear()

    def check(self, purpose: str, *, private: bool = False, endpoint_id: str = "", pictures: bool = False) -> Chosen:
        """The model that would be used, or NotAvailable with the reason."""
        s = self.settings.get()
        chosen = endpoint_id or {"read": s.reading_endpoint, "judge": s.judge_endpoint}.get(purpose) or (
            "" if purpose == "read" else s.reasoning_endpoint)
        endpoint = s.chosen(chosen) if chosen else None
        if endpoint is None:
            job = {"read": "reading records", "judge": "deciding on the evidence", "plan": "planning the search"}.get(
                purpose, "double-checking matches")
            raise NotAvailable(f"No model is set for {job}. Choose one in Settings.")
        if endpoint.hosted:
            if private and s.withhold_living:
                raise NotAvailable("This may be about a living person, so it is kept from hosted models.")
            if s.monthly_limit:
                if not (endpoint.price_in or endpoint.price_out):
                    raise NotAvailable(f"Enter the prices for {endpoint.model} in Settings so the spending "
                                       "limit can work, or set the limit to 0.")
                if self.spent() >= s.monthly_limit:
                    raise NotAvailable(f"The monthly spending limit of ${s.monthly_limit:.2f} has been reached.")
        if pictures and self.sees(endpoint) is False:
            raise NoPictures(endpoint)
        return endpoint

    def name(self, purpose: str, endpoint_id: str = "") -> str:
        """The model that does a job, for signing its work."""
        return self.check(purpose, endpoint_id=endpoint_id).model

    def _send(self, endpoint: Chosen, purpose: str, system: str, prompt: str, images: list[bytes], *,
              as_json: bool = True, work: Callable[[str], Reply] | None = None) -> Reply:
        """One request, logged and counted towards the spending limit. ``work`` sends it in another format than chat."""
        key = self.secrets.get(f"endpoint:{endpoint.endpoint_id}")
        call = _anthropic if endpoint.provider == "anthropic" else _openai
        address = endpoint.base_url or "https://api.anthropic.com"
        log.debug("Asking %s on %s to %s: %s characters of instructions, %s of text and %d images", endpoint.model,
                  endpoint.name, purpose, f"{len(system):,}", f"{len(prompt):,}", len(images))
        with self.actions.run("Request", f"POST {address} · {endpoint.model}") as action:
            self.actions.sent(action, purpose, endpoint.model, system, prompt, len(images))
            try:
                reply = work(key) if work else call(endpoint, key, system, prompt, images, as_json=as_json)
            except NoPictures:
                self._sight[endpoint.id] = False, time.monotonic() + SIGHT
                raise
            estimated = endpoint.hosted and not reply.counted
            if estimated:  # without this the request would cost nothing, and the spending limit would never be reached
                reply.tokens_in = (len(system) + len(prompt)) // 4 + IMAGE_TOKENS * len(images)
                reply.tokens_out = len(reply.text) // 4
            self.actions.answered(action, reply.text, reply.tokens_in, reply.tokens_out)
            action.detail = f"{reply.tokens_in:,} tokens in, {reply.tokens_out:,} out" + ", estimated" * estimated
        cost = (reply.tokens_in * endpoint.price_in + reply.tokens_out * endpoint.price_out) / 1e6
        log.debug("%s answered with %s characters%s%s", endpoint.model, f"{len(reply.text):,}",
                  ", cut short" if reply.truncated else "", f", for ${cost:.4f}" if cost else "")
        with self.db.tx() as conn:
            conn.execute("INSERT INTO usage (at, endpoint, model, purpose, tokens_in, tokens_out, cost, person_id, "
                         "artifact_id) VALUES (?,?,?,?,?,?,?,?,?)", (
                             now(), endpoint.endpoint_id, endpoint.model, purpose, reply.tokens_in, reply.tokens_out,
                             cost, *self.actions.about()))
        return reply

    def transcribe(self, prompt: str, image: bytes, *, private: bool = False, endpoint_id: str = "") -> str:
        """The text a model reads in an image. An answer cut short is kept, because it is one piece of a page."""
        endpoint = self.check("ocr", private=private, endpoint_id=endpoint_id, pictures=True)
        return self._send(endpoint, "ocr", "", prompt, [image], as_json=False).text

    def ask(self, purpose: str, system: str, prompt: str, images: list[bytes] | None = None,
            *, private: bool = False, endpoint_id: str = "") -> dict[str, Any]:
        endpoint = self.check(purpose, private=private, endpoint_id=endpoint_id, pictures=bool(images))
        for attempt in range(2):
            reply = self._send(endpoint, purpose, system, prompt, images or [])
            if reply.truncated:
                raise ModelError(f"{endpoint.name} ran out of room before finishing. "
                                 "Raise its longest-answer setting.", too_long=True)
            try:
                return parse_json(reply.text)
            except ValueError:
                log.warning("%s did not reply with usable JSON%s", endpoint.model,
                            ", so it is asked once more" if attempt == 0 else "")
                if attempt == 0:
                    self.check(purpose, private=private, endpoint_id=endpoint_id)
                    prompt += "\n\nReply with one JSON object only."
        raise ModelError(f"{endpoint.name} did not reply with usable JSON.")

    def decide(self, purpose: str, state: dict[str, Any], questions: dict[str, str], means: dict[str, str], *,
               private: bool = False, endpoint_id: str = "") -> dict[str, float]:
        """How likely a decision model finds "yes" for each question, from 0 to 1. One it did not answer is left out.

        ``means`` says what "true" and "false" stand for, because these models take a question at its word.
        """
        endpoint = self.check(purpose, private=private, endpoint_id=endpoint_id)
        if endpoint.provider != "openai":
            raise NotAvailable(f"{endpoint.name} offers no decision models.")
        asked = {key: {"type": "noul", "instructions": text, "criteria": means} for key, text in questions.items()}
        shown = json.dumps({"state": state, "questions": asked}, indent=2, ensure_ascii=False)
        reply = self._send(endpoint, purpose, "", shown, [],
                           work=lambda key: _decisions(endpoint, key, state, asked))
        answers = json.loads(reply.text)
        if not isinstance(answers, dict):
            raise ModelError(f"{endpoint.name} sent an answer that is not in the expected format.")
        found = {key: a.get("noul") for key, a in answers.items() if key in questions and isinstance(a, dict)}
        return {key: float(p) for key, p in found.items()
                if isinstance(p, int | float) and not isinstance(p, bool) and 0 <= p <= 1}
