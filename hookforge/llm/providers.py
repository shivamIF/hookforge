"""Concrete providers. Add a new backend by subclassing `Provider` and registering it
in `PROVIDERS` — nothing else in the codebase changes."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

import httpx

from ..config import ModelConfig
from .base import NotConfigured, Provider, ProviderError

JSON_INSTRUCTION = ("\n\nReply with a single JSON object only — no prose, no markdown fences. "
                    "It must validate against this JSON Schema:\n{schema}")


class AnthropicProvider(Provider):
    """Claude via the official Anthropic SDK."""
    name = "anthropic"

    def __init__(self, cfg: ModelConfig):
        super().__init__(cfg)
        try:
            import anthropic  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise NotConfigured("pip install anthropic") from e
        import anthropic
        self._anthropic = anthropic
        kwargs: Dict[str, Any] = {"max_retries": 0, "timeout": cfg.timeout}
        if cfg.key():
            kwargs["api_key"] = cfg.key()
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
            wait = float(e.response.headers.get("retry-after", "20") or 20)
            raise ProviderError(f"rate limited: {e.message}", retryable=True, wait=wait)
        except a.BadRequestError as e:
            if schema is not None and self.cfg.structured == "json_schema" and "format" in str(e.message).lower():
                # model/endpoint without native structured output: degrade once to prompt mode
                self.cfg.structured = "prompt"
                return self.complete(system, user, schema, schema_name)
            raise ProviderError(f"bad request: {e.message}")
        except (a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError) as e:
            raise ProviderError(f"{type(e).__name__}: {e.message}")
        except a.APIStatusError as e:
            raise ProviderError(f"API status {e.status_code}: {e.message}", retryable=e.status_code >= 500 or e.status_code == 529)
        except a.APIConnectionError as e:
            raise ProviderError(f"connection error: {e}", retryable=True)
        if msg.stop_reason == "refusal":
            raise ProviderError("model refused the request")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        if msg.stop_reason == "max_tokens":
            raise ProviderError("output truncated at max_tokens", retryable=False)
        usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
        return text, usage


class OpenAICompatProvider(Provider):
    """Any /chat/completions endpoint: OpenAI, Groq, OpenRouter, Together, Gemini's
    OpenAI-compatible endpoint, Ollama, vLLM, LM Studio ..."""
    name = "openai_compat"

    def __init__(self, cfg: ModelConfig):
        super().__init__(cfg)
        if not cfg.base_url:
            cfg.base_url = "https://api.openai.com/v1"
        self.http = httpx.Client(timeout=cfg.timeout)

    def complete(self, system, user, schema, schema_name) -> Tuple[str, Dict[str, Any]]:
        body: Dict[str, Any] = {"model": self.cfg.model, "max_tokens": self.cfg.max_tokens,
                                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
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
        headers = {"Content-Type": "application/json"}
        if self.cfg.key():
            headers["Authorization"] = f"Bearer {self.cfg.key()}"
        try:
            r = self.http.post(self.cfg.base_url.rstrip("/") + "/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ProviderError(f"connection error: {e}", retryable=True)
        if r.status_code == 429:
            raise ProviderError("rate limited", retryable=True, wait=float(r.headers.get("retry-after", "20") or 20))
        if r.status_code == 400 and schema is not None and self.cfg.structured == "json_schema":
            self.cfg.structured = "json_object"   # endpoint lacks json_schema support: degrade once
            return self.complete(system, user, schema, schema_name)
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}", retryable=r.status_code >= 500)
        data = r.json()
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError):
            raise ProviderError(f"unexpected response shape: {str(data)[:300]}")
        if choice.get("finish_reason") == "length":
            raise ProviderError("output truncated at max_tokens")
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


PROVIDERS = {"anthropic": AnthropicProvider, "openai_compat": OpenAICompatProvider}


def build_provider(cfg: ModelConfig) -> Optional[Provider]:
    if not cfg.enabled:
        return None
    if cfg.provider not in PROVIDERS:
        raise NotConfigured(f"unknown provider '{cfg.provider}'. Known: {', '.join(PROVIDERS)} or 'none'.")
    if not cfg.model:
        raise NotConfigured("HOOKFORGE_MODEL is not set.")
    return PROVIDERS[cfg.provider](cfg)
