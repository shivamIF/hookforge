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
        ep1 = cl.get(f"/api/episode/1").json()
        assert ep1["events"] and ep1["promo_spans"]
        assert all(0 <= a < b <= ep1["duration"] + 0.01 for p in ep1["promo_spans"] for a, b in p["spans"])
        assert {"valid", "finished"} <= set(cl.get("/api/status").json()["runs"][0])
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


def test_decisions_are_per_project_and_exported(tmp_path, monkeypatch):
    """Decisions apply only to the project they were made in; exports carry the plan, the original
    recommendation and the decisions; clearing one project's decisions leaves the others."""
    import csv, io, json, time
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        a = cl.get("/api/status").json()["loaded"]
        time.sleep(1.1)                       # run ids have one-second resolution
        assert cl.post("/api/run", json={"source": "sample"}).status_code == 200
        for _ in range(100):
            if cl.get("/api/status").json()["job"]["status"] != "running":
                break
            time.sleep(0.1)
        b = cl.get("/api/status").json()["loaded"]
        assert a != b
        cl.post(f"/api/open/{a}")
        top = cl.get("/api/promos?view=ranked&limit=1").json()["items"][0]["candidate_id"]
        cl.post("/api/feedback", json={"candidate_id": top, "decision": "approve", "reasons": [], "note": "keep"})
        s = cl.get("/api/promos?view=slate").json()
        assert s["decisions"] == 1 and s["original_plan"] and isinstance(s["dropped"], list)
        assert all(d["why"] for d in s["dropped"])
        # exports carry the plan, the original recommendation and the decision
        rows = list(csv.DictReader(io.StringIO(cl.get("/api/export/csv").text)))
        row = next(r for r in rows if r["candidate_id"] == top)
        assert row["editor_decision"] == "approve" and row["posting_slot"] and row["original_slot"]
        md = cl.get("/api/export/md").text
        assert "after editor decisions" in md and "## Original recommendation" in md and "## Editor decisions (1)" in md
        js = json.loads(cl.get("/api/export/json").text)
        assert js["editor_decisions"][0]["candidate_id"] == top and js["original_posting_plan"]
        # the other project is untouched
        cl.post(f"/api/open/{b}")
        assert cl.get("/api/feedback").json()["entries"] == []
        other = cl.get("/api/promos?view=ranked&limit=50").json()["items"]
        assert not any("approved by editor" in (x.get("feedback_notes") or []) for x in other)
        assert cl.get("/api/promos?view=slate").json()["decisions"] == 0
        # clearing project b leaves project a's decision in place
        cl.delete("/api/feedback")
        cl.post(f"/api/open/{a}")
        assert len(cl.get("/api/feedback").json()["entries"]) == 1


def test_csv_includes_editor_note_and_decision(tmp_path, monkeypatch):
    import csv, io
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    with TestClient(srv.app) as cl:
        top = cl.get("/api/promos?view=ranked&limit=1").json()["items"][0]["candidate_id"]
        cl.post("/api/feedback", json={"candidate_id": top, "decision": "approve", "reasons": ["great_hook"], "note": "use as opener"})
        cl.post("/api/feedback", json={"candidate_id": top, "decision": "neutral", "reasons": [], "note": "trim the last beat"})
        rows = list(csv.DictReader(io.StringIO(cl.get("/api/export/csv").text)))
        assert list(rows[0])[-5:] == ["posting_slot", "original_slot", "editor_decision", "decision_reasons", "editor_note"]
        row = next(r for r in rows if r["candidate_id"] == top)
        assert (row["editor_decision"], row["decision_reasons"], row["editor_note"]) == ("approve", "great_hook", "trim the last beat")
        assert all(r["editor_note"] == "" for r in rows if r["candidate_id"] != top)
        assert "trim the last beat" in cl.get("/api/export/md").text
        assert cl.get("/api/export/json").json()["editor_decisions"][0]["decision"] == "approve"


