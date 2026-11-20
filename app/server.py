"""HookForge web API + static UI.

Two modes (see README "Running modes"):

Private mode (default) - the full workspace: upload a ZIP/TXT pack, run analysis, open
saved projects, record decisions, choose the model and enter API keys. It only serves
this computer. To use it from another machine (e.g. a private interview server), set
HOOKFORGE_ACCESS_CODE; every page and API then requires signing in with that code.

Public demo mode (HOOKFORGE_PUBLIC_DEMO=1) - read-only: visitors explore the bundled
fictional sample. Every endpoint that creates or changes a project (run, upload, open,
decisions, spoiler re-rank, brief search, model settings) refuses with 403, and stored
runs are never listed or opened.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Dict, List, Optional

from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, SecretStr

from hookforge.config import ROOT, load_settings
from hookforge.feedback import REASONS, FeedbackStore, preferences
from hookforge.ingest.parser import fmt_ts
from hookforge.intel.llm_stages import event_line
from hookforge.config import ModelConfig
from hookforge.llm import keystore
from hookforge.pipeline import Run, cand_dict, csv_text, decision_map, load_run, markdown, project_feedback, rerank, run_pipeline, search_brief

PUBLIC = os.environ.get("HOOKFORGE_PUBLIC_DEMO") == "1"
ACCESS_CODE = "" if PUBLIC else os.environ.get("HOOKFORGE_ACCESS_CODE", "")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
_SESSION_SECRET = secrets.token_bytes(32)          # sign-ins last until the server restarts
_SESSION = hmac.new(_SESSION_SECRET, b"hookforge-session", hashlib.sha256).hexdigest()
READ_ONLY = ("The public demo is read-only: explore the fictional sample. Uploading and editing projects "
             "is available in private mode (see README, 'Running modes').")
SAMPLE = ROOT / "samples" / "the_night_nurse"
STATIC = Path(__file__).resolve().parent / "static"

app = FastAPI(title="HookForge", version="0.1.0")
STATE: Dict = {"run": None, "job": None}
LOCK = threading.Lock()
keystore.install_log_redaction()             # no API key value can reach a log line


def _is_local(request: Request) -> bool:
    """A direct request from this computer: loopback address, a localhost Host header, and no proxy/tunnel
    forwarding headers (a tunnel such as ngrok also arrives from 127.0.0.1 but adds X-Forwarded-For)."""
    if (request.client.host if request.client else "") not in LOCAL_HOSTS:
        return False
    if any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip")):
        return False
    host = urlparse("//" + request.headers.get("host", "")).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1", "testserver")


def _signed_in(request: Request) -> bool:
    return bool(ACCESS_CODE) and hmac.compare_digest(request.cookies.get("hf_session", ""), _SESSION)


@app.middleware("http")
async def private_guard(request: Request, call_next):
    """Private mode never serves anyone but this computer, unless an access code is set and the visitor signed in."""
    if PUBLIC or _is_local(request) or _signed_in(request):
        return await call_next(request)
    path = request.url.path
    if ACCESS_CODE and (path in ("/login", "/api/login") or path.startswith("/static/")):
        return await call_next(request)
    if not ACCESS_CODE:
        return JSONResponse({"detail": "This HookForge workspace is private and only serves this computer. "
                                       "Set HOOKFORGE_ACCESS_CODE to share it privately."}, status_code=403)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    return RedirectResponse("/login", status_code=303)


def public_readonly() -> None:
    if PUBLIC:
        raise HTTPException(403, READ_ONLY)


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HookForge - sign in</title><link rel="stylesheet" href="/static/app.css"></head>
<body style="display:grid;place-items:center;min-height:100vh;padding:16px"><form class="panel" method="post" action="/api/login" style="max-width:360px;width:100%">
<div class="eyebrow">HookForge · private workspace</div><h3 style="margin:6px 0 12px">Enter the access code</h3>
<div class="field"><input name="code" type="password" autocomplete="current-password" autofocus required style="width:100%"></div>
<button class="primary" style="margin-top:10px">Sign in</button>__ERR__</form></body></html>"""


@app.get("/login")
def login_page(error: int = 0):
    if not ACCESS_CODE:
        return RedirectResponse("/", status_code=303)
    return HTMLResponse(LOGIN_PAGE.replace("__ERR__", '<p class="small" style="color:var(--bad)">Wrong code.</p>' if error else ""))


