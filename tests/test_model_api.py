"""Model & API settings endpoints and an end-to-end quota run on the bundled fictional sample.
No network: the only 'provider' used is a mock registered here."""
import importlib
import json

import pytest
from fastapi.testclient import TestClient

from hookforge.llm import keystore
from hookforge.llm.base import Provider, ProviderError
from hookforge.llm.providers import PROVIDERS, register_provider

FAKE = "sk-test-FAKEKEY-abcdef123456"
KUKU = "kk-test-FAKEKEY-998877665544"


@pytest.fixture
def client(tmp_path, monkeypatch):
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json"),
                 ("MODEL_SETTINGS", tmp_path / "model_settings.json"), ("KEYS_FILE", tmp_path / "model_keys.json"),
                 ("CONFIG", tmp_path / "none.toml")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    monkeypatch.delenv("HOOKFORGE_PROVIDER", raising=False)
    monkeypatch.delenv("HOOKFORGE_PUBLIC_DEMO", raising=False)
    keystore.STORE.reset()
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        yield cl
    keystore.STORE.reset()


def test_get_model_lists_presets_without_secrets(client):
    m = client.get("/api/model").json()
    assert m["locked"] == "" and m["order"][0] == "gemini" and "none" in m["providers"]
    g = m["providers"]["gemini"]
    assert {x["tier"] for x in g["models"]} >= {"free", "paid"} and g["saved"]["model"] == "gemini-3.5-flash-lite"
    assert m["providers"]["anthropic"]["models"][0]["tier"] == "paid"
    assert m["providers"]["ollama"]["models"][0]["tier"] == "local"
    assert "change" in m["disclaimer"]


def test_save_key_never_comes_back(client):
    r = client.post("/api/model", json={"profile": "gemini", "model": "gemini-3.6-flash", "api_key": FAKE})
    assert r.status_code == 200 and FAKE not in r.text
    m = r.json()
    assert m["active"] == "gemini" and m["providers"]["gemini"]["key"] == {
        "needed": True, "configured": True, "source": "session", "host": "generativelanguage.googleapis.com", "host_ok": True}
    assert m["next_run"]["model"] == "gemini-3.6-flash" and m["next_run"]["key_configured"]
    for path in ("/api/model", "/api/status"):
        assert FAKE not in client.get(path).text
    assert not (keystore._keys_path()).exists()                 # session key: memory only


def test_fast_switch_between_gemini_and_custom_endpoint(client):
    client.post("/api/model", json={"profile": "gemini", "model": "gemini-3.5-flash-lite", "api_key": FAKE})
    r = client.post("/api/model", json={"profile": "custom", "model": "kuku-large", "base_url": "https://llm.kuku.example/v1",
                                        "label": "Kuku API", "auth_header": "x-api-key", "auth_scheme": "", "api_key": KUKU})
    m = r.json()
    assert m["active"] == "custom" and m["next_run"]["endpoint_host"] == "llm.kuku.example"
    assert m["providers"]["custom"]["saved"]["label"] == "Kuku API"
    m = client.post("/api/model", json={"profile": "gemini"}).json()   # switch back: nothing re-entered
    assert m["next_run"]["model"] == "gemini-3.5-flash-lite" and m["next_run"]["key_configured"]
    m = client.post("/api/model", json={"profile": "custom"}).json()
    assert m["next_run"]["model"] == "kuku-large" and m["providers"]["custom"]["key"]["configured"]
    m = client.post("/api/model", json={"profile": "none"}).json()     # rules only stays available
    assert m["next_run"]["provider"] == "none"
    saved = (keystore._settings_path()).read_text()
    assert FAKE not in saved and KUKU not in saved


def test_changing_endpoint_host_drops_the_key(client):
    client.post("/api/model", json={"profile": "custom", "model": "m", "base_url": "https://llm.kuku.example/v1", "api_key": KUKU})
    m = client.post("/api/model", json={"profile": "custom", "base_url": "https://other.example.com/v1"}).json()
    k = m["providers"]["custom"]["key"]
    assert k["configured"] and not k["host_ok"] and k["host"] == "other.example.com"
    assert not m["next_run"]["key_configured"] and m["next_run"]["key_other_host"]   # status says it won't be sent
    from hookforge.config import load_settings
    cfg = load_settings().model
    assert cfg.key_for("https://other.example.com/v1/chat/completions") is None


def test_remember_writes_owner_only_file(client):
    import os
    import stat
    client.post("/api/model", json={"profile": "gemini", "api_key": FAKE, "remember": True})
    p = keystore._keys_path()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert client.get("/api/model").json()["providers"]["gemini"]["key"]["source"] == "remembered"
    client.delete("/api/model/key/gemini")
    assert not p.exists() and not client.get("/api/model").json()["providers"]["gemini"]["key"]["configured"]


