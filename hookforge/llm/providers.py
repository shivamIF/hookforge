"""Concrete providers. Add a new backend by subclassing `Provider` and decorating it with
`@register_provider("name")` (see provider_template.py) — nothing else in the codebase changes.
Keys are attached only for the host they were configured for (`cfg.key_for(url)`), and
provider error text is scrubbed of key values before it goes anywhere."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

import httpx

from ..config import ModelConfig
from .base import NotConfigured, Provider, ProviderError
from .keystore import scrub

PROVIDERS: Dict[str, type] = {}


def register_provider(name: str):
    """Class decorator: make a Provider subclass available as `provider = "<name>"`."""
    def deco(cls):
        cls.name = name
        PROVIDERS[name] = cls
        return cls
    return deco


QUOTA_MARKERS = ("insufficient_quota", "quota exceeded", "exceeded your current quota", "per day", "perday", "per_day",
                 "daily limit", "credit balance", "billing", "payment required", "insufficient credits", "out of credits")


def is_quota(status: int, text: str) -> bool:
    """Quota/billing exhaustion (won't recover by retrying soon) vs a per-minute rate limit."""
    t = (text or "").lower()
    if status == 402:
        return True
    if any(m in t for m in ("per minute", "perminute", "per_minute", "requests per min", "tokens per min")):
        return False                       # e.g. Gemini's per-minute 429s also say "exceeded your current quota"
    return any(m in t for m in QUOTA_MARKERS)

JSON_INSTRUCTION = ("\n\nReply with a single JSON object only — no prose, no markdown fences. "
                    "It must validate against this JSON Schema:\n{schema}")


@register_provider("anthropic")
class AnthropicProvider(Provider):
    """Claude via the official Anthropic SDK."""

    def __init__(self, cfg: ModelConfig):
        super().__init__(cfg)
        try:
            import anthropic  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise NotConfigured("pip install anthropic") from e
        import anthropic
        self._anthropic = anthropic
        kwargs: Dict[str, Any] = {"max_retries": 0, "timeout": cfg.timeout}
        key = cfg.key_for(cfg.base_url or "https://api.anthropic.com")
        if key:
            kwargs["api_key"] = key
        else:
            kwargs["api_key"] = "not-configured"     # never let the SDK fall back to a key for some other host
        if cfg.base_url:
            kwargs["base_url"] = cfg.base_url
        self.client = anthropic.Anthropic(**kwargs)

    def complete(self, system, user, schema, schema_name) -> Tuple[str, Dict[str, Any]]:
        a = self._anthropic
        params: Dict[str, Any] = {"model": self.cfg.model, "max_tokens": self.cfg.max_tokens, "system": system,
                                  "messages": [{"role": "user", "content": user}]}
        if self.cfg.effort:
            params["output_config"] = {"effort": self.cfg.effort}
        if self.cfg.temperature is not None:
            params["temperature"] = self.cfg.temperature
        if schema is not None:
            # 'json_schema' uses the API's structured output; 'prompt' embeds the schema in the prompt.
            if self.cfg.structured == "json_schema":
                params.setdefault("output_config", {})["format"] = {"type": "json_schema", "schema": _strict(schema)}
            else:
                params["messages"][0]["content"] = user + JSON_INSTRUCTION.format(schema=json.dumps(schema))
        try:
            with self.client.messages.stream(**params) as stream:
                msg = stream.get_final_message()
        except a.RateLimitError as e:
            if is_quota(429, str(e.message)):
                raise ProviderError(scrub(f"quota exhausted: {e.message}"), kind="quota")
            wait = float(e.response.headers.get("retry-after", "20") or 20)
            raise ProviderError(scrub(f"rate limited: {e.message}"), retryable=True, wait=wait, kind="rate_limit")
        except a.BadRequestError as e:
            if is_quota(400, str(e.message)):
                raise ProviderError(scrub(f"quota exhausted: {e.message}"), kind="quota")
            if schema is not None and self.cfg.structured == "json_schema" and "format" in str(e.message).lower():
                # model/endpoint without native structured output: degrade once to prompt mode
                self.cfg.structured = "prompt"
                return self.complete(system, user, schema, schema_name)
            raise ProviderError(scrub(f"bad request: {e.message}"), kind="bad_request")
        except (a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError) as e:
            raise ProviderError(scrub(f"{type(e).__name__}: {e.message}"), kind="auth")
        except a.APIStatusError as e:
            if is_quota(e.status_code, str(e.message)):
                raise ProviderError(scrub(f"quota exhausted: {e.message}"), kind="quota")
            raise ProviderError(scrub(f"API status {e.status_code}: {e.message}"),
                                retryable=e.status_code >= 500 or e.status_code == 529, kind="server")
        except a.APIConnectionError as e:
            raise ProviderError(scrub(f"connection error: {e}"), retryable=True, kind="connection")
        if msg.stop_reason == "refusal":
            raise ProviderError("model refused the request")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        if msg.stop_reason == "max_tokens":
            raise ProviderError("output truncated at max_tokens", retryable=False)
        usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
        return text, usage


@register_provider("openai_compat")
class OpenAICompatProvider(Provider):
    """Any /chat/completions endpoint: OpenAI, Groq, OpenRouter, Together, Gemini's
    OpenAI-compatible endpoint, Ollama, vLLM, LM Studio, a company gateway ..."""

    def __init__(self, cfg: ModelConfig, transport: Optional[httpx.BaseTransport] = None):
        super().__init__(cfg)
        if not cfg.base_url:
            cfg.base_url = "https://api.openai.com/v1"
        self.http = httpx.Client(timeout=cfg.timeout, transport=transport)

    def complete(self, system, user, schema, schema_name) -> Tuple[str, Dict[str, Any]]:
        body: Dict[str, Any] = {"model": self.cfg.model,
                                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.cfg.token_param:
            body[self.cfg.token_param] = self.cfg.max_tokens
        if self.cfg.temperature is not None:
            body["temperature"] = self.cfg.temperature
        if schema is not None:
            if self.cfg.structured == "json_schema":
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": schema_name, "schema": schema, "strict": False}}
            elif self.cfg.structured == "json_object":
                body["response_format"] = {"type": "json_object"}
            if self.cfg.structured != "json_schema":
                body["messages"][1]["content"] = user + JSON_INSTRUCTION.format(schema=json.dumps(schema))
        body.update(self.cfg.extra or {})
        url = self.cfg.base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        key = self.cfg.key_for(url)                 # None unless url is on the key's own host
        if key:
            headers[self.cfg.auth_header or "Authorization"] = f"{self.cfg.auth_scheme} {key}".strip()
        try:
            r = self.http.post(url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ProviderError(scrub(f"connection error: {type(e).__name__}"), retryable=True, kind="connection")
        text_head = scrub(r.text[:300])
        if r.status_code in (429, 402) or (r.status_code in (400, 403) and is_quota(r.status_code, r.text)):
            if is_quota(r.status_code, r.text):
                raise ProviderError(f"quota exhausted (HTTP {r.status_code}): {text_head}", kind="quota")
            raise ProviderError("rate limited", retryable=True, wait=float(r.headers.get("retry-after", "20") or 20),
                                kind="rate_limit")
        if r.status_code == 400 and schema is not None and self.cfg.structured == "json_schema":
            self.cfg.structured = "json_object"   # endpoint lacks json_schema support: degrade once
            return self.complete(system, user, schema, schema_name)
        if r.status_code in (401, 403, 404):
            raise ProviderError(f"HTTP {r.status_code}: {text_head}", kind="auth")
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {text_head}", retryable=r.status_code >= 500,
                                kind="server" if r.status_code >= 500 else "bad_request")
        try:
            data = r.json()
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderError(f"unexpected response shape: {text_head}", kind="bad_response")
        if choice.get("finish_reason") == "length":
            raise ProviderError("output truncated at max_tokens", kind="truncated")
        u = data.get("usage") or {}
        return text, {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0)}


def _strict(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Anthropic structured outputs want additionalProperties:false on objects."""
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node.setdefault("additionalProperties", False)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    s = json.loads(json.dumps(schema))
    walk(s)
    return s


def build_provider(cfg: ModelConfig) -> Optional[Provider]:
    if not cfg.enabled:
        return None
    if cfg.provider not in PROVIDERS:
        raise NotConfigured(f"unknown provider '{cfg.provider}'. Known: {', '.join(sorted(PROVIDERS))} or 'none' "
                            f"(add one with @register_provider and HOOKFORGE_PROVIDER_MODULE).")
    if not cfg.model:
        raise NotConfigured("HOOKFORGE_MODEL is not set.")
    return PROVIDERS[cfg.provider](cfg)
