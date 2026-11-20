"""Scene-discovery pilot: add Gemini-led clips for a few episodes to a STORED run, without touching it.

    source run (read-only) ──load_run (0 calls)──► + discovery (1 call/episode) ──► clip builder (code)
        ──► judge new clips (2 calls each, capped) ──► rerank everything ──► new pilot folder + report

Protection of the source run: it is only read (load_run), every file in it is hashed before and after, and the
pilot refuses to write inside it. Stored editor feedback is NOT applied (an empty feedback file is used), so the
comparison is not skewed by earlier approvals.

Caching / resume: every successful model reply is cached on disk by LLMClient under a key covering provider,
model, prompt set, task, schema and the exact prompt text. Rerunning the same command serves those from cache and
only calls the model for what is missing or failed. `max_new_calls` caps new calls per invocation.
`execute=False` (the default) attaches no model at all: a dry run that builds the report from cache only.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import time
from pathlib import Path
from statistics import mean
from typing import Dict, List, Optional, Sequence

from .config import ModelConfig, Settings, load_settings
from .discover.scene_builder import build_clips
from .evaluate.checks import premise_window
from .evaluate.evidence import reveal_vocabulary, rule_explanation, situation_similarity, spoiler_evidence
from .intel import llm_stages as L
from .intel.discovery import DEFAULT_VERSION, discover_scenes, discovery_fingerprint
from .llm.base import LLMClient
from .llm.providers import build_provider
from .models import PromoCandidate
from .pipeline import LEVEL_LABEL, cut_key, load_run, merge_judgement, rerank, write_outputs

log = logging.getLogger("hookforge.pilot")
TOKENS_PER_CHAR = 0.33          # measured on the 50 logged episode-analysis calls of the v2 run (system + user text)


def estimate_tokens(system_chars: int, prompt_chars: int) -> int:
    """ESTIMATE of a call's input tokens (system prompt + user prompt), from characters. Not API-reported usage."""
    return round((system_chars + prompt_chars) * TOKENS_PER_CHAR)


def pilot_model_config(configured: ModelConfig, src_manifest: Dict):
    """Model for the pilot. An explicitly configured model (env / toml / CLI) wins; otherwise the model recorded
    in the source run, so new clips are judged by the same model as the existing ones (and its cache is reused)."""
    if configured.enabled:
        return configured, "configured"
    rec = dict(src_manifest.get("model") or {})
    rec.pop("api_key_present", None)
    if ModelConfig(**{k: v for k, v in rec.items() if k in ModelConfig.__dataclass_fields__}).enabled:
        return ModelConfig(**{k: v for k, v in rec.items() if k in ModelConfig.__dataclass_fields__}), "source run manifest"
    return configured, "configured (none)"


def pilot_engine(client: LLMClient, execute: bool) -> str:
    """The engine this pilot actually used — never inherited from the source run."""
    if not client.enabled:
        return "rules (dry run, no model attached)" if not execute else "rules (no model available)"
    if client.calls == 0 and client.cache_hits == 0:
        return f"rules (model {client.label()} failed)"
    return client.label()


def source_of(c: PromoCandidate) -> str:
    if c.origin.startswith("discovery"):
        return "discovery"
    if c.origin.startswith("llm"):
        return "gemini_idea"            # episode-analysis proposals, including length-fixed ones
    return "rules" if c.origin == "rules" else c.origin


def hash_tree(d: Path) -> Dict[str, str]:
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(d.rglob("*")) if p.is_file()}


