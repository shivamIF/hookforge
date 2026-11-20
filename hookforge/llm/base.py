"""Provider-neutral LLM client.

Business logic calls `LLMClient.structured(task, system, user, Schema)` and gets back
a validated pydantic object (or a recorded failure). Provider differences — SDK vs
HTTP, native JSON-schema support or not, error classes — live in the provider
classes only. Every call is cached on disk and its raw response is written to the
run's `raw_model_responses/` folder exactly as received.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Type, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import ModelConfig
from .keystore import scrub

QUOTA_STOP = 3            # quota errors in a row before the client stops calling the model for this run
# Endpoints every saved run used. They add nothing to the cache key, so existing caches stay valid;
# any other endpoint gets its own cache space.
LEGACY_ENDPOINTS = {"", "https://generativelanguage.googleapis.com/v1beta/openai", "https://api.openai.com/v1",
                    "https://api.anthropic.com"}


def endpoint_tag(cfg: ModelConfig) -> str:
    """Cache-key part that separates endpoints (and endpoint-specific request settings)."""
    url = (cfg.base_url or "").strip().rstrip("/")
    if "://" in url:
        scheme, rest = url.split("://", 1)
        host, _, path = rest.partition("/")
        url = f"{scheme.lower()}://{host.lower()}" + (f"/{path}" if path else "")
    tag = "" if url in LEGACY_ENDPOINTS else url
    if cfg.extra:
        tag += "|extra=" + json.dumps(cfg.extra, sort_keys=True)
    return tag

log = logging.getLogger("hookforge.llm")
T = TypeVar("T", bound=BaseModel)


class ProviderError(Exception):
    """kind: rate_limit | quota | auth | bad_request | server | connection | bad_response | truncated | other.
    'quota' means the provider's quota or credit is used up: it is never retried, and after
    QUOTA_STOP of them in a row the client stops calling the model for the rest of the run."""
    def __init__(self, msg: str, retryable: bool = False, wait: float = 0.0, kind: str = "other"):
        super().__init__(msg)
        self.retryable = retryable
        self.wait = wait
        self.kind = kind


class NotConfigured(ProviderError):
    pass


@dataclass
class LLMResult:
    task: str
    ok: bool
    parsed: Optional[BaseModel] = None
    raw_text: str = ""
    error: str = ""
    attempts: int = 0
    cached: bool = False
    latency: float = 0.0
    usage: Dict[str, Any] = field(default_factory=dict)
    provider: str = ""
    model: str = ""


class Provider(ABC):
    name = "base"

    def __init__(self, cfg: ModelConfig):
        self.cfg = cfg

    @abstractmethod
    def complete(self, system: str, user: str, schema: Optional[Dict[str, Any]], schema_name: str) -> Tuple[str, Dict[str, Any]]:
        """Return (raw_text, usage). Raise ProviderError on failure."""


def extract_json(text: str) -> Any:
    """Tolerant JSON extraction: fenced blocks, leading prose, trailing commentary."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON object found in model output")
    s = min(starts)
    closer = "}" if t[s] == "{" else "]"
    e = t.rfind(closer)
    return json.loads(t[s:e + 1])


def schema_for(model: Type[BaseModel]) -> Dict[str, Any]:
    return model.model_json_schema()


