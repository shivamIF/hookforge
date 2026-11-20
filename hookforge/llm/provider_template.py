"""Template: connect an API that is NOT OpenAI-compatible.

1. Copy this file somewhere importable (it can live outside the repo, e.g. private/kuku_provider.py
   with private/ on PYTHONPATH), rename the class and the registered name.
2. Implement `complete()`: send `system` + `user` to the API and return (text, usage).
   `text` must contain the JSON reply; HookForge parses and validates it against the schema,
   asks the model to repair invalid output, caches it and records it - you write none of that.
3. Point HookForge at it (environment or hookforge.toml only, never from the browser):
       HOOKFORGE_PROVIDER_MODULE=kuku_provider
       HOOKFORGE_PROVIDER=kuku_chat
       HOOKFORGE_MODEL=<model id>  HOOKFORGE_BASE_URL=<endpoint>  HOOKFORGE_API_KEY_ENV=KUKU_API_KEY

Rules every adapter follows:
  * Get the key with `self.cfg.key_for(url)` for the exact URL you call. It returns None for any host
    other than the one the key was configured for - send no key then.
  * Raise `ProviderError(msg, retryable=..., kind=...)` on failure; kinds: rate_limit (retryable),
    quota (quota/credit used up: never retried), auth, bad_request, server (retryable), connection
    (retryable), bad_response, truncated. Pass error text through `scrub()` first.
  * Never log, print or return the key.

This module is not imported by default, so the example below is never registered or called.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import httpx

from .base import Provider, ProviderError
from .keystore import scrub
from .providers import is_quota, register_provider


@register_provider("example_json_api")
class ExampleJSONAPIProvider(Provider):
    """Example for an API shaped like: POST {base_url}/generate {"model", "prompt", "system", "json_schema"}
    -> {"output": "<text>", "tokens": {"in": n, "out": n}}. Replace with the real request/response format."""

    def __init__(self, cfg, transport: Optional[httpx.BaseTransport] = None):
        super().__init__(cfg)
        self.http = httpx.Client(timeout=cfg.timeout, transport=transport)

    def complete(self, system: str, user: str, schema: Optional[Dict[str, Any]], schema_name: str) -> Tuple[str, Dict[str, Any]]:
        url = self.cfg.base_url.rstrip("/") + "/generate"
        headers = {"Content-Type": "application/json"}
        key = self.cfg.key_for(url)
        if key:
            headers[self.cfg.auth_header or "Authorization"] = f"{self.cfg.auth_scheme} {key}".strip()
        body = {"model": self.cfg.model, "system": system, "prompt": user, "max_output_tokens": self.cfg.max_tokens}
        if schema is not None:
            body["json_schema"] = schema
        try:
            r = self.http.post(url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ProviderError(f"connection error: {type(e).__name__}", retryable=True, kind="connection")
        head = scrub(r.text[:300])
        if r.status_code in (429, 402):
            if is_quota(r.status_code, r.text):
                raise ProviderError(f"quota exhausted: {head}", kind="quota")
            raise ProviderError("rate limited", retryable=True, wait=float(r.headers.get("retry-after", "20") or 20),
                                kind="rate_limit")
        if r.status_code in (401, 403):
            raise ProviderError(f"HTTP {r.status_code}: {head}", kind="auth")
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {head}", retryable=r.status_code >= 500,
                                kind="server" if r.status_code >= 500 else "bad_request")
        try:
            data = r.json()
            text = data["output"]
        except (ValueError, KeyError, TypeError):
            raise ProviderError(f"unexpected response shape: {head}", kind="bad_response")
        tok = data.get("tokens") or {}
        return text, {"input_tokens": tok.get("in", 0), "output_tokens": tok.get("out", 0)}