def run_pilot(source_run, episodes: Sequence[int] = (13, 36, 45), name: str = "", settings: Optional[Settings] = None,
              execute: bool = False, max_new_calls: int = 40, keep: int = 6, judge_per_episode: int = 6,
              max_units: int = 8, version: str = DEFAULT_VERSION, provider=None) -> Dict:
    settings = copy.deepcopy(settings or load_settings())
    source = Path(source_run).resolve()
    if not (source / "manifest.json").exists():
        raise FileNotFoundError(f"{source} is not a HookForge run folder")
    eps = [int(e) for e in episodes]
    name = name or f"pilot-discovery-{version}-e{'-'.join(map(str, eps))}"
    pilot_dir = (Path(settings.runs_dir) / name).resolve()
    if pilot_dir == source or source in pilot_dir.parents:
        raise ValueError("The pilot folder must not be the source run or inside it.")
    pilot_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    before = hash_tree(source)

    # ---------------------------------------------------------------- reopen the stored run (no model calls)
    settings.feedback_file = pilot_dir / "_no_feedback.json"          # never created: no stored feedback applied
    r = load_run(source, settings)
    missing = [n for n in eps if n not in r.tls]
    if missing:
        raise ValueError(f"Episodes not in the source run: {missing}")
    src_manifest = json.loads((source / "manifest.json").read_text())
    r.settings.model, model_source = pilot_model_config(r.settings.model, src_manifest)
    provider_error = ""
    if provider is None and execute:
        try:
            provider = build_provider(r.settings.model)
        except Exception as e:     # no key / bad config: fall back, report it
            log.warning("provider unavailable: %s", e)
            provider_error = f"{type(e).__name__}: {e}"
            provider = None
    client = LLMClient(r.settings.model, provider if execute else None, r.settings.cache_dir,
                       pilot_dir / "03_raw_model_responses", r.settings.prompt_set)
    client.max_new_calls = max_new_calls
    system = L.prompt("system", r.settings.prompt_set)

    # ---------------------------------------------------------------- discovery (1 call per episode)
    if client.enabled:
        disc = discover_scenes(client, r.series, r.bible, eps, system, max_units, version)
    else:
        from .intel.discovery import render
        disc = {n: {"ok": False, "units": [], "cached": False, "usage": {}, "prompt_chars": len(render(r.series, r.bible, n, max_units, version)),
                    "error": "dry run (no model attached)" if not execute else "no model available"} for n in eps}
    for d in disc.values():
        d["system_chars"] = len(system)
    ddir = pilot_dir / "02_discovery"
    ddir.mkdir(exist_ok=True)
    for n, d in disc.items():
        (ddir / f"ep{n:03d}.json").write_text(json.dumps({**d, "units": [u.model_dump() for u in d["units"]]}, indent=1, default=str))

    # ---------------------------------------------------------------- build clips in code
    existing = {cut_key(c): c.candidate_id for c in r.candidates if c.valid}
    origin = f"discovery:{client.label()}" if client.enabled else "discovery"
    new: Dict[int, List[PromoCandidate]] = {}
    build_reports = {}
    for n in eps:
        if not disc[n]["ok"]:
            new[n], build_reports[n] = [], {"episode": n, "skipped": disc[n]["error"]}
            continue
        kept, rep = build_clips(r.series, r.tls, r.beats, r.bible, r.idx, n, disc[n]["units"], origin, existing, keep=keep)
        for c in kept:
            rule_explanation(c, r.tls, r.beats)
            existing[cut_key(c)] = c.candidate_id
        new[n], build_reports[n] = kept, rep

    # ---------------------------------------------------------------- judge new clips with the existing rubric
    pw = premise_window(len(r.series.episodes))
    judged = 0
    for n in eps:
        for c in new[n][:judge_per_episode]:
            if not client.enabled:
                break
            zc, ej = L.judge(client, c, r.tls, r.bible, system)
            merge_judgement(c, zc, ej, r.idx, client.label(), r.tls)
            judged += bool(zc and ej)
            if ej is not None and max(c.episodes) <= pw and c.spoiler.level > 1:     # same premise policy as the pipeline
                c.spoiler.note = f"[policy: material from the first {pw} episodes is premise; model said level {c.spoiler.level}] " + c.spoiler.note
                c.spoiler.level, c.spoiler.label = 1, "premise"
    vocab = reveal_vocabulary(r.series, r.bible, pw)
    for n in eps:
        for c in new[n]:
            spoiler_evidence(c, r.series, r.bible, r.tls, vocab, pw)
            c.spoiler.label = LEVEL_LABEL.get(c.spoiler.level, c.spoiler.label)

    # ---------------------------------------------------------------- rerank everything, write a NEW run folder
    r.candidates += [c for n in eps for c in new[n]]
    r.sem = None
    rerank(r)
    r.run_id, r.run_dir, r.client = pilot_dir.name, pilot_dir, client
    stats = client.stats()
    complete = all(disc[n]["ok"] for n in eps) and judged == sum(min(len(new[n]), judge_per_episode) for n in eps)
    status = "dry_run" if not execute else ("complete" if complete else "incomplete")
    r.manifest = {**{k: v for k, v in src_manifest.items() if k in ("input", "model", "prompt_set", "prompts", "spoiler_mode", "reproduce")},
                  **{k: r.manifest[k] for k in ("feedback", "effective_spoiler_mode") if k in r.manifest},
                  "run_id": pilot_dir.name, "status": status,
                  "engine": pilot_engine(client, execute), "source_engine": src_manifest.get("engine"), "stages": src_manifest.get("stages", {}), "errors": [],
                  "pilot": {"source_run": source.name, "episodes": eps, "execute": execute, "discovery_prompts": discovery_fingerprint(version),
                            "model": r.settings.model.public(), "model_source": model_source, "provider_error": provider_error,
                            "settings": {"max_new_calls": max_new_calls, "keep": keep, "judge_per_episode": judge_per_episode,
                                         "max_units": max_units}, "feedback": "none applied", "llm": stats,
                            "resume": "rerun the same command; cached replies are reused and only missing calls are made"},
                  "counts": {"candidates": len(r.candidates), "valid": len(r.rows), "discovery_added": sum(len(v) for v in new.values())}}
    write_outputs(r)

    report = _report(r, eps, disc, build_reports, stats, execute, judge_per_episode)
    report["seconds"] = round(time.time() - t0, 1)
    after = hash_tree(source)
    report["source_run_unchanged"] = before == after
    report["source_files_hashed"] = len(before)
    (pilot_dir / "pilot_report.json").write_text(json.dumps(report, indent=1, default=str))
    (pilot_dir / "pilot_report.md").write_text(_markdown(report))
    if before != after:
        raise RuntimeError(f"Source run {source.name} changed during the pilot — investigate before using the results.")
    return report


