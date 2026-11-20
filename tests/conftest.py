"""Test-wide safety: never load real API keys from private/.env or .env, and never read the
user's saved model settings or remembered keys."""
import os
import tempfile

os.environ["HOOKFORGE_SKIP_DOTENV"] = "1"
_tmp = tempfile.mkdtemp(prefix="hookforge-tests-")
os.environ.setdefault("HOOKFORGE_MODEL_SETTINGS", os.path.join(_tmp, "model_settings.json"))
os.environ.setdefault("HOOKFORGE_KEYS_FILE", os.path.join(_tmp, "model_keys.json"))
for _k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(_k, None)
