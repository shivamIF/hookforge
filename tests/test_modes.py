"""Public demo mode (read-only, sample only) vs private mode (full workspace, never exposed).
Uses only the bundled fictional sample; no model calls."""
import importlib
import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "the_night_nurse"


def _server(tmp_path, monkeypatch, **env):
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json"),
                 ("MODEL_SETTINGS", tmp_path / "ms.json"), ("KEYS_FILE", tmp_path / "mk.json"), ("CONFIG", tmp_path / "none.toml")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    for k in ("HOOKFORGE_PUBLIC_DEMO", "HOOKFORGE_ACCESS_CODE", "HOOKFORGE_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import app.server as srv
    importlib.reload(srv)
    return srv


@pytest.fixture(autouse=True)
def _restore_server(monkeypatch):
    yield
    monkeypatch.undo()
    import app.server as srv
    importlib.reload(srv)


def _new_pack() -> bytes:
    """A 'new' screenplay pack: the fictional sample zipped under another name."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in sorted(SAMPLE.glob("*.txt")):
            z.write(f, f"interview_pack/{f.name}")
    return buf.getvalue()


def _wait(cl):
    for _ in range(200):
        j = cl.get("/api/status").json()["job"]
        if j and j["status"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


# ------------------------------------------------------------------ public demo mode

def test_public_demo_is_read_only_on_every_api(tmp_path, monkeypatch):
    # a stored private run sitting in the configured runs folder must never be listed or opened
    secret = tmp_path / "runs" / "secret-run"
    secret.mkdir(parents=True)
    (secret / "manifest.json").write_text(json.dumps({"run_id": "secret-run", "status": "complete", "input": {"title": "Private"}}))
    srv = _server(tmp_path, monkeypatch, HOOKFORGE_PUBLIC_DEMO="1")
    with TestClient(srv.app, client=("203.0.113.9", 5000)) as cl:          # a remote visitor
        st = cl.get("/api/status").json()
        assert st["public_demo"] and st["runs"] == [] and st["model"]["provider"] == "none"
        assert cl.get("/api/overview").json()["title"] == "The Night Nurse"
        cid = cl.get("/api/promos?view=ranked&limit=1").json()["items"][0]["candidate_id"]
        for path in ("/", "/api/promos?view=slate", f"/api/promo/{cid}", "/api/episode/1", "/api/quality", "/api/feedback",
                     "/api/export/md", "/api/export/csv", "/api/export/json", "/static/app.js"):
            assert cl.get(path).status_code == 200, path
        refused = [
            cl.post("/api/run", json={"source": "sample"}),
            cl.post("/api/run", json={"source": "path", "path": str(SAMPLE)}),
            cl.post("/api/upload", files=[("files", ("p.zip", _new_pack(), "application/zip"))]),
            cl.post("/api/open/secret-run"),
            cl.post("/api/feedback", json={"candidate_id": cid, "decision": "approve"}),
            cl.delete("/api/feedback"),
            cl.post("/api/spoiler_mode", json={"spoiler_mode": "aggressive"}),
            cl.post("/api/brief", json={"brief": "betrayal"}),
            cl.get("/api/model"),
            cl.post("/api/model", json={"profile": "gemini"}),
            cl.delete("/api/model/key/gemini"),
        ]
        assert [r.status_code for r in refused] == [403] * len(refused)
        assert "read-only" in refused[0].json()["detail"]
        assert cl.get("/api/feedback").json()["entries"] == []           # nothing was recorded
        assert cl.get("/api/status").json()["loaded"] != "secret-run"
        assert cl.get("/static/../hookforge/config.py").status_code == 404


# ------------------------------------------------------------------ private mode: full workspace on this computer

def test_private_mode_full_upload_workflow(tmp_path, monkeypatch):
    srv = _server(tmp_path, monkeypatch)
    with TestClient(srv.app) as cl:                                        # this computer
        before = cl.get("/api/status").json()["loaded"]
        time.sleep(1.1)                                                    # run ids have one-second resolution
        r = cl.post("/api/upload", files=[("files", ("interview_pack.zip", _new_pack(), "application/zip"))],
                    data={"title": "Interview pack"})
        assert r.status_code == 200
        job = _wait(cl)
        assert job["status"] == "done"
        st = cl.get("/api/status").json()
        assert st["loaded"] != before and any(x["title"] == "Interview pack" for x in st["runs"])
        assert cl.get("/api/overview").json()["title"] == "Interview pack"
        cid = cl.get("/api/promos?view=ranked&limit=1").json()["items"][0]["candidate_id"]
        assert cl.post("/api/feedback", json={"candidate_id": cid, "decision": "approve"}).status_code == 200
        assert cl.post("/api/brief", json={"brief": "a betrayal"}).status_code == 200
        assert cl.post("/api/spoiler_mode", json={"spoiler_mode": "conservative"}).status_code == 200
        assert cl.post(f"/api/open/{before}").status_code == 200           # earlier projects still open
        assert cl.get("/api/model").status_code == 200                     # model selection available


def test_private_mode_refuses_other_computers(tmp_path, monkeypatch):
    srv = _server(tmp_path, monkeypatch)
    with TestClient(srv.app, client=("203.0.113.9", 5000)) as cl:
        for r in (cl.get("/"), cl.get("/api/status"), cl.get("/api/overview"), cl.get("/api/export/md"),
                  cl.post("/api/upload", files=[("files", ("p.zip", _new_pack(), "application/zip"))])):
            assert r.status_code == 403 and "private" in r.json()["detail"]
    with TestClient(srv.app) as cl:                                        # a tunnel to localhost (e.g. ngrok)
        assert cl.get("/api/status", headers={"x-forwarded-for": "198.51.100.7"}).status_code == 403
        assert cl.get("/api/status", headers={"host": "abc.ngrok.app"}).status_code == 403
        assert cl.get("/api/status").status_code == 200


def test_private_mode_with_access_code(tmp_path, monkeypatch):
    srv = _server(tmp_path, monkeypatch, HOOKFORGE_ACCESS_CODE="correct horse battery")
    with TestClient(srv.app, client=("203.0.113.9", 5000), base_url="https://hf.example.com") as cl:
        assert cl.get("/api/status").status_code == 401
        r = cl.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        assert cl.get("/login").status_code == 200 and cl.get("/static/app.css").status_code == 200
        bad = cl.post("/api/login", data={"code": "wrong"}, follow_redirects=False)
        assert bad.headers["location"] == "/login?error=1" and "hf_session" not in bad.cookies
        assert cl.get("/api/status").status_code == 401
        ok = cl.post("/api/login", data={"code": "correct horse battery"}, follow_redirects=False)
        assert ok.status_code == 303 and "hf_session" in cl.cookies
        assert "httponly" in ok.headers["set-cookie"].lower() and "secure" in ok.headers["set-cookie"].lower()
        st = cl.get("/api/status").json()
        assert st["access_code"] and not st["public_demo"]
        time.sleep(1.1)
        assert cl.post("/api/upload", files=[("files", ("p.zip", _new_pack(), "application/zip"))]).status_code == 200
        assert _wait(cl)["status"] == "done"
        assert cl.get("/api/model", headers={"origin": "https://hf.example.com", "host": "hf.example.com"}).status_code == 200
        cl.post("/api/logout")
        cl.cookies.clear()
        assert cl.get("/api/status").status_code == 401
    with TestClient(srv.app, client=("203.0.113.9", 5000)) as other:      # a different visitor without the code
        assert other.get("/api/overview").status_code == 401
