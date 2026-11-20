"""Runtime configuration. The model is chosen here — never in business logic.

Precedence: explicit overrides > environment variables > hookforge.toml > defaults.

    HOOKFORGE_PROVIDER   none | anthropic | openai_compat
    HOOKFORGE_MODEL      e.g. claude-opus-5-5, gemini-2.5-flash, llama-3.3-70b-versatile
    HOOKFORGE_BASE_URL   for openai_compat (Groq, OpenRouter, Gemini, Ollama, vLLM, OpenAI ...)
    HOOKFORGE_API_KEY_ENV  name of the env var holding the key (default per provider)
    HOOKFORGE_STRUCTURED   json_schema | json_object | prompt
"""
from __future__ import annotations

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

    @property
    def enabled(self) -> bool:
        return self.provider not in ("", "none", "rules")

    def key(self) -> Optional[str]:
        env = self.api_key_env or DEFAULT_KEY_ENV.get(self.provider, "")
        return os.environ.get(env) if env else None

    def public(self) -> Dict[str, Any]:
        d = asdict(self)
        d["api_key_present"] = bool(self.key()) if self.enabled else False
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
    mdata = dict(data.get("model", {}))
    env_map = {"provider": "HOOKFORGE_PROVIDER", "model": "HOOKFORGE_MODEL", "base_url": "HOOKFORGE_BASE_URL",
               "api_key_env": "HOOKFORGE_API_KEY_ENV", "structured": "HOOKFORGE_STRUCTURED",
               "effort": "HOOKFORGE_EFFORT", "concurrency": "HOOKFORGE_CONCURRENCY", "max_tokens": "HOOKFORGE_MAX_TOKENS",
               "rpm": "HOOKFORGE_RPM", "extra": "HOOKFORGE_EXTRA_JSON"}
    for k, env in env_map.items():
        if os.environ.get(env):
            mdata[k] = os.environ[env]
    for k, v in (overrides or {}).items():
        if k.startswith("model.") and v not in (None, ""):
            mdata[k[6:]] = v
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