@app.post("/api/login")
async def login(request: Request):
    if not ACCESS_CODE:
        raise HTTPException(404, "Not available.")
    form = await request.form()
    if not hmac.compare_digest(str(form.get("code", "")).encode(), ACCESS_CODE.encode()):
        import asyncio
        await asyncio.sleep(1.0)                          # slow down guessing
        return RedirectResponse("/login?error=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie("hf_session", _SESSION, httponly=True, samesite="strict", secure=https, max_age=12 * 3600)
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"signed_out": True})
    resp.delete_cookie("hf_session")
    return resp


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    # FastAPI echoes submitted values in 422 errors; drop them so a key can never come back in a response
    errs = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    return JSONResponse({"detail": errs}, status_code=422)


def settings_for(overrides: Optional[dict] = None):
    overrides = dict(overrides or {})
    if PUBLIC:                                # the public demo never takes a provider/model/endpoint from a request
        overrides = {k: v for k, v in overrides.items() if not k.startswith("model.")}
    s = load_settings(overrides)
    if PUBLIC:
        tmp = Path(tempfile.gettempdir()) / "hookforge_public"
        s.runs_dir, s.cache_dir, s.feedback_file = tmp / "runs", tmp / "cache", tmp / "feedback.json"
    return s


def current() -> Run:
    r = STATE["run"]
    if r is None:
        raise HTTPException(404, "No run loaded. Start one from the Run page.")
    return r


def list_runs() -> List[Dict]:
    if PUBLIC:
        return []
    d = settings_for().runs_dir
    out = []
    for m in sorted(Path(d).glob("*/manifest.json"), reverse=True):
        try:
            j = json.loads(m.read_text())
        except Exception:
            continue
        if j.get("status") != "complete":
            continue
        out.append({"run_id": j["run_id"], "title": j.get("input", {}).get("title"), "engine": j.get("engine"),
                    "episodes": j.get("input", {}).get("episodes"), "candidates": j.get("counts", {}).get("candidates"),
                    "valid": j.get("counts", {}).get("valid"), "finished": j.get("finished") or j.get("started"),
                    "dir": str(m.parent)})
    return out


@app.on_event("startup")
def _boot():
    runs = list_runs()
    try:
        if runs:
            STATE["run"] = load_run(Path(runs[0]["dir"]), settings_for())
        else:
            STATE["run"] = run_pipeline(SAMPLE, settings_for({"model.provider": "none"}), run_name="sample")
    except Exception:
        traceback.print_exc()


# ------------------------------------------------------------------ status / runs

@app.get("/api/status")
def status():
    s = settings_for()
    r = STATE["run"]
    return {"public_demo": PUBLIC, "access_code": bool(ACCESS_CODE), "model": s.model.public(), "runs": list_runs(), "job": STATE["job"],
            "loaded": r.run_id if r else None, "reasons": REASONS}


class RunReq(BaseModel):
    source: str = "sample"            # sample | path
    path: str = ""
    provider: str = ""
    model: str = ""
    base_url: str = ""
    spoiler_mode: str = "balanced"
    title: str = ""                   # optional project name


def _start(source, overrides, name, title=None):
    def work():
        try:
            def prog(msg, frac):
                STATE["job"] = {"status": "running", "message": msg, "progress": frac}
            r = run_pipeline(source, settings_for(overrides), run_name=name, progress=prog, title=title)
            with LOCK:
                STATE["run"] = r
            STATE["job"] = {"status": "done", "message": f"Run {r.run_id} complete", "progress": 1.0, "run_id": r.run_id,
                            "model_status": r.manifest.get("model_status")}
        except Exception as e:
            STATE["job"] = {"status": "failed", "message": keystore.scrub(f"{type(e).__name__}: {e}"), "progress": 1.0}
    if STATE["job"] and STATE["job"].get("status") == "running":
        raise HTTPException(409, "A run is already in progress.")
    STATE["job"] = {"status": "running", "message": "Starting", "progress": 0.0}
    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


def _overrides(provider, model, base_url, spoiler_mode):
    o = {"spoiler_mode": spoiler_mode or "balanced"}
    if provider:
        o["model.provider"] = provider
    if model:
        o["model.model"] = model
    if base_url:
        o["model.base_url"] = base_url
    return o


@app.post("/api/run", dependencies=[Depends(public_readonly)])
def start_run(req: RunReq):
    if req.source == "sample":
        src = SAMPLE
    else:
        src = Path(req.path).expanduser()
        if not src.exists():
            raise HTTPException(400, f"Path not found: {src}")
    return _start(src, _overrides(req.provider, req.model, req.base_url, req.spoiler_mode),
                  "sample" if req.source == "sample" else "local", req.title.strip() or None)