def _report(r, eps, disc, build_reports, stats, execute, judge_per_episode) -> Dict:
    rank_of = {c.candidate_id: i for i, (c, _, _) in enumerate(r.rows, 1)}
    by_id = {c.candidate_id: c for c, _, _ in r.rows}
    per_ep = {}
    for n in eps:
        clips = [c for c, _, _ in r.rows if c.episodes == [n]]
        sources = {}
        for src in ("rules", "gemini_idea", "discovery"):
            cs = sorted((c for c in clips if source_of(c) == src), key=lambda c: rank_of[c.candidate_id])
            sources[src] = {
                "valid_clips": len(cs), "model_judged": sum(c.judged_by != "rules" for c in cs),
                "ranks": [rank_of[c.candidate_id] for c in cs],
                "top3_mean_overall": round(mean(c.scores.overall for c in cs[:3]), 3) if cs else None,
                "zero_context": {v: sum(c.zero_context.verdict == v for c in cs) for v in ("clear", "partly_clear", "confusing")},
                "spoiler_levels": [c.spoiler.level for c in cs], "spoiler_raised_by_evidence": sum(bool(c.spoiler.evidence) for c in cs),
                "ids": [c.candidate_id for c in cs]}
        overlap = []
        for c in (x for x in clips if source_of(x) == "discovery"):
            others = [o for o in clips if source_of(o) != "discovery"]
            best = max(((situation_similarity(c, o, r.sem or {})[0], o.candidate_id) for o in others), default=(0.0, None))
            overlap.append({"candidate_id": c.candidate_id, "most_similar_existing": best[1], "situation_similarity": round(best[0], 3)})
        d = disc[n]
        est = estimate_tokens(d.get("system_chars", 0), d.get("prompt_chars", 0))
        per_ep[n] = {"discovery_call": {"ok": d["ok"], "cached": d["cached"], "error": d.get("error", ""), "units": len(d["units"]),
                                        "system_chars": d.get("system_chars"), "prompt_chars": d.get("prompt_chars"),
                                        "estimated_input_tokens": est,
                                        # actual usage as reported by the API (for a cached reply: the original call's usage)
                                        "api_reported_usage": d.get("usage") or None},
                     "build": build_reports[n], "sources": sources, "discovery_overlap": overlap}
    return {"pilot_run": r.run_id, "source_run": r.manifest["pilot"]["source_run"], "execute": execute, "episodes": eps,
            "engine": r.manifest["engine"], "source_engine": r.manifest.get("source_engine"),
            "estimated_discovery_input_tokens": {n: per_ep[n]["discovery_call"]["estimated_input_tokens"] for n in eps},
            "status": r.manifest["status"], "llm": stats, "per_episode": per_ep,
            "top_ranked_discovery": [{"rank": rank_of[c.candidate_id], "id": c.candidate_id, "episode": c.episodes[0],
                                      "runtime": c.runtime, "judged_by": c.judged_by, "spoiler": c.spoiler.label}
                                     for c in sorted((by_id[i] for i in by_id if source_of(by_id[i]) == "discovery"),
                                                     key=lambda c: rank_of[c.candidate_id])[:10]],
            "note": "Rank and judge scores are supporting evidence only; the human blind rating decides (sheet not generated yet)."}


