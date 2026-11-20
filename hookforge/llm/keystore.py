"""API keys and non-secret model profiles for the local workspace.

Keys
  * Entered in the UI they are kept in this server process's memory until the server
    restarts ("session" keys). They are never sent back to the browser.
  * "Remember on this computer" also writes them to a git-ignored, owner-only (0600) file.
  * Keys from environment variables keep working.
  * Every key is bound to the host it was configured for; `key_for(url)` returns nothing
    for any other host, so changing an endpoint can never send a key somewhere new.
  * `scrub()` removes every known key value from text (logs, errors, manifests, exports).

Profiles
  Non-secret choices (provider, model, endpoint, auth header names) per provider, plus
  which one is active, live in a git-ignored JSON file. They never contain a key.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]       # repo root (no import of config: avoids a cycle)

PRESETS_FILE = Path(__file__).resolve().parent / "presets.json"
DEFAULT_HOSTS = {"anthropic": "api.anthropic.com", "openai_compat": "api.openai.com"}
REDACTED = "[redacted]"


def host_of(url: str, provider: str = "") -> str:
    """Lower-case host[:port] of an endpoint; the provider's default host when the URL is empty."""
    if not url:
        return DEFAULT_HOSTS.get(provider, "")
    p = urlparse(url if "://" in url else "https://" + url)
    return (p.hostname or "").lower() + (f":{p.port}" if p.port else "")


def presets() -> Dict:
    return json.loads(PRESETS_FILE.read_text())


def _settings_path() -> Path:
    return Path(os.environ.get("HOOKFORGE_MODEL_SETTINGS") or ROOT / "private" / "model_settings.json")


def _keys_path() -> Path:
    return Path(os.environ.get("HOOKFORGE_KEYS_FILE") or ROOT / "private" / "model_keys.json")


class KeyStore:
    """Process-wide store of UI-entered keys: profile -> (key, host, remembered)."""

    def __init__(self):
        self._keys: Dict[str, Tuple[str, str, bool]] = {}
        self._lock = threading.Lock()
        self._loaded_from: Optional[Path] = None

    def _load_remembered(self) -> None:
        path = _keys_path()
        if self._loaded_from == path or os.environ.get("HOOKFORGE_PUBLIC_DEMO") == "1":
            return
        self._loaded_from = path
        if path.exists():
            try:
                for prof, rec in json.loads(path.read_text()).items():
                    if rec.get("key") and prof not in self._keys:
                        self._keys[prof] = (rec["key"], rec.get("host", ""), True)
            except (OSError, ValueError):
                logging.getLogger("hookforge").warning("could not read remembered model keys file")

    def _save_remembered(self) -> None:
        path = _keys_path()
        data = {p: {"key": k, "host": h} for p, (k, h, rem) in self._keys.items() if rem}
        if not data:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.chmod(path, 0o600)

    def set(self, profile: str, key: str, host: str, remember: bool = False) -> None:
        with self._lock:
            self._load_remembered()
            self._keys[profile] = (key, host, remember)
            self._save_remembered()

    def clear(self, profile: str) -> None:
        with self._lock:
            self._load_remembered()
            self._keys.pop(profile, None)
            self._save_remembered()

    def get(self, profile: str) -> Optional[Tuple[str, str, bool]]:
        with self._lock:
            self._load_remembered()
            return self._keys.get(profile)

    def values(self):
        with self._lock:
            self._load_remembered()
            return [k for k, _, _ in self._keys.values()]

    def reset(self) -> None:  # tests
        with self._lock:
            self._keys.clear()
            self._loaded_from = None


STORE = KeyStore()


def resolve_key(cfg) -> Tuple[Optional[str], str, str]:
    """(key, bound host, source) for a ModelConfig. Source: session | remembered | environment | ''."""
    if cfg.profile:
        rec = STORE.get(cfg.profile)
        if rec:
            return rec[0], rec[1], "remembered" if rec[2] else "session"
    env = cfg.api_key_env or {"anthropic": "ANTHROPIC_API_KEY", "openai_compat": "OPENAI_API_KEY"}.get(cfg.provider, "")
    if env and os.environ.get(env):
        return os.environ[env], cfg.key_host or host_of(cfg.base_url, cfg.provider), "environment"
    return None, "", ""


def known_secrets():
    vals = set(STORE.values())
    names = {"GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"}
    try:
        names |= {p.get("api_key_env") for p in presets()["providers"].values() if p.get("api_key_env")}
    except (OSError, ValueError):
        pass
    names |= {v for k, v in os.environ.items() if k == "HOOKFORGE_API_KEY_ENV"}
    vals |= {os.environ[n] for n in names if os.environ.get(n)}
    return [v for v in vals if v and len(v) >= 4]


def scrub(text):
    """Remove every known key value from a string (or from strings nested in dicts/lists)."""
    if isinstance(text, str):
        for v in known_secrets():
            if v in text:
                text = text.replace(v, REDACTED)
        return text
    if isinstance(text, dict):
        return {k: scrub(v) for k, v in text.items()}
    if isinstance(text, list):
        return [scrub(v) for v in text]
    return text


_factory_installed = False


def install_log_redaction() -> None:
    """Scrub key values from every log record created anywhere in the process."""
    global _factory_installed
    if _factory_installed:
        return
    old = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        rec = old(*args, **kwargs)
        try:
            msg = rec.getMessage()
            clean = scrub(msg)
            if clean != msg:
                rec.msg, rec.args = clean, ()
        except Exception:
            pass
        return rec

    logging.setLogRecordFactory(factory)
    _factory_installed = True


# ------------------------------------------------------------------ non-secret profiles

def load_profiles() -> Dict:
    path = _settings_path()
    if path.exists():
        try:
            d = json.loads(path.read_text())
            d.setdefault("profiles", {})
            return d
        except ValueError:
            logging.getLogger("hookforge").warning("model settings file is not valid JSON; ignoring it")
    return {"active": "", "profiles": {}}


def save_profiles(d: Dict) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {"active": d.get("active", ""), "profiles": {k: {f: v for f, v in p.items() if "key" != f and f != "api_key"}
                                                         for k, p in d.get("profiles", {}).items()}}
    path.write_text(json.dumps(clean, indent=2))


def profile_config(pid: str, saved: Optional[Dict] = None) -> Dict:
    """Model settings for one profile: the preset, overlaid with the saved non-secret choices."""
    pr = presets()["providers"].get(pid)
    if pr is None:
        raise KeyError(pid)
    saved = saved or {}
    out = {"provider": pr["provider"], "base_url": pr.get("base_url", ""), "api_key_env": pr.get("api_key_env", ""),
           "structured": pr.get("structured", "json_schema"), "model": pr.get("default_model", ""),
           "profile": pid}
    for k in ("rpm", "auth_header", "auth_scheme", "token_param"):
        if pr.get(k) not in (None, ""):
            out[k] = pr[k]
    editable = set(pr.get("editable", []))
    for k, v in saved.items():
        if k == "model" or k in editable:
            out[k] = v
    if pid != "none" and out["model"]:
        m = next((m for m in pr.get("models", []) if m["id"] == out["model"]), None)
        if m and m.get("structured") and "structured" not in saved:
            out["structured"] = m["structured"]
    out["key_host"] = host_of(out.get("base_url", ""), out["provider"])
    return out