@app.post("/api/upload", dependencies=[Depends(public_readonly)])
async def upload(files: List[UploadFile] = File(...), provider: str = Form(""), model: str = Form(""),
                 base_url: str = Form(""), spoiler_mode: str = Form("balanced"), title: str = Form("")):
    payload = []
    for f in files:
        data = await f.read()
        if len(data) > 25_000_000:
            raise HTTPException(413, "File too large.")
        payload.append((f.filename, data))
    return _start(payload, _overrides(provider, model, base_url, spoiler_mode), "upload", title or None)


# ------------------------------------------------------------------ model & API settings (local user only)

def local_only(request: Request) -> None:
    """Model settings and keys are for the person at this computer: never the public demo, never
    another machine, never a request made by some other website open in the browser."""
    if PUBLIC:
        raise HTTPException(403, "Model settings are not available in the public demo.")
    if not (_is_local(request) or _signed_in(request)):
        raise HTTPException(403, "Model settings can only be changed from this computer or after signing in.")
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host", ""):
        raise HTTPException(403, "Cross-site request refused.")
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "Cross-site request refused.")
    if request.method in ("POST", "PUT") and "application/json" not in request.headers.get("content-type", ""):
        raise HTTPException(415, "JSON body required.")


def _locked() -> str:
    if os.environ.get("HOOKFORGE_PROVIDER"):
        return "Set by the server environment (HOOKFORGE_PROVIDER). Restart without it to choose here."
    return ""


def _key_status(pid: str, saved: Dict) -> Dict:
    cfg = keystore.profile_config(pid, saved["profiles"].get(pid))
    m = ModelConfig(**{k: v for k, v in cfg.items() if k in ModelConfig.__dataclass_fields__})
    _, host, source = keystore.resolve_key(m)
    needed = bool(cfg.get("api_key_env")) or pid == "custom"
    return {"needed": needed and cfg["provider"] != "none", "configured": bool(source), "source": source,
            "host": cfg["key_host"], "host_ok": (not source) or host == cfg["key_host"]}


def model_view() -> Dict:
    pre = keystore.presets()
    saved = keystore.load_profiles()
    nxt = settings_for().model
    _, _, src = keystore.resolve_key(nxt) if nxt.enabled else (None, "", "")
    url = nxt.base_url or {"anthropic": "https://api.anthropic.com", "openai_compat": "https://api.openai.com/v1"}.get(nxt.provider, "")
    sendable = bool(nxt.enabled and nxt.key_for(url))         # what the next run will really send
    provs = {}
    for pid, p in pre["providers"].items():
        cfg = keystore.profile_config(pid, saved["profiles"].get(pid))
        provs[pid] = {"label": p["label"], "note": p.get("note", ""), "models": p.get("models", []),
                      "editable": p.get("editable", []), "default_model": p.get("default_model", ""),
                      "saved": {k: cfg.get(k, "") for k in ("model", "base_url", "auth_header", "auth_scheme",
                                                             "token_param", "structured")} | {"label": saved["profiles"].get(pid, {}).get("label", "")},
                      "key": _key_status(pid, saved)}
    return {"locked": _locked(), "active": saved.get("active", ""), "order": pre["order"], "providers": provs,
            "disclaimer": pre["disclaimer"], "verified": pre["verified"],
            "next_run": {"provider": nxt.provider, "profile": nxt.profile, "model": nxt.model,
                         "endpoint_host": keystore.host_of(nxt.base_url, nxt.provider) if nxt.enabled else "",
                         "key_configured": sendable, "key_source": src if sendable else "",
                         "key_other_host": bool(src) and not sendable}}


class ModelReq(BaseModel):
    profile: str
    model: str = ""
    base_url: str = ""
    label: str = ""
    auth_header: str = ""
    auth_scheme: Optional[str] = None
    token_param: Optional[str] = None
    structured: str = ""
    api_key: Optional[SecretStr] = None
    remember: bool = False
    activate: bool = True


def _check(ok: bool, msg: str) -> None:
    if not ok:
        raise HTTPException(400, msg)


@app.get("/api/model", dependencies=[Depends(local_only)])
def get_model():
    return model_view()