def _markdown(rep: Dict) -> str:
    L_ = [f"# Scene-discovery pilot — `{rep['pilot_run']}`", "",
          f"Source run `{rep['source_run']}` (unchanged: {rep.get('source_run_unchanged')}) · episodes {rep['episodes']} · "
          f"status **{rep['status']}** · model calls {rep['llm'].get('calls')} new, {rep['llm'].get('cache_hits')} cached, "
          f"{rep['llm'].get('failures')} failed · API-reported tokens (new calls only) in {rep['llm'].get('input_tokens')} / "
          f"out {rep['llm'].get('output_tokens')}", "",
          f"Engine used by this pilot: **{rep['engine']}** · existing clips come from the source run (engine {rep['source_engine']}).", ""]
    if not rep["execute"]:
        L_ += ["**Dry run:** no model attached. Discovery shows estimated prompt sizes only.", ""]
    for n, e in rep["per_episode"].items():
        dc, b = e["discovery_call"], e["build"]
        L_ += [f"## Episode {n}", "",
               f"Discovery: ok={dc['ok']} cached={dc['cached']} units={dc['units']} · ESTIMATED input ≈ {dc['estimated_input_tokens']} tokens "
               f"(system + prompt) · API-reported: " + (f"in {dc['api_reported_usage'].get('input_tokens')} / out {dc['api_reported_usage'].get('output_tokens')}"
                                                       if dc["api_reported_usage"] else "none (no call made)")
               + (f" — {dc['error']}" if dc["error"] else ""), ""]
        if "skipped" not in b:
            L_ += [f"Built {b['built']} cuts → {b['valid']} valid → kept {b['kept']}; "
                   f"{len(b['duplicates_of_existing'])} identical to existing clips; {len(b['rejected'])} rejected combinations.", ""]
        L_ += ["| Source | Valid | Judged | Ranks | Top-3 mean score | Clear / partly / confusing |", "|---|---|---|---|---|---|"]
        for s, v in e["sources"].items():
            z = v["zero_context"]
            L_.append(f"| {s} | {v['valid_clips']} | {v['model_judged']} | {v['ranks'][:6]} | {v['top3_mean_overall']} | "
                      f"{z['clear']} / {z['partly_clear']} / {z['confusing']} |")
        L_.append("")
    L_.append(rep["note"])
    return "\n".join(L_)
