"""API smoke test on the bundled sample (no confidential data, no network)."""
import importlib

from fastapi.testclient import TestClient


def test_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOKFORGE_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("HOOKFORGE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("HOOKFORGE_FEEDBACK_FILE", str(tmp_path / "fb.json"))
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        st = cl.get("/api/status").json()
        assert st["loaded"]
        ov = cl.get("/api/overview").json()
        assert ov["title"] == "The Night Nurse" and len(ov["episodes"]) == 3
        ranked = cl.get("/api/promos?view=ranked").json()["items"]
        assert ranked
        slate = cl.get("/api/promos?view=slate").json()
        assert slate["plan"]
        cid = ranked[0]["candidate_id"]
        d = cl.get(f"/api/promo/{cid}").json()
        assert d["transcript"] and "balanced" in d["cut_variants"]
        fb = cl.post("/api/feedback", json={"candidate_id": cid, "decision": "reject", "reasons": ["weak_hook"]}).json()
        assert fb["preferences"]["n"] == 1
        after = cl.get("/api/promos?view=ranked").json()["items"]
        assert after[0]["candidate_id"] != cid                      # rejected promo dropped
        assert cl.post("/api/spoiler_mode", json={"spoiler_mode": "conservative"}).status_code == 200
        b = cl.post("/api/brief", json={"brief": "Elena defiance"}).json()
        assert "constraints" in b
        assert cl.get("/api/quality").status_code == 200
        for fmt in ("md", "csv", "json"):
            assert cl.get(f"/api/export/{fmt}").status_code == 200
        assert cl.get(f"/api/episode/1").json()["events"]
        assert cl.get("/").status_code == 200


def test_public_demo_refuses_local_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOKFORGE_PUBLIC_DEMO", "1")
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        assert cl.get("/api/status").json()["runs"] == []
        r = cl.post("/api/run", json={"source": "path", "path": "/etc"})
        assert r.status_code == 403
    monkeypatch.delenv("HOOKFORGE_PUBLIC_DEMO")
    importlib.reload(srv)