@app.post("/api/model", dependencies=[Depends(local_only)])
def set_model(req: ModelReq):
    if _locked():
        raise HTTPException(409, _locked())
    pre = keystore.presets()["providers"]
    _check(req.profile in pre, "Unknown provider.")
    p, editable = pre[req.profile], set(pre[req.profile].get("editable", []))
    saved = keystore.load_profiles()
    prof = dict(saved["profiles"].get(req.profile, {}))
    if req.model:
        _check(bool(re.fullmatch(r"[\w.:/@+\-\[\]]{1,200}", req.model)), "Model ID contains unsupported characters.")
        prof["model"] = req.model
    if req.base_url and "base_url" in editable:
        u = urlparse(req.base_url.strip())
        _check(u.scheme in ("http", "https") and bool(u.hostname), "Endpoint must be an http(s) URL.")
        _check(u.scheme == "https" or u.hostname in ("localhost", "127.0.0.1", "::1"),
               "Use https for remote endpoints (http is allowed only for this computer).")
        _check(not (u.username or u.password or u.query), "Put the key in the API key field, not in the URL.")
        prof["base_url"] = req.base_url.strip().rstrip("/")
    if "label" in editable and req.label:
        prof["label"] = req.label.strip()[:60]
    if "auth_header" in editable and req.auth_header:
        _check(bool(re.fullmatch(r"[A-Za-z0-9\-]{1,64}", req.auth_header)), "Invalid auth header name.")
        prof["auth_header"] = req.auth_header
    if "auth_scheme" in editable and req.auth_scheme is not None:
        _check(bool(re.fullmatch(r"[\w\-]{0,32}", req.auth_scheme)), "Invalid auth scheme.")
        prof["auth_scheme"] = req.auth_scheme
    if "token_param" in editable and req.token_param is not None:
        _check(bool(re.fullmatch(r"[a-z_]{0,40}", req.token_param)), "Invalid token parameter name.")
        prof["token_param"] = req.token_param
    if "structured" in editable and req.structured:
        _check(req.structured in ("json_schema", "json_object", "prompt"), "Invalid structured-output mode.")
        prof["structured"] = req.structured
    if req.profile == "custom" and req.activate:
        _check(bool(prof.get("base_url")) and bool(prof.get("model")), "A custom endpoint needs an endpoint URL and a model ID.")
    saved["profiles"][req.profile] = prof
    if req.activate:
        saved["active"] = req.profile
    keystore.save_profiles(saved)
    if req.api_key is not None and req.api_key.get_secret_value().strip():
        _check(req.profile != "none", "Rules-only mode does not use a key.")
        host = keystore.profile_config(req.profile, prof)["key_host"]
        _check(bool(host), "Set the endpoint URL before adding its key.")
        keystore.STORE.set(req.profile, req.api_key.get_secret_value().strip(), host, remember=req.remember)
    return model_view()


@app.delete("/api/model/key/{profile}", dependencies=[Depends(local_only)])
def clear_model_key(profile: str):
    _check(profile in keystore.presets()["providers"], "Unknown provider.")
    keystore.STORE.clear(profile)
    return model_view()


@app.post("/api/open/{run_id}", dependencies=[Depends(public_readonly)])
def open_run(run_id: str):
    for r in list_runs():
        if r["run_id"] == run_id:
            STATE["run"] = load_run(Path(r["dir"]), settings_for())
            return {"loaded": run_id}
    raise HTTPException(404, "Unknown run.")


# ------------------------------------------------------------------ series intelligence

@app.get("/api/overview")
def overview():
    r = current()
    eps = []
    for ep in r.series.episodes:
        bs = [r.beats[e.event_id] for e in ep.events]
        # 20-bin intensity curve per episode for the heat strip
        bins = [0.0] * 20
        for e, b in zip(ep.events, bs):
            k = min(19, int(e.start / max(ep.duration, 1) * 20))
            bins[k] = max(bins[k], b.intensity)
        eps.append({"number": ep.number, "logline": ep.logline, "summary": r.bible.episode_summaries.get(ep.number, ""),
                    "duration": ep.duration, "scenes": len(ep.scenes), "events": len(ep.events),
                    "dialogue": sum(e.kind == "dialogue" for e in ep.events),
                    "max_hook": max((b.hook_value for b in bs), default=0), "max_cliff": max((b.cliff_value for b in bs), default=0),
                    "curve": [round(x, 2) for x in bins],
                    "candidates": sum(1 for c, _, _ in r.rows if ep.number in c.episodes)})
    return {"run_id": r.run_id, "manifest": r.manifest, "title": r.series.title, "bible": r.bible.model_dump(),
            "episodes": eps, "spoiler_mode": r.manifest.get("effective_spoiler_mode")}


