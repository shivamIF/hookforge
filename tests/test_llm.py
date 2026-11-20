"""Model integration: config switching, provider interface, cache isolation, quota handling, key safety.
Every HTTP call goes to httpx.MockTransport - nothing leaves the machine."""
import json
import logging

import httpx
import pytest

from hookforge.config import ModelConfig, load_settings
from hookforge.intel.llm_stages import BriefOut
from hookforge.llm import keystore
from hookforge.llm.base import LLMClient, ProviderError
from hookforge.llm.providers import PROVIDERS, OpenAICompatProvider, build_provider, is_quota

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
FAKE = "sk-test-FAKEKEY-1234567890"
GOOD = '{"characters": ["Elena"], "max_spoiler_level": 2}'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for k in ("HOOKFORGE_PROVIDER", "HOOKFORGE_MODEL", "HOOKFORGE_BASE_URL", "HOOKFORGE_API_KEY_ENV", "HOOKFORGE_PUBLIC_DEMO",
              "HOOKFORGE_PROVIDER_MODULE", "HOOKFORGE_CONFIG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOOKFORGE_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("HOOKFORGE_MODEL_SETTINGS", str(tmp_path / "model_settings.json"))
    monkeypatch.setenv("HOOKFORGE_KEYS_FILE", str(tmp_path / "model_keys.json"))
    for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "KUKU_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    keystore.STORE.reset()
    yield
    keystore.STORE.reset()


def mock(handler):
    seen = []

    def h(req):
        seen.append(req)
        return handler(req)
    return httpx.MockTransport(h), seen


def ok_reply(text=GOOD, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 7, "completion_tokens": 3}})


def compat(cfg, handler):
    t, seen = mock(handler)
    return OpenAICompatProvider(cfg, transport=t), seen


# ------------------------------------------------------------------ configuration switching

def test_code_default_stays_rules_only():
    assert ModelConfig().provider == "none"
    assert load_settings().model.provider == "none"


def test_gemini_preset_matches_legacy_config(monkeypatch):
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "gemini")
    m = load_settings().model
    assert (m.provider, m.model, m.base_url, m.api_key_env, m.rpm) == \
        ("openai_compat", "gemini-3.5-flash-lite", GEMINI, "GEMINI_API_KEY", 14)
    assert m.key_host == "generativelanguage.googleapis.com"


def test_saved_ui_profile_is_used_unless_environment_locks(monkeypatch):
    keystore.save_profiles({"active": "custom", "profiles": {"custom": {"base_url": "https://llm.kuku.example/v1", "model": "kuku-large",
                                                                         "auth_header": "x-api-key", "auth_scheme": ""}}})
    m = load_settings().model
    assert (m.provider, m.model, m.base_url, m.auth_header, m.auth_scheme, m.key_host) == \
        ("openai_compat", "kuku-large", "https://llm.kuku.example/v1", "x-api-key", "", "llm.kuku.example")
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")            # environment wins (tests, public demo, sample server)
    assert load_settings().model.provider == "none"


def test_switching_profiles_keeps_each_profiles_settings():
    keystore.save_profiles({"active": "gemini", "profiles": {"gemini": {"model": "gemini-3.6-flash"},
                                                             "custom": {"base_url": "https://llm.kuku.example/v1", "model": "kuku-large"}}})
    assert load_settings().model.model == "gemini-3.6-flash"
    d = keystore.load_profiles(); d["active"] = "custom"; keystore.save_profiles(d)
    assert load_settings().model.model == "kuku-large"
    d["active"] = "gemini"; keystore.save_profiles(d)
    assert load_settings().model.model == "gemini-3.6-flash"


def test_custom_endpoint_via_environment(monkeypatch):
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "openai_compat")
    monkeypatch.setenv("HOOKFORGE_MODEL", "big-model")
    monkeypatch.setenv("HOOKFORGE_BASE_URL", "https://gw.example.com/v1")
    monkeypatch.setenv("HOOKFORGE_API_KEY_ENV", "KUKU_API_KEY")
    monkeypatch.setenv("HOOKFORGE_AUTH_HEADER", "x-api-key")
    m = load_settings().model
    assert (m.base_url, m.api_key_env, m.key_host) == ("https://gw.example.com/v1", "KUKU_API_KEY", "gw.example.com")