def _sample_client(tmp_path, monkeypatch):
    for k, v in (("RUNS_DIR", tmp_path / "runs"), ("CACHE_DIR", tmp_path / "cache"), ("FEEDBACK_FILE", tmp_path / "fb.json")):
        monkeypatch.setenv(f"HOOKFORGE_{k}", str(v))
    monkeypatch.setenv("HOOKFORGE_PROVIDER", "none")
    import app.server as srv
    importlib.reload(srv)
    return TestClient(srv.app)


def test_promo_restores_saved_editor_decision(tmp_path, monkeypatch):
    """Reopening a promo returns its saved decision, reasons and note; other promos stay neutral."""
    with _sample_client(tmp_path, monkeypatch) as cl:
        ids = [x["candidate_id"] for x in cl.get("/api/promos?view=ranked&limit=3").json()["items"]]
        a, b, untouched = ids
        # no decision yet -> neutral state
        assert cl.get(f"/api/promo/{a}").json()["editor"] == {"decision": "none", "reasons": [], "note": "", "ts": None}
        # saved approval with reasons and note reappears
        cl.post("/api/feedback", json={"candidate_id": a, "decision": "approve", "reasons": ["great_hook"], "note": "opener"})
        ed = cl.get(f"/api/promo/{a}").json()["editor"]
        assert (ed["decision"], ed["reasons"], ed["note"]) == ("approve", ["great_hook"], "opener") and ed["ts"]
        # saved rejection reappears
        cl.post("/api/feedback", json={"candidate_id": b, "decision": "reject", "reasons": ["weak_hook", "spoiler"], "note": "too revealing"})
        ed = cl.get(f"/api/promo/{b}").json()["editor"]
        assert (ed["decision"], ed["reasons"], ed["note"]) == ("reject", ["weak_hook", "spoiler"], "too revealing")
        # note-only save keeps the earlier approval and its reasons, and updates the note
        cl.post("/api/feedback", json={"candidate_id": a, "decision": "neutral", "reasons": [], "note": "trim the end"})
        ed = cl.get(f"/api/promo/{a}").json()["editor"]
        assert (ed["decision"], ed["reasons"], ed["note"]) == ("approve", ["great_hook"], "trim the end")
        # a new decision replaces the shown status and reasons straight away
        cl.post("/api/feedback", json={"candidate_id": a, "decision": "reject", "reasons": ["weak_cliffhanger"], "note": "trim the end"})
        ed = cl.get(f"/api/promo/{a}").json()["editor"]
        assert (ed["decision"], ed["reasons"]) == ("reject", ["weak_cliffhanger"])
        # a note-only save on a promo with no decision stays neutral
        cl.post("/api/feedback", json={"candidate_id": untouched, "decision": "neutral", "reasons": [], "note": "maybe"})
        ed = cl.get(f"/api/promo/{untouched}").json()["editor"]
        assert (ed["decision"], ed["note"]) == ("none", "maybe")


def test_promo_editor_state_is_per_project(tmp_path, monkeypatch):
    import time
    with _sample_client(tmp_path, monkeypatch) as cl:
        a = cl.get("/api/status").json()["loaded"]
        cid = cl.get("/api/promos?view=ranked&limit=1").json()["items"][0]["candidate_id"]
        cl.post("/api/feedback", json={"candidate_id": cid, "decision": "approve", "reasons": ["great_hook"], "note": "x"})
        time.sleep(1.1)                       # run ids have one-second resolution
        cl.post("/api/run", json={"source": "sample"})
        for _ in range(100):
            if cl.get("/api/status").json()["job"]["status"] != "running":
                break
            time.sleep(0.1)
        assert cl.get("/api/status").json()["loaded"] != a
        assert cl.get(f"/api/promo/{cid}").json()["editor"]["decision"] == "none"   # same promo id, other project


def test_studio_renders_saved_state():
    """Promo Studio pre-selects saved reason chips, restores the note and shows the status."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text()
    assert "ed.reasons.includes(k) ? ' on' : ''" in js
    assert '<textarea id="fbNote" placeholder="Optional note" style="margin:10px 0">${esc(ed.note)}</textarea>' in js
    assert "'✓ Approved'" in js and "'✗ Rejected'" in js and "'No decision'" in js