@app.get("/api/episode/{n}")
def episode(n: int):
    r = current()
    try:
        ep = r.series.episode(n)
    except KeyError:
        raise HTTPException(404, "No such episode")
    return {"number": n, "logline": ep.logline, "continuity": ep.continuity, "duration": ep.duration,
            "scenes": [s.model_dump() for s in ep.scenes],
            "events": [{**e.model_dump(), "tc": fmt_ts(e.start), "beat": r.beats[e.event_id].model_dump()} for e in ep.events],
            "promos": [c.candidate_id for c, _, _ in r.rows if n in c.episodes][:20],
            # where each ranked promo sits on this episode's timeline (Story World overlay)
            "promo_spans": [{"candidate_id": c.candidate_id, "title": c.title, "rank": i + 1, "final": f, "mode": c.mode,
                             "spoiler": c.spoiler.label, "runtime": c.runtime,
                             "spans": [[s.start, s.end] for s in c.segments if s.episode == n]}
                            for i, (c, f, _) in enumerate(r.rows) if n in c.episodes][:30]}


# ------------------------------------------------------------------ promos

def card(r: Run, c, f, notes, rank=None):
    d = cand_dict(c, r.idx, f, notes)
    d.pop("cut_variants", None)
    d["rank"] = rank
    d["near_duplicates"] = r.dups.get(c.candidate_id, [])
    return d


@app.get("/api/promos")
def promos(view: str = "ranked", limit: int = 60):
    r = current()
    if view == "slate":
        pos = {c.candidate_id: (i + 1, c, f, n) for i, (c, f, n) in enumerate(r.rows)}
        items = []
        for s in r.slate:
            i, c, f, n = pos[s["candidate_id"]]
            items.append({**card(r, c, f, n, i), "slate": s})
        return {"items": items, "plan": r.plan, "original_plan": r.baseline_plan, "dropped": _dropped(r),
                "decisions": len(project_feedback(r))}
    return {"items": [card(r, c, f, n, i + 1) for i, (c, f, n) in enumerate(r.rows[:limit])], "total": len(r.rows)}


def _dropped(r: Run) -> List[Dict]:
    """Promos in the original recommendation that are not in the slate after editor decisions, with the reason."""
    from hookforge.rank import similarity
    now = {p["candidate_id"] for p in r.plan}
    pos = {c.candidate_id: (i + 1, c, f) for i, (c, f, _) in enumerate(r.rows)}
    picks = [pos[x][1] for x in now if x in pos]
    best = r.rows[0][1] if r.rows else 0.0
    out = []
    for p in r.baseline_plan:
        cid = p["candidate_id"]
        if cid in now or cid not in pos:
            continue
        rank_, c, f = pos[cid]
        sim = max((similarity(c, o, r.sem) for o in picks), default=0.0)
        if f < best - 0.12:
            why = (f"score {f:.3f} is now below the slate's quality bar ({best - 0.12:.3f} = top score {best:.3f} − 0.12); "
                   "decisions raised other promos' scores")
        elif sim >= 0.55:
            why = f"too similar ({sim:.2f}) to a promo now in the slate"
        else:
            why = "another promo added more variety after the decisions"
        if c.feedback_notes and "rejected by editor" in c.feedback_notes:
            why = "rejected by the editor"
        out.append({"candidate_id": cid, "title": c.title, "original_slot": p["slot"], "rank": rank_, "final": f, "why": why})
    return out


@app.get("/api/promo/{cid}")
def promo(cid: str):
    r = current()
    try:
        c = r.cand(cid)
    except KeyError:
        raise HTTPException(404, "Unknown candidate")
    row = next(((i + 1, f, n) for i, (x, f, n) in enumerate(r.rows) if x.candidate_id == cid), (None, None, []))
    if not c.cut_variants and c.valid:
        from hookforge.cutlab import variants
        c.cut_variants = variants(c, r.tls, r.beats, r.bible, r.series)
    d = card(r, c, row[1], row[2], row[0])
    d["cut_variants"] = c.cut_variants
    trans, acc = [], 0.0
    for si, s in enumerate(c.segments):
        for ev in r.tls[s.episode].events_in(s.start, s.end):
            b = r.beats[ev.event_id]
            trans.append({"offset": round(acc + max(0.0, ev.start - s.start), 2), "segment": si, **ev.model_dump(),
                          "tc": fmt_ts(ev.start), "beat": b.model_dump(),
                          "is_hook": ev.event_id == c.hook_event_id, "is_cliff": ev.event_id == c.cliff_event_id})
        acc += s.end - s.start
    d["transcript"] = trans
    d["context"] = [{"episode": n, "summary": r.bible.episode_summaries.get(n, "")} for n in c.episodes]
    e = decision_map(r).get(cid)                  # this project's saved decision for this promo, if any
    d["editor"] = {"decision": e["decision"] if e and e.get("decision") in ("approve", "reject") else "none",
                   "reasons": list(e.get("reasons", [])) if e else [], "note": e.get("note", "") if e else "",
                   "ts": e.get("ts") if e else None}
    return d