def test_unknown_provider_is_a_clear_error():
    with pytest.raises(Exception) as e:
        build_provider(ModelConfig(provider="nope", model="x"))
    assert "unknown provider" in str(e.value) and "register_provider" in str(e.value)


def test_key_in_config_file_is_ignored(tmp_path, monkeypatch, caplog):
    toml = tmp_path / "hf.toml"
    toml.write_text('[model]\nprovider = "gemini"\napi_key = "AIza-should-not-be-read"\n')
    monkeypatch.setenv("HOOKFORGE_CONFIG", str(toml))
    with caplog.at_level(logging.WARNING):
        m = load_settings().model
    has_key = m.key() is not None               # never let an assertion print a key value
    assert not has_key and "ignored 'api_key'" in caplog.text


# ------------------------------------------------------------------ provider interface (mocked HTTP)

def test_openai_compat_request_shape_and_custom_auth(monkeypatch):
    monkeypatch.setenv("KUKU_API_KEY", FAKE)
    cfg = ModelConfig(provider="openai_compat", model="m1", base_url="https://gw.example.com/v1", api_key_env="KUKU_API_KEY",
                      auth_header="x-api-key", auth_scheme="", token_param="max_completion_tokens", key_host="gw.example.com")
    p, seen = compat(cfg, lambda r: ok_reply())
    text, usage = p.complete("sys", "user", BriefOut.model_json_schema(), "BriefOut")
    req = seen[0]
    body = json.loads(req.content)
    assert str(req.url) == "https://gw.example.com/v1/chat/completions"
    assert req.headers["x-api-key"] == FAKE and "authorization" not in req.headers
    assert body["max_completion_tokens"] == 8000 and "max_tokens" not in body
    assert body["response_format"]["type"] == "json_schema" and body["model"] == "m1"
    assert text == GOOD and usage == {"input_tokens": 7, "output_tokens": 3}