class LLMClient:
    def __init__(self, cfg: ModelConfig, provider: Optional[Provider], cache_dir: Path, raw_dir: Optional[Path] = None,
                 prompt_set: str = "v1"):
        self.cfg = cfg
        self.provider = provider
        self.cache_dir = Path(cache_dir)
        self.raw_dir = Path(raw_dir) if raw_dir else None
        self.prompt_set = prompt_set
        self.calls = 0
        self.failures = 0
        self.cache_hits = 0
        self.usage_total: Dict[str, int] = {"input_tokens": 0, "output_tokens": 0}
        self._lock = threading.Lock()
        self._rate_lock = threading.Lock()
        self._next_slot = 0.0
        # Optional cap on NEW model calls (cache hits are free and never counted). None = no cap.
        self.max_new_calls: Optional[int] = None
        self.new_calls_started = 0
        self.budget_blocked = 0
        # quota handling: never switch model; stop calling this one and report what happened
        self.quota_streak = 0
        self.quota_exhausted = ""          # scrubbed provider message once the stop triggers
        self.skipped = 0
        self.coverage: Dict[str, Dict[str, Any]] = {}   # task -> ok / failed / skipped counts and items

    def _cover(self, task: str, outcome: str, item: str) -> None:
        with self._lock:
            c = self.coverage.setdefault(task, {"ok": 0, "failed": 0, "skipped": 0, "failed_items": [], "skipped_items": []})
            c[outcome] += 1
            if outcome != "ok":
                c[f"{outcome}_items"].append(item or task)

    def _throttle(self) -> None:
        """Space call starts evenly to respect a provider's requests-per-minute limit."""
        if not self.cfg.rpm:
            return
        with self._rate_lock:
            now = time.time()
            slot = max(now, self._next_slot)
            self._next_slot = slot + 60.0 / self.cfg.rpm
        if slot > now:
            time.sleep(slot - now)

    @property
    def enabled(self) -> bool:
        return self.provider is not None

    def label(self) -> str:
        return f"{self.cfg.provider}:{self.cfg.model}" if self.enabled else "rules"

    def _key(self, task: str, system: str, user: str, schema_name: str) -> str:
        h = hashlib.sha256()
        parts = [self.cfg.provider, self.cfg.model, str(self.cfg.temperature), self.cfg.effort, self.prompt_set,
                 task, schema_name, system, user]
        tag = endpoint_tag(self.cfg)
        if tag:                                   # absent for legacy endpoints -> identical keys to before
            parts.append("endpoint=" + tag)
        for part in parts:
            h.update(part.encode())
            h.update(b"\x00")
        return h.hexdigest()[:24]

    def _write_raw(self, task: str, key: str, payload: Dict[str, Any]) -> None:
        if not self.raw_dir:
            return
        d = self.raw_dir / task
        d.mkdir(parents=True, exist_ok=True)
        payload = {**payload, "error": scrub(payload["error"])} if payload.get("error") else payload
        (d / f"{payload.get('item', key)}__{key}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False))

    def structured(self, task: str, system: str, user: str, schema: Type[T], item: str = "") -> LLMResult:
        if not self.enabled:
            return LLMResult(task=task, ok=False, error="no model configured", provider="rules")
        # v1 runs keep their original key (schema name only) so the recorded run stays replayable;
        # from v2 the key also covers the schema content, so a changed schema can never be served stale replies.
        schema_tag = schema.__name__ if self.prompt_set == "v1" else \
            schema.__name__ + ":" + hashlib.sha256(json.dumps(schema.model_json_schema(), sort_keys=True).encode()).hexdigest()[:12]
        key = self._key(task, system, user, schema_tag)
        cache_file = self.cache_dir / f"{key}.json"
        tag = endpoint_tag(self.cfg)
        cached = json.loads(cache_file.read_text()) if cache_file.exists() else None
        if cached is not None and (cached.get("provider", self.cfg.provider) != self.cfg.provider or
                                   cached.get("model", self.cfg.model) != self.cfg.model or
                                   cached.get("endpoint", "") != tag):
            cached = None                         # recorded for another provider/model/endpoint: never reuse
        if cached is not None:
            try:
                parsed = schema.model_validate(extract_json(cached["raw_text"]))
                with self._lock:
                    self.cache_hits += 1
                self._write_raw(task, key, {**cached, "item": item or task, "served_from_cache": True})
                self._cover(task, "ok", item)
                return LLMResult(task=task, ok=True, parsed=parsed, raw_text=cached["raw_text"], cached=True,
                                 provider=self.cfg.provider, model=self.cfg.model, usage=cached.get("usage", {}))
            except Exception:
                cache_file.unlink(missing_ok=True)

        if self.quota_exhausted:
            with self._lock:
                self.skipped += 1
            self._cover(task, "skipped", item)
            return LLMResult(task=task, ok=False, error=f"not sent: model quota exhausted earlier in this run "
                             f"({self.quota_exhausted[:160]})", provider=self.cfg.provider, model=self.cfg.model)
        if self.max_new_calls is not None:
            with self._lock:
                if self.new_calls_started >= self.max_new_calls:
                    self.budget_blocked += 1
                    return LLMResult(task=task, ok=False, error=f"call budget of {self.max_new_calls} new calls reached",
                                     provider=self.cfg.provider, model=self.cfg.model)
                self.new_calls_started += 1
        json_schema = schema_for(schema)
        messages_user = user
        last_err = ""
        raw = ""
        usage: Dict[str, Any] = {}
        t0 = time.time()
        attempts = 0
        for attempt in range(1, self.cfg.max_retries + 2):
            attempts = attempt
            self._throttle()
            try:
                raw, usage = self.provider.complete(system, messages_user, json_schema, schema.__name__)
            except ProviderError as e:
                last_err = scrub(str(e))
                log.warning("task=%s item=%s attempt=%d provider error: %s", task, item, attempt, last_err[:200])
                if getattr(e, "kind", "") == "quota":
                    with self._lock:
                        self.quota_streak += 1
                        if self.quota_streak >= QUOTA_STOP and not self.quota_exhausted:
                            self.quota_exhausted = last_err[:300]
                            log.warning("model quota exhausted (%d in a row): no more calls to %s in this run",
                                        self.quota_streak, self.label())
                    break
                if not e.retryable or attempt > self.cfg.max_retries:
                    break
                time.sleep(e.wait or min(2 ** attempt, 30))
                continue
            try:
                parsed = schema.model_validate(extract_json(raw))
            except (ValueError, ValidationError) as e:
                last_err = f"invalid structured output: {str(e)[:600]}"
                log.warning("task=%s item=%s attempt=%d %s", task, item, attempt, last_err[:200])
                self._write_raw(task, key + f"_invalid{attempt}", {"task": task, "item": f"{item or task}_invalid{attempt}",
                                                                   "provider": self.cfg.provider, "model": self.cfg.model,
                                                                   "raw_text": raw, "error": last_err})
                # repair turn: show the model its own error once per attempt
                messages_user = (user + "\n\nYOUR PREVIOUS REPLY WAS REJECTED by the validator:\n" + last_err +
                                 "\nReturn ONLY one JSON object that satisfies the schema.")
                continue
            latency = time.time() - t0
            with self._lock:
                self.calls += 1
                self.quota_streak = 0
                for k in self.usage_total:
                    self.usage_total[k] += int(usage.get(k, 0) or 0)
            rec = {"task": task, "item": item or task, "provider": self.cfg.provider, "model": self.cfg.model,
                   "endpoint": tag, "prompt_set": self.prompt_set, "attempts": attempt, "latency_s": round(latency, 2), "usage": usage,
                   "raw_text": raw}
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(rec, ensure_ascii=False))
            self._write_raw(task, key, rec)
            self._cover(task, "ok", item)
            return LLMResult(task=task, ok=True, parsed=parsed, raw_text=raw, attempts=attempt, latency=latency,
                             usage=usage, provider=self.cfg.provider, model=self.cfg.model)
        with self._lock:
            self.failures += 1
        self._cover(task, "failed", item)
        self._write_raw(task, key + "_failed", {"task": task, "item": f"{item or task}_failed", "provider": self.cfg.provider,
                                                 "model": self.cfg.model, "raw_text": raw, "error": last_err})
        return LLMResult(task=task, ok=False, raw_text=raw, error=last_err, attempts=attempts,
                         provider=self.cfg.provider, model=self.cfg.model)

    def stats(self) -> Dict[str, Any]:
        return {"engine": self.label(), "calls": self.calls, "cache_hits": self.cache_hits, "failures": self.failures,
                "skipped_after_quota": self.skipped, "quota_exhausted": bool(self.quota_exhausted),
                **self.usage_total}
