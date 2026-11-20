"""Runtime configuration. The model is chosen here — never in business logic.

Precedence: explicit overrides > environment variables > hookforge.toml > defaults.

    HOOKFORGE_PROVIDER   none | anthropic | openai_compat
    HOOKFORGE_MODEL      e.g. claude-opus-5-5, gemini-2.5-flash, llama-3.3-70b-versatile
    HOOKFORGE_BASE_URL   for openai_compat (Groq, OpenRouter, Gemini, Ollama, vLLM, OpenAI ...)
    HOOKFORGE_API_KEY_ENV  name of the env var holding the key (default per provider)
    HOOKFORGE_STRUCTURED   json_schema | json_object | prompt
    HOOKFORGE_AUTH_HEADER / HOOKFORGE_AUTH_SCHEME / HOOKFORGE_TOKEN_PARAM   endpoint options (openai_compat)
    HOOKFORGE_PROVIDER_MODULE  module(s) to import that register extra providers (env / toml only)
    HOOKFORGE_MODEL_SETTINGS   file with the UI's saved, non-secret model profiles (default private/model_settings.json)

Provider presets (hookforge/llm/presets.json) can be used as provider names: gemini, groq,
openrouter, ollama, custom, anthropic, none. When HOOKFORGE_PROVIDER is set, the environment
wins and the UI's saved choice is ignored ("locked").
"""
from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, Optional

try:  # py3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai_compat": "OPENAI_API_KEY"}


@dataclass
class ModelConfig:
    provider: str = "none"
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    temperature: Optional[float] = None     # None = provider default (some models reject it)
    max_tokens: int = 8000
    effort: str = ""                        # anthropic output_config.effort, if set
    structured: str = "json_schema"         # json_schema | json_object | prompt
    timeout: float = 180.0
    max_retries: int = 3
    concurrency: int = 4
    rpm: int = 0                            # client-side requests/minute cap (0 = none); free tiers need this
    extra: Dict[str, Any] = field(default_factory=dict)
    auth_header: str = "Authorization"      # openai_compat: header that carries the key
    auth_scheme: str = "Bearer"             # prefix before the key ("" = the bare key)
    token_param: str = "max_tokens"         # body field for the output limit ("" = omit)
    profile: str = ""                       # preset/profile id (gemini, custom, ...) - selects a UI-entered key
    key_host: str = ""                      # host the key is bound to; a key is never sent to another host

    @property
    def enabled(self) -> bool:
        return self.provider not in ("", "none", "rules")

    def key(self) -> Optional[str]:
        from .llm.keystore import resolve_key
        return resolve_key(self)[0]

    def key_for(self, url: str) -> Optional[str]:
        """The key, but only when `url` is on the host the key was configured for."""
        from .llm.keystore import host_of, resolve_key
        key, host, _ = resolve_key(self)
        if key and host and host_of(url, self.provider) == host:
            return key
        return None

    def public(self) -> Dict[str, Any]:
        from .llm.keystore import resolve_key
        d = asdict(self)
        _, _, source = resolve_key(self) if self.enabled else (None, "", "")
        d["api_key_present"] = bool(source)
        d["api_key_source"] = source
        return d


@dataclass
class Settings:
    model: ModelConfig = field(default_factory=ModelConfig)
    runs_dir: Path = ROOT / "private" / "runs"
    cache_dir: Path = ROOT / "private" / "cache"
    feedback_file: Path = ROOT / "private" / "feedback.json"
    spoiler_mode: str = "balanced"          # conservative | balanced | aggressive
    max_judge: int = 40                     # candidates sent to the LLM judge
    prompt_set: str = "v2"                  # frozen prompt templates; "v1" replays the original recorded run