def test_default_auth_is_bearer_and_body_unchanged(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    cfg = load_settings({"model.provider": "gemini"}).model
    p, seen = compat(cfg, lambda r: ok_reply())
    p.complete("s", "u", None, "X")
    assert seen[0].headers["authorization"] == f"Bearer {FAKE}"
    assert json.loads(seen[0].content)["max_tokens"] == 8000


def test_key_is_never_sent_to_another_host(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    cfg = load_settings({"model.provider": "gemini", "model.base_url": "https://evil.example.net/v1"}).model
    assert cfg.key_host == "generativelanguage.googleapis.com"
    p, seen = compat(cfg, lambda r: ok_reply())
    p.complete("s", "u", None, "X")
    assert "authorization" not in seen[0].headers and FAKE not in str(seen[0].headers)


def test_ui_key_is_bound_to_its_endpoint_host():
    keystore.STORE.set("custom", FAKE, "llm.kuku.example")
    cfg = ModelConfig(provider="openai_compat", model="m", base_url="https://other.example.com/v1", profile="custom",
                      key_host="other.example.com")
    assert cfg.key_for("https://other.example.com/v1/chat/completions") is None
    cfg2 = ModelConfig(provider="openai_compat", model="m", base_url="https://llm.kuku.example/v1", profile="custom")
    assert cfg2.key_for("https://llm.kuku.example/v1/chat/completions") == FAKE


@pytest.mark.parametrize("status,body,kind,retryable", [
    (429, {"error": {"message": "Quota exceeded for metric requests per minute"}}, "rate_limit", True),
    (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier, per day"}}, "quota", False),
    (429, {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}, "quota", False),
    (402, {"error": {"message": "Insufficient credits"}}, "quota", False),
    (401, {"error": {"message": "bad key"}}, "auth", False),
    (404, {"error": {"message": "model not found"}}, "auth", False),
    (503, {"error": {"message": "overloaded"}}, "server", True),
])
def test_error_classification(status, body, kind, retryable):
    p, _ = compat(ModelConfig(provider="openai_compat", model="m", base_url="https://x.example/v1"),
                  lambda r: httpx.Response(status, json=body, headers={"retry-after": "1"}))
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u", None, "X")
    assert (e.value.kind, e.value.retryable) == (kind, retryable)


def test_truncated_and_bad_shape():
    p, _ = compat(ModelConfig(provider="openai_compat", model="m", base_url="https://x.example/v1"), lambda r: ok_reply(finish="length"))
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u", None, "X")
    assert e.value.kind == "truncated"
    p, _ = compat(ModelConfig(provider="openai_compat", model="m", base_url="https://x.example/v1"),
                  lambda r: httpx.Response(200, json={"nope": 1}))
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u", None, "X")
    assert e.value.kind == "bad_response"


def test_json_schema_degrades_to_json_object_once():
    def h(r):
        b = json.loads(r.content)
        return httpx.Response(400, json={"error": "response_format json_schema unsupported"}) \
            if b.get("response_format", {}).get("type") == "json_schema" else ok_reply()
    p, seen = compat(ModelConfig(provider="openai_compat", model="m", base_url="https://x.example/v1"), h)
    text, _ = p.complete("s", "u", BriefOut.model_json_schema(), "BriefOut")
    assert text == GOOD and p.cfg.structured == "json_object" and len(seen) == 2
    assert "JSON Schema" in json.loads(seen[1].content)["messages"][1]["content"]


def test_quota_classifier_ignores_per_minute():
    assert not is_quota(429, "You exceeded your current quota ... PerMinute")
    assert is_quota(400, "Your credit balance is too low")


# ------------------------------------------------------------------ structured output through the client

def client_with(tmp_path, handler, **cfg):
    c = ModelConfig(provider="openai_compat", model=cfg.pop("model", "m"), base_url=cfg.pop("base_url", "https://x.example/v1"),
                    max_retries=cfg.pop("max_retries", 2), **cfg)
    p, seen = compat(c, handler)
    return LLMClient(c, p, tmp_path / "cache", tmp_path / "raw", "v2"), seen


def test_structured_fenced_reply_is_parsed(tmp_path):
    cl, _ = client_with(tmp_path, lambda r: ok_reply("Here:\n```json\n" + GOOD + "\n```"))
    r = cl.structured("creative_brief", "s", "u", BriefOut)
    assert r.ok and r.parsed.characters == ["Elena"]


def test_invalid_then_repaired(tmp_path):
    replies = iter(['{"characters": 3}', GOOD])
    cl, seen = client_with(tmp_path, lambda r: ok_reply(next(replies)))
    r = cl.structured("creative_brief", "s", "u", BriefOut)
    assert r.ok and r.attempts == 2 and "REJECTED by the validator" in json.loads(seen[1].content)["messages"][1]["content"]


def test_always_invalid_is_recorded_as_failure(tmp_path):
    cl, _ = client_with(tmp_path, lambda r: ok_reply("no json here"), max_retries=1)
    r = cl.structured("creative_brief", "s", "u", BriefOut, item="b")
    assert not r.ok and cl.failures == 1 and cl.coverage["creative_brief"]["failed"] == 1
    assert list((tmp_path / "raw" / "creative_brief").glob("*_failed*"))


# ------------------------------------------------------------------ cache isolation

LEGACY = {"v1": "13b72fbe323fc4e1f7a3c8c0", "v2": "7af357610cb3ff443720d080", "d1": "8677826df66e1017398c8a9b"}


def test_legacy_cache_keys_unchanged(monkeypatch):
    """Keys captured from the code before this change: saved runs and the pilot cache stay reusable."""
    cfg = ModelConfig(provider="openai_compat", model="gemini-3.5-flash-lite", base_url=GEMINI, api_key_env="GEMINI_API_KEY", rpm=14)
    for ps, k in LEGACY.items():
        assert LLMClient(cfg, None, "/tmp/x", None, ps)._key("episode_analysis", "SYS", "USER", "Schema:abc") == k
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "gemini")
    pre = load_settings().model                                   # the preset gives the very same key
    assert LLMClient(pre, None, "/tmp/x", None, "v2")._key("episode_analysis", "SYS", "USER", "Schema:abc") == LEGACY["v2"]
    anth = ModelConfig(provider="anthropic", model="claude-opus-5-5")
    assert LLMClient(anth, None, "/tmp/x", None, "v2")._key("t", "s", "u", "S") == "a039c4be1ae2b9697695dd07"


def test_same_model_on_another_endpoint_gets_its_own_cache(tmp_path):
    a = ModelConfig(provider="openai_compat", model="llama-3.3-70b", base_url="https://api.groq.com/openai/v1")
    b = ModelConfig(provider="openai_compat", model="llama-3.3-70b", base_url="https://llm.kuku.example/v1")
    c = ModelConfig(provider="openai_compat", model="llama-3.3-70b", base_url="https://llm.kuku.example/v1", extra={"reasoning_effort": "high"})
    keys = {LLMClient(x, None, tmp_path, None, "v2")._key("t", "s", "u", "S") for x in (a, b, c)}
    assert len(keys) == 3
    same = ModelConfig(provider="openai_compat", model="llama-3.3-70b", base_url="https://LLM.kuku.example/v1/")
    assert LLMClient(same, None, tmp_path, None, "v2")._key("t", "s", "u", "S") == \
        LLMClient(b, None, tmp_path, None, "v2")._key("t", "s", "u", "S")


def test_cache_record_from_other_model_is_not_served(tmp_path):
    calls = []
    cl, _ = client_with(tmp_path, lambda r: (calls.append(1), ok_reply())[1])
    key_file = None
    r = cl.structured("creative_brief", "s", "u", BriefOut)
    assert r.ok and len(calls) == 1
    key_file = next((tmp_path / "cache").glob("*.json"))
    rec = json.loads(key_file.read_text()); rec["model"] = "some-other-model"; key_file.write_text(json.dumps(rec))
    r2 = cl.structured("creative_brief", "s", "u", BriefOut)
    assert not r2.cached and len(calls) == 2                     # tampered/foreign record ignored, fresh call made
    r3 = cl.structured("creative_brief", "s", "u", BriefOut)
    assert r3.cached and len(calls) == 2


# ------------------------------------------------------------------ quota: stop, never switch, report

def test_quota_stops_calls_and_reports(tmp_path):
    quota = httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded per day"}})
    seq = iter([ok_reply()] + [quota] * 10)
    cl, seen = client_with(tmp_path, lambda r: next(seq), model="gemini-x")
    results = [cl.structured("episode_analysis", "s", f"u{i}", BriefOut, item=f"ep{i:03d}") for i in range(6)]
    assert results[0].ok and not any(r.ok for r in results[1:])
    assert len(seen) == 4                                        # 1 ok + 3 quota errors (no retries), then nothing sent
    assert cl.quota_exhausted and cl.skipped == 2
    assert all(r.model == "gemini-x" for r in results)           # never switched model
    cov = cl.coverage["episode_analysis"]
    assert (cov["ok"], cov["failed"], cov["skipped"]) == (1, 3, 2) and cov["skipped_items"] == ["ep004", "ep005"]
    from hookforge.pipeline import model_coverage, model_status
    st = model_status(cl, model_coverage(cl, 6))
    assert st["state"] == "quota_exhausted" and st["model_steps"] == 1 and st["not_sent_after_quota"] == 2
    assert "not switched" in st["message"]


def test_status_is_complete_only_when_every_step_used_the_model(tmp_path):
    from hookforge.pipeline import model_coverage, model_status
    cl, _ = client_with(tmp_path, lambda r: ok_reply())
    cl.structured("creative_brief", "s", "u", BriefOut)
    assert model_status(cl, model_coverage(cl, 1))["state"] == "complete"
    cl2, _ = client_with(tmp_path / "b", lambda r: httpx.Response(500, json={}), max_retries=0)
    cl2.structured("creative_brief", "s", "u", BriefOut)
    assert model_status(cl2, model_coverage(cl2, 1))["state"] == "all_failed"
    assert model_status(LLMClient(ModelConfig(), None, tmp_path, None), {})["state"] == "rules_only"


# ------------------------------------------------------------------ key never leaks

def test_key_never_in_errors_raw_files_or_logs(tmp_path, caplog):
    keystore.STORE.set("custom", FAKE, "x.example")
    keystore.install_log_redaction()
    cfg = ModelConfig(provider="openai_compat", model="m", base_url="https://x.example/v1", profile="custom", max_retries=0)
    p, seen = compat(cfg, lambda r: httpx.Response(401, text=f"invalid key {FAKE}"))   # a gateway that echoes the key
    cl = LLMClient(cfg, p, tmp_path / "cache", tmp_path / "raw", "v2")
    with caplog.at_level(logging.DEBUG):
        r = cl.structured("creative_brief", "s", "u", BriefOut)
        logging.getLogger("hookforge").warning("debug echo %s", FAKE)
    assert seen[0].headers["authorization"] == f"Bearer {FAKE}"     # sent to its own host only
    assert FAKE not in r.error and "[redacted]" in r.error
    assert all(FAKE not in f.read_text() for f in (tmp_path / "raw").rglob("*.json"))
    assert FAKE not in caplog.text
    assert FAKE not in json.dumps(cfg.public()) and cfg.public()["api_key_present"]


def test_remembered_key_file_is_owner_only_and_reloads(tmp_path):
    import os
    import stat
    keystore.STORE.set("gemini", FAKE, "generativelanguage.googleapis.com", remember=True)
    path = tmp_path / "model_keys.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    keystore.STORE.reset()                                        # simulates a server restart
    assert keystore.STORE.get("gemini")[0] == FAKE
    keystore.STORE.set("gemini", FAKE, "generativelanguage.googleapis.com", remember=False)
    assert not path.exists()                                      # un-remembering deletes the file
    keystore.STORE.reset()
    assert keystore.STORE.get("gemini") is None                   # session-only keys end with the process


def test_profiles_file_never_contains_a_key(tmp_path):
    keystore.save_profiles({"active": "custom", "profiles": {"custom": {"model": "m", "api_key": FAKE, "key": FAKE}}})
    assert FAKE not in (tmp_path / "model_settings.json").read_text()


# ------------------------------------------------------------------ separate adapters for other API formats

def test_template_adapter_works_through_the_client(tmp_path, monkeypatch):
    from hookforge.llm.provider_template import ExampleJSONAPIProvider
    assert PROVIDERS["example_json_api"] is ExampleJSONAPIProvider
    monkeypatch.setenv("KUKU_API_KEY", FAKE)
    cfg = ModelConfig(provider="example_json_api", model="k1", base_url="https://api.kuku.example", api_key_env="KUKU_API_KEY",
                      key_host="api.kuku.example")
    t, seen = mock(lambda r: httpx.Response(200, json={"output": GOOD, "tokens": {"in": 5, "out": 2}}))
    cl = LLMClient(cfg, ExampleJSONAPIProvider(cfg, transport=t), tmp_path / "c", tmp_path / "r", "v2")
    r = cl.structured("creative_brief", "s", "u", BriefOut)
    assert r.ok and r.parsed.max_spoiler_level == 2 and r.usage == {"input_tokens": 5, "output_tokens": 2}
    assert str(seen[0].url) == "https://api.kuku.example/generate" and seen[0].headers["authorization"] == f"Bearer {FAKE}"


def test_provider_module_registers_from_environment(tmp_path, monkeypatch):
    mod = tmp_path / "my_adapter_mod.py"
    mod.write_text("from hookforge.llm.base import Provider\nfrom hookforge.llm.providers import register_provider\n"
                   "@register_provider('my_api')\nclass P(Provider):\n    def complete(self, s, u, sc, n):\n        return '{}', {}\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("HOOKFORGE_PROVIDER_MODULE", "my_adapter_mod")
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "my_api")
    monkeypatch.setenv("HOOKFORGE_MODEL", "x")
    s = load_settings()
    assert type(build_provider(s.model)).__name__ == "P"
    PROVIDERS.pop("my_api", None)