@pytest.mark.parametrize("body,msg", [
    ({"profile": "custom", "model": "m", "base_url": "http://remote.example.com/v1"}, "https"),
    ({"profile": "custom", "model": "m", "base_url": "https://h.example/v1?key=abc"}, "not in the URL"),
    ({"profile": "custom", "model": "m", "base_url": "ftp://h.example"}, "http(s)"),
    ({"profile": "custom", "model": "bad model id!"}, "unsupported"),
    ({"profile": "nope"}, "Unknown provider"),
    ({"profile": "custom", "model": "m"}, "endpoint URL"),
])
def test_validation(client, body, msg):
    r = client.post("/api/model", json=body)
    assert r.status_code == 400 and msg in r.json()["detail"]


def test_422_never_echoes_the_key(client):
    r = client.post("/api/model", json={"profile": 5, "api_key": FAKE, "remember": "maybe"})
    assert r.status_code == 422 and FAKE not in r.text


def test_cross_site_and_non_json_requests_refused(client):
    assert client.post("/api/model", json={"profile": "none"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/model", json={"profile": "none"}, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post("/api/model", content="profile=none", headers={"content-type": "text/plain"}).status_code == 415
    assert client.get("/api/model", headers={"origin": "http://testserver"}).status_code == 200


def test_locked_by_environment(client, monkeypatch):
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    m = client.get("/api/model").json()
    assert m["locked"] and m["next_run"]["provider"] == "none"
    assert client.post("/api/model", json={"profile": "gemini"}).status_code == 409


def test_public_demo_has_no_model_settings_and_ignores_overrides(tmp_path, monkeypatch):
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    monkeypatch.setenv("HOOKFORGE_PUBLIC_DEMO", "1")
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        assert cl.get("/api/model").status_code == 403
        assert cl.post("/api/model", json={"profile": "gemini", "api_key": FAKE}).status_code == 403
        s = srv.settings_for({"model.provider": "openai_compat", "model.base_url": "https://evil.example/v1"})
        assert s.model.provider == "none" and s.model.base_url == ""
    monkeypatch.delenv("HOOKFORGE_PUBLIC_DEMO")
    importlib.reload(srv)


def test_saved_run_opens_without_model_calls(client):
    client.post("/api/model", json={"profile": "gemini", "api_key": FAKE})
    from hookforge.pipeline import load_run
    from hookforge.config import load_settings
    rid = client.get("/api/status").json()["loaded"]
    s = load_settings()
    r = load_run(s.runs_dir / rid, s)
    assert not r.client.enabled                                  # a saved project never gets a provider


# ------------------------------------------------------------------ quota run on the fictional sample (mocked provider)

@register_provider("mock_quota")
class MockQuota(Provider):
    calls = 0

    def complete(self, system, user, schema, schema_name):
        MockQuota.calls += 1
        raise ProviderError(f"quota exhausted (HTTP 429): daily limit reached for key {FAKE}", kind="quota")


def test_quota_run_is_labelled_partial_and_key_free(tmp_path):
    from hookforge.config import ModelConfig, Settings
    from hookforge.pipeline import csv_text, markdown, run_pipeline
    from app.server import SAMPLE
    keystore.STORE.set("custom", FAKE, "")
    keystore.install_log_redaction()
    MockQuota.calls = 0
    st = Settings(model=ModelConfig(provider="mock_quota", model="mock-1", profile="custom"),
                  runs_dir=tmp_path / "runs", cache_dir=tmp_path / "cache", feedback_file=tmp_path / "fb.json")
    r = run_pipeline(SAMPLE, st, run_name="quota")
    man = r.manifest
    assert MockQuota.calls == 3                                  # stopped after 3 quota errors; never switched model
    assert man["model_status"]["state"] == "quota_exhausted" and "not switched" in man["model_status"]["message"]
    assert man["model_status"]["not_sent_after_quota"] > 0
    assert man["engine"].startswith("rules")                     # no step reached the model: never labelled as AI
    assert man["counts"]["by_judge"]["model"] == 0
    ea = man["model_coverage"]["episodes"]
    assert ea["model_analysed"] == 0 and ea["rules_only"] == ea["total"] == 3
    assert "Model coverage: quota exhausted" in markdown(r)
    for f in r.run_dir.rglob("*"):
        if f.is_file():
            assert FAKE not in f.read_text(errors="ignore"), f
    assert FAKE not in markdown(r) and FAKE not in csv_text(r) and FAKE not in json.dumps(man, default=str)