class FB(BaseModel):
    candidate_id: str
    decision: str              # approve | reject | neutral
    reasons: List[str] = []
    note: str = ""


@app.post("/api/feedback", dependencies=[Depends(public_readonly)])
def feedback(fb: FB):
    r = current()
    c = r.cand(fb.candidate_id)
    rec = FeedbackStore(r.settings.feedback_file).add(c, fb.decision, fb.reasons, fb.note, r.run_id)
    rerank(r)
    return {"saved": rec, "preferences": preferences(project_feedback(r))}


@app.get("/api/feedback")
def get_feedback():
    r = current()
    entries = project_feedback(r)                 # this project's decisions only
    return {"entries": entries, "preferences": preferences(entries), "run_id": r.run_id}


@app.delete("/api/feedback", dependencies=[Depends(public_readonly)])
def clear_feedback():
    r = current()
    FeedbackStore(r.settings.feedback_file).clear_for(r.run_id)   # other projects keep their decisions
    rerank(r)
    return {"cleared": True}


class Mode(BaseModel):
    spoiler_mode: str


@app.post("/api/spoiler_mode", dependencies=[Depends(public_readonly)])
def set_mode(m: Mode):
    r = current()
    if m.spoiler_mode not in ("conservative", "balanced", "aggressive"):
        raise HTTPException(400, "bad mode")
    r.settings.spoiler_mode = m.spoiler_mode
    rerank(r)
    return {"spoiler_mode": r.manifest.get("effective_spoiler_mode")}


class Brief(BaseModel):
    brief: str


@app.post("/api/brief", dependencies=[Depends(public_readonly)])
def brief(b: Brief):
    r = current()
    if not b.brief.strip():
        raise HTTPException(400, "Empty brief")
    res = search_brief(r, b.brief.strip()[:500])
    byid = {c.candidate_id: (i + 1, c, f, n) for i, (c, f, n) in enumerate(r.rows)}
    res["items"] = [{**card(r, byid[x["candidate_id"]][1], byid[x["candidate_id"]][2], byid[x["candidate_id"]][3],
                            byid[x["candidate_id"]][0]), "relevance": x["relevance"], "brief_score": x["score"]}
                    for x in res["results"] if x["candidate_id"] in byid]
    return res


@app.get("/api/quality")
def quality():
    r = current()
    from hookforge.evaluate.report import quality_report
    return {"report": quality_report(r), "issues": [i.model_dump() for i in r.series.issues if i.severity != "info"][:300],
            "info_issues": sum(1 for i in r.series.issues if i.severity == "info"),
            "rejected": [{"candidate_id": c.candidate_id, "mode": c.mode, "origin": c.origin, "runtime": c.runtime,
                          "reasons": [x.message for x in c.risks if x.severity == "block"]} for c in r.rejected],
            "proposals": r.manifest.get("llm_proposals", []), "manifest": r.manifest}


@app.get("/api/export/{fmt}")
def export(fmt: str):
    r = current()
    if fmt == "md":
        return PlainTextResponse(markdown(r), headers={"Content-Disposition": f'attachment; filename="hookforge_{r.run_id}.md"'})
    if fmt == "csv":
        return Response(csv_text(r), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="hookforge_{r.run_id}.csv"'})
    if fmt == "json":
        data = [card(r, c, f, n, i + 1) for i, (c, f, n) in enumerate(r.rows)]
        return Response(json.dumps({"run_id": r.run_id, "slate": r.slate, "posting_plan": r.plan,
                                    "original_posting_plan": r.baseline_plan, "dropped_from_original": _dropped(r),
                                    "editor_decisions": project_feedback(r), "ranked": data}, indent=1),
                        media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="hookforge_{r.run_id}.json"'})
    raise HTTPException(400, "fmt must be md, csv or json")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