def load_settings(overrides: Optional[Dict[str, Any]] = None, toml_path: Optional[Path] = None) -> Settings:
    for env_file in (ROOT / "private" / ".env", ROOT / ".env"):   # git-ignored; keys never live in code or toml
        if os.environ.get("HOOKFORGE_SKIP_DOTENV") == "1":          # tests: never load real keys
            break
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    s = Settings()
    toml_path = toml_path or Path(os.environ.get("HOOKFORGE_CONFIG", ROOT / "hookforge.toml"))
    data: Dict[str, Any] = {}
    if tomllib and toml_path.exists():
        data = tomllib.loads(toml_path.read_text())
    from .llm import keystore
    _import_provider_modules(os.environ.get("HOOKFORGE_PROVIDER_MODULE") or data.get("provider_module")
                             or data.get("model", {}).get("provider_module", ""))
    mdata = dict(data.get("model", {}))
    mdata.pop("provider_module", None)
    for secret in ("api_key", "key"):
        if mdata.pop(secret, None) is not None:
            logging.getLogger("hookforge").warning("ignored '%s' in the config file: keys are never read from files "
                                                   "in the repo; use an environment variable or the UI", secret)
    saved = {"active": "", "profiles": {}}
    if not os.environ.get("HOOKFORGE_PROVIDER") and os.environ.get("HOOKFORGE_PUBLIC_DEMO") != "1":
        saved = keystore.load_profiles()           # the UI's saved choice (no keys in it)
        if saved.get("active"):
            try:
                mdata = keystore.profile_config(saved["active"], saved["profiles"].get(saved["active"]))
            except KeyError:
                pass
    env_map = {"provider": "HOOKFORGE_PROVIDER", "model": "HOOKFORGE_MODEL", "base_url": "HOOKFORGE_BASE_URL",
               "api_key_env": "HOOKFORGE_API_KEY_ENV", "structured": "HOOKFORGE_STRUCTURED",
               "effort": "HOOKFORGE_EFFORT", "concurrency": "HOOKFORGE_CONCURRENCY", "max_tokens": "HOOKFORGE_MAX_TOKENS",
               "rpm": "HOOKFORGE_RPM", "extra": "HOOKFORGE_EXTRA_JSON"}
    for k, env in env_map.items():
        if os.environ.get(env):
            mdata[k] = os.environ[env]
    mdata = _expand_preset(mdata, saved)
    if not mdata.get("key_host"):
        mdata["key_host"] = keystore.host_of(mdata.get("base_url", ""), mdata.get("provider", ""))
    ov = {k[6:]: v for k, v in (overrides or {}).items() if k.startswith("model.") and v not in (None, "")}
    if ov.get("provider") and ov["provider"] != mdata.get("provider") and ov["provider"] != mdata.get("profile"):
        # a different provider for this run: start from that provider's own defaults (never the configured key's host)
        new = _expand_preset({"provider": ov["provider"]}, saved)
        new.setdefault("key_host", keystore.DEFAULT_HOSTS.get(new["provider"], ""))
        if "profile" not in new:
            new.update(api_key_env="", profile="", key_host=keystore.DEFAULT_HOSTS.get(new["provider"], ""))
        mdata = new
    mdata.update({k: v for k, v in ov.items() if k != "provider"})
    names = {f.name: f.type for f in fields(ModelConfig)}
    for k, v in mdata.items():
        if k in names:
            cur = getattr(s.model, k)
            if isinstance(cur, int) and not isinstance(cur, bool):
                v = int(v)
            elif isinstance(cur, dict) and isinstance(v, str):
                import json as _json
                v = _json.loads(v)
            setattr(s.model, k, v)
    for k in ("spoiler_mode", "max_judge", "prompt_set"):
        v = (overrides or {}).get(k) or os.environ.get("HOOKFORGE_" + k.upper()) or data.get(k)
        if v not in (None, ""):
            setattr(s, k, type(getattr(s, k))(v))
    for k in ("runs_dir", "cache_dir", "feedback_file"):
        v = os.environ.get("HOOKFORGE_" + k.upper()) or data.get(k)
        if v:
            setattr(s, k, Path(v))
    return s


def _expand_preset(mdata: Dict[str, Any], saved: Dict) -> Dict[str, Any]:
    """`provider = "gemini"` (or any preset id) -> the preset's provider, endpoint and key variable."""
    from .llm import keystore
    pid = mdata.get("provider", "")
    if pid in ("", "openai_compat") or mdata.get("profile") == pid:
        return mdata
    try:
        base = keystore.profile_config(pid, saved.get("profiles", {}).get(pid))
    except KeyError:
        return mdata
    explicit = {k: v for k, v in mdata.items() if k != "provider" and v not in (None, "")}
    if explicit.get("base_url") and keystore.host_of(explicit["base_url"]) != base["key_host"]:
        base["key_host"] = keystore.host_of(explicit["base_url"])
    return {**base, **explicit}


def _import_provider_modules(spec: str) -> None:
    """Import modules that register extra providers (see hookforge/llm/provider_template.py)."""
    import importlib
    for name in [x.strip() for x in str(spec or "").split(",") if x.strip()]:
        importlib.import_module(name)
