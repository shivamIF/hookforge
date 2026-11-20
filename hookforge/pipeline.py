"""End-to-end orchestration. One call = one reproducible, logged run folder.

    parse → beat map (rules) → [LLM: episode analysis → aliases → beat merge → series synthesis]
          → story bible → candidates (rules + LLM proposals) → validate → rule risks
          → [LLM: blinded zero-context test + editorial judge on the shortlist]
          → feedback → rank → slate → posting plan → cut variants → export
"""
from __future__ import annotations

import csv
import io
import json
import logging
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import __version__
from .brief import interpret_rules, normalise, passes, relevance
from .config import Settings, load_settings
from .cutlab import variants
from .discover.candidates import finalize, gen_cross, gen_multibeat, gen_single, repair_duration, resolve_proposal
from .evaluate.checks import integrity_rules, premise_window, spoiler_rules, validate
from .feedback import FeedbackStore, apply as apply_feedback, preferences
from .ingest.parser import fmt_ts, parse_series, resolve_aliases
from .intel import llm_stages as L
from .intel.beats import beat_map
from .intel.story import build_bible_rules
from .llm.base import LLMClient
from .llm.providers import build_provider
from .models import Beat, Event, PromoCandidate, Risk, Series, Spoiler, StoryBible, ZeroContext
from .rank import portfolio, posting_plan, rank, redundancy
from .timeline import EpisodeTimeline

log = logging.getLogger("hookforge")
LEVEL_LABEL = {0: "none", 1: "premise", 2: "escalation", 3: "twist", 4: "series-defining"}


@dataclass
class Run:
    run_id: str
    run_dir: Path
    settings: Settings
    series: Series
    bible: StoryBible
    beats: Dict[str, Beat]
    tls: Dict[int, EpisodeTimeline]
    idx: Dict[str, Event]
    candidates: List[PromoCandidate]
    client: LLMClient
    manifest: Dict = field(default_factory=dict)
    rows: list = field(default_factory=list)
    slate: list = field(default_factory=list)
    plan: list = field(default_factory=list)
    dups: dict = field(default_factory=dict)
    rejected: list = field(default_factory=list)
    sem: Optional[dict] = None          # situation vectors (v2+ ranking)
    baseline_slate: list = field(default_factory=list)   # recommendation before any editor decision
    baseline_plan: list = field(default_factory=list)

    @property
    def legacy(self) -> bool:
        """Prompt set v1 = the original recorded run: keep its ranking logic so it replays exactly."""
        return self.settings.prompt_set == "v1"

    def cand(self, cid: str) -> PromoCandidate:
        for c in self.candidates:
            if c.candidate_id == cid:
                return c
        raise KeyError(cid)


def _attach_file_log(run_dir: Path) -> logging.Handler:
    h = logging.FileHandler(run_dir / "run.log")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger("hookforge").addHandler(h)
    logging.getLogger("hookforge").setLevel(logging.INFO)
    return h


def run_pipeline(source, settings: Optional[Settings] = None, run_name: str = "",
                 progress: Optional[Callable[[str, float], None]] = None, title: Optional[str] = None) -> Run:
    settings = settings or load_settings()
    prog = progress or (lambda msg, frac: None)
    t0 = time.time()
    run_id = time.strftime("%Y%m%d-%H%M%S") + (f"-{run_name}" if run_name else "")
    run_dir = Path(settings.runs_dir) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    handler = _attach_file_log(run_dir)
    manifest: Dict = {"run_id": run_id, "hookforge_version": __version__, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
                      "status": "running", "model": settings.model.public(), "prompt_set": settings.prompt_set,
                      "spoiler_mode": settings.spoiler_mode, "stages": {}, "errors": []}
    try:
        # ---------------------------------------------------------------- parse
        prog("Parsing screenplays", 0.02)
        series = parse_series(source, title=title)
        manifest["input"] = {"title": series.title, "input_id": series.input_id, "episodes": len(series.episodes),
                             "events": sum(len(e.events) for e in series.episodes)}
        log.info("parsed input_id=%s episodes=%d events=%d issues=%d", series.input_id, len(series.episodes),
                 manifest["input"]["events"], len(series.issues))
        if not series.episodes:
            raise ValueError("No parseable episodes in the input.")
        tls = {e.number: EpisodeTimeline(e) for e in series.episodes}
        idx = series.event_index()

        # ---------------------------------------------------------------- model client
        provider = None
        try:
            provider = build_provider(settings.model)
        except Exception as e:  # misconfiguration must not kill the run: fall back loudly
            manifest["errors"].append(f"model provider unavailable, using rule engine: {e}")
            log.warning("provider unavailable: %s", e)
        raw_dir = run_dir / "03_raw_model_responses"
        client = LLMClient(settings.model, provider, settings.cache_dir, raw_dir, settings.prompt_set)
        system = L.prompt("system", settings.prompt_set)
        manifest["engine"] = client.label()
        manifest["prompts"] = L.prompt_fingerprint(settings.prompt_set)
        import shutil
        shutil.copytree(L.prompt_dir(settings.prompt_set), run_dir / "prompts_used", dirs_exist_ok=True)
        import hashlib
        src = sorted((Path(__file__).resolve().parent).rglob("*.py"))
        manifest["code_sha256"] = hashlib.sha256(b"".join(f.read_bytes() for f in src)).hexdigest()[:16]
        manifest["reproduce"] = {"input_id": series.input_id, "provider": settings.model.provider, "model": settings.model.model,
                                 "base_url": settings.model.base_url, "prompt_set": settings.prompt_set,
                                 "structured": settings.model.structured, "max_tokens": settings.model.max_tokens,
                                 "temperature": settings.model.temperature, "max_judge": settings.max_judge,
                                 "spoiler_mode": settings.spoiler_mode}

        # ---------------------------------------------------------------- intelligence
        prog("Building beat map", 0.08)
        bible = build_bible_rules(series)
        beats = beat_map(series.episodes, bible.protagonist)
        analyses: Dict[int, L.EpisodeAnalysisOut] = {}
        series_out = None
        if client.enabled:
            prog(f"Analysing {len(series.episodes)} episodes with {client.label()}", 0.12)
            analyses = L.analyse_episodes(client, series, system)
            manifest["stages"]["episode_analysis"] = {"ok": len(analyses), "failed": len(series.episodes) - len(analyses)}
            aliases = L.apply_aliases(series, analyses)
            series.speaker_aliases.update(aliases)
            resolve_aliases(series)
            manifest["stages"]["aliases"] = aliases
            bible = build_bible_rules(series)
            beats = beat_map(series.episodes, bible.protagonist)
            manifest["stages"]["beat_merge"] = L.merge_beats(beats, analyses, idx)
            prog("Synthesising the story bible", 0.45)
            series_out = L.synthesise(client, series, analyses, beats, idx, system)
            manifest["stages"]["series_synthesis"] = {"ok": series_out is not None}
            bible = L.bible_from_llm(bible, series_out, analyses, series, idx)

        # ---------------------------------------------------------------- candidates
        prog("Constructing promo candidates", 0.5)
        cands = gen_single(series, tls, beats, bible)
        cands += gen_multibeat(series, tls, beats, bible, cands)
        cands += gen_cross(series, tls, beats, bible)
        proposals_log = []
        if client.enabled:
            props = [(n, p) for n, a in analyses.items() for p in a.promos]
            props += [(0, p) for p in (series_out.trailers if series_out else [])]
            for n, p in props:
                mode = p.mode if p.mode in ("single", "multi_beat", "cross_episode") else "single"
                if mode == "single" and len(p.spans) > 1:
                    mode = "multi_beat"
                eps_in = {idx[s.start_event_id].episode for s in p.spans if s.start_event_id in idx}
                if len(eps_in) > 1:
                    mode = "cross_episode"
                c, probs = resolve_proposal(series, tls, beats, bible, idx, mode,
                                            [(s.start_event_id, s.end_event_id) for s in p.spans], p.hook_event_id,
                                            p.cliff_event_id, p.title, p.why_it_works, p.angle, origin=f"llm:{client.label()}")
                proposals_log.append({"episode": n, "title": p.title, "accepted": c is not None, "problems": probs,
                                      "candidate_id": c.candidate_id if c else None})
                if c:
                    if probs:
                        c.risks.append(Risk(code="grounding", severity="info", message="Model proposal adjusted: " + "; ".join(probs)))
                    cands.append(c)
            manifest["stages"]["llm_proposals"] = {"proposed": len(props), "resolved": sum(p["accepted"] for p in proposals_log)}
        # de-duplicate identical cuts (same segments)
        uniq: Dict[str, PromoCandidate] = {}
        for c in cands:
            key = cut_key(c)
            if key not in uniq or (c.origin.startswith("llm") and not uniq[key].origin.startswith("llm")):
                uniq[key] = c
        cands = list(uniq.values())

        # ---------------------------------------------------------------- validation + rule risks
        prog("Validating cuts against source", 0.58)
        for c in cands:
            validate(c, series, tls, idx)
            c.spoiler = spoiler_rules(c, series, bible, idx)
            c.risks = [r for r in c.risks if r.code != "integrity"] + integrity_rules(c, idx, tls)
            c.cut_variants = {}
        repaired, repair_dups = repair_invalid_proposals(cands, series, tls, beats, bible, idx)
        cands += repaired
        manifest["stages"]["duration_repairs"] = {"attempted_on": sum(1 for c in cands if not c.valid and c.origin.startswith("llm")),
                                                  "repaired_valid": sum(1 for c in repaired if c.valid),
                                                  "dropped_as_duplicate": repair_dups}
        valid = [c for c in cands if c.valid]
        legacy = settings.prompt_set == "v1"
        if not legacy:
            from .evaluate.evidence import rule_explanation
            for c in valid:
                rule_explanation(c, tls, beats)

        # ---------------------------------------------------------------- LLM judge (shortlist in v1, ALL valid from v2)
        if client.enabled and valid:
            prelim = rank(valid, settings.spoiler_mode, tiered=False)
            if legacy:
                shortlist = [r[0] for r in prelim[: settings.max_judge]]
                shortlist += [c for c in valid if c.origin.startswith("llm") and c not in shortlist][:20]
            else:
                # one rubric for every valid candidate, so all final scores are comparable
                shortlist = [r[0] for r in prelim]
            prog(f"Judging {len(shortlist)} candidates (blinded zero-context + editorial)", 0.62)

            def j(c):
                try:
                    return c, L.judge(client, c, tls, bible, system)
                except Exception as e:  # never let one judgement sink the run
                    log.warning("judge failed for %s: %s", c.candidate_id, e)
                    return c, (None, None)

            with ThreadPoolExecutor(max_workers=max(1, settings.model.concurrency)) as pool:
                judged = list(pool.map(j, shortlist))
            ok = 0
            pw = premise_window(len(series.episodes))
            expl_problems = 0
            for c, (zc, ej) in judged:
                expl_problems += bool(merge_judgement(c, zc, ej, idx, client.label(), tls))
                ok += bool(zc and ej)
                if ej is not None and max(c.episodes) <= pw and c.spoiler.level > 1:
                    c.spoiler.note = (f"[policy: material from the first {pw} episodes is premise; model said level "
                                      f"{c.spoiler.level}] " + c.spoiler.note)
                    c.spoiler.level, c.spoiler.label = 1, "premise"
            manifest["stages"]["judge"] = {"shortlist": len(shortlist), "valid": len(valid), "fully_judged": ok,
                                           "coverage": f"{ok}/{len(valid)}"}
            if not legacy:
                manifest["stages"]["explanations"] = {"model_explanations": sum(1 for c in valid if c.judged_by != "rules" and c.explanation),
                                                      "with_citation_problems": expl_problems}
        if not legacy:
            from .evaluate.evidence import reveal_vocabulary, spoiler_evidence
            pw = premise_window(len(series.episodes))
            vocab = reveal_vocabulary(series, bible, pw)
            before = {c.candidate_id: c.spoiler.level for c in valid}
            for c in valid:
                spoiler_evidence(c, series, bible, tls, vocab, pw)
            manifest["stages"]["spoiler_evidence"] = {
                "reveal_vocabulary_terms": len(vocab["singles"]), "reveal_vocabulary_pairs": len(vocab["pairs"]),
                "raised": sum(1 for c in valid if c.spoiler.level > before[c.candidate_id]),
                "with_evidence": sum(1 for c in valid if c.spoiler.evidence)}

        # ---------------------------------------------------------------- feedback + ranking
        prog("Ranking and building the slate", 0.9)
        r = Run(run_id, run_dir, settings, series, bible, beats, tls, idx, cands, client, manifest)
        rerank(r)
        for c, _, _ in r.rows[:25]:
            c.cut_variants = {}
        r.rejected = [c for c in cands if not c.valid]
        manifest["counts"] = {"candidates": len(cands), "valid": len(valid), "rejected": len(r.rejected),
                              "by_mode": {m: sum(c.mode == m for c in cands) for m in ("single", "multi_beat", "cross_episode")},
                              "by_origin": {"rules": sum(c.origin == "rules" for c in cands),
                                            "llm": sum(c.origin.startswith("llm") for c in cands)}}
        manifest["llm"] = client.stats()
        manifest["counts"]["by_judge"] = {"model": sum(1 for c in valid if c.judged_by != "rules"),
                                          "rules": sum(1 for c in valid if c.judged_by == "rules")}
        manifest["model_coverage"] = model_coverage(client, len(series.episodes))
        manifest["model_status"] = model_status(client, manifest["model_coverage"])
        if client.enabled and client.calls == 0 and client.cache_hits == 0:
            # every model call failed: say so instead of labelling rule output as model output
            manifest["errors"].append(f"all {client.failures} model calls to {client.label()} failed; "
                                      f"results below come from the rule engine only (see 03_raw_model_responses/*_failed)")
            manifest["engine"] = f"rules (model {client.label()} failed)"
        elif client.enabled and client.failures:
            manifest["errors"].append(f"{client.failures} model calls failed and fell back to rules for those items")
        if client.enabled and client.quota_exhausted:
            # never imply the whole run got AI analysis; the model was not switched
            manifest["errors"].append(f"model quota exhausted: {client.skipped} later model steps were not sent and used "
                                      f"rules only. The model was not switched; choose another model and rerun if needed.")
            if client.calls or client.cache_hits:
                manifest["engine"] = f"{client.label()} + rules (quota exhausted, partial)"
        manifest["llm_proposals"] = proposals_log
        manifest["status"] = "complete"
        manifest["seconds"] = round(time.time() - t0, 1)
        prog("Writing outputs", 0.97)
        write_outputs(r)
        prog("Done", 1.0)
        return r
    except Exception as e:
        manifest["status"] = "failed"
        manifest["errors"].append(f"{type(e).__name__}: {e}")
        log.error("run failed: %s\n%s", e, traceback.format_exc())
        (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
        raise
    finally:
        logging.getLogger("hookforge").removeHandler(handler)
        handler.close()


STAGE_NAMES = {"episode_analysis": "Episode analysis", "series_synthesis": "Series story bible",
               "zero_context": "First-time-viewer test", "editorial_judge": "Editorial judge",
               "creative_brief": "Creative brief"}


def model_coverage(client: LLMClient, n_episodes: int) -> Dict:
    """Which steps were analysed by the model, which used rules only, per stage (labelling only)."""
    out = {}
    for task, c in client.coverage.items():
        out[task] = {"stage": STAGE_NAMES.get(task, task), "model": c["ok"], "failed": c["failed"],
                     "not_sent_quota": c["skipped"], "rules_only_items": c["failed_items"] + c["skipped_items"]}
    ea = client.coverage.get("episode_analysis")
    if ea:
        out["episodes"] = {"total": n_episodes, "model_analysed": ea["ok"],
                           "rules_only": ea["failed"] + ea["skipped"]}
    return out


def model_status(client: LLMClient, coverage: Dict) -> Dict:
    """complete | partial | quota_exhausted | all_failed | rules_only — never 'complete' unless every step used the model."""
    if not client.enabled:
        return {"state": "rules_only", "message": "No model configured: every result comes from the rule engine."}
    ok, failed = client.calls + client.cache_hits, client.failures
    base = {"provider": client.cfg.provider, "model": client.cfg.model, "model_steps": ok, "failed_steps": failed,
            "not_sent_after_quota": client.skipped}
    if client.quota_exhausted:
        return {**base, "state": "quota_exhausted", "detail": client.quota_exhausted,
                "message": f"{client.label()} ran out of quota after {ok} model steps. {failed + client.skipped} steps "
                           f"used rules only. The model was not switched."}
    if ok == 0 and failed:
        return {**base, "state": "all_failed", "message": f"Every call to {client.label()} failed; rules only."}
    if failed:
        return {**base, "state": "partial", "message": f"{failed} of {ok + failed} model steps failed and used rules only."}
    return {**base, "state": "complete", "message": f"Every step was analysed by {client.label()}."}


def cut_key(c: PromoCandidate) -> str:
    """Identity of a cut: its exact segments. Two candidates with the same key are the same clip."""
    return "|".join(f"{s.episode}:{s.start:.2f}-{s.end:.2f}" for s in c.segments)


def repair_invalid_proposals(cands: List[PromoCandidate], series: Series, tls, beats, bible: StoryBible,
                             idx: Dict[str, Event]):
    """Length-fix model proposals that failed only on duration (see `repair_duration`).

    A refit can land on exactly the same cut as a candidate that already exists (e.g. a rule
    clip with the same hook), and the identical-cut de-duplication has already run by then.
    Such refits are dropped and reported, so one clip never takes two ranking places.
    Returns (repaired candidates, list of dropped duplicates)."""
    known = {cut_key(c): c.candidate_id for c in cands if c.valid}   # only valid clips can take a ranking place
    repaired: List[PromoCandidate] = []
    dropped: List[Dict[str, str]] = []
    for c in cands:
        if not c.valid and c.origin.startswith("llm") and all(r.code == "duration" for r in c.risks if r.severity == "block"):
            fx = repair_duration(c, series, tls, beats, bible, idx)
            if fx is None:
                continue
            k = cut_key(fx)
            if k in known:
                dropped.append({"repaired_from": c.candidate_id, "refit_id": fx.candidate_id, "same_cut_as": known[k]})
                continue
            if any(cut_key(x) == k for x in repaired):              # two proposals refit to the same cut
                continue
            validate(fx, series, tls, idx)
            fx.spoiler = spoiler_rules(fx, series, bible, idx)
            fx.risks += integrity_rules(fx, idx, tls)
            repaired.append(fx)
            if fx.valid:
                known[k] = fx.candidate_id
    return repaired, dropped


def load_run(run_dir: Path, settings: Optional[Settings] = None) -> Run:
    """Re-open a finished run from its output folder (no model calls)."""
    settings = settings or load_settings()
    run_dir = Path(run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text())
    series = Series.model_validate_json((run_dir / "01_parsed" / "series.json").read_text())
    bible = StoryBible.model_validate_json((run_dir / "02_intelligence" / "story_bible.json").read_text())
    beats = {k: Beat.model_validate(v) for k, v in json.loads((run_dir / "02_intelligence" / "beat_map.json").read_text()).items()}
    raw = json.loads((run_dir / "04_candidates" / "candidates_all.json").read_text())
    cands = []
    for d in raw:
        d = {k: v for k, v in d.items() if k in PromoCandidate.model_fields}
        for s in d["segments"]:
            for k in ("start_tc", "end_tc", "duration"):
                s.pop(k, None)
        cands.append(PromoCandidate.model_validate(d))
    tls = {e.number: EpisodeTimeline(e) for e in series.episodes}
    client = LLMClient(settings.model, None, settings.cache_dir, None, settings.prompt_set)
    client.cfg = settings.model
    r = Run(manifest["run_id"], run_dir, settings, series, bible, beats, tls, series.event_index(), cands, client, manifest)
    r.rejected = [c for c in cands if not c.valid]
    if manifest.get("spoiler_mode"):
        r.settings.spoiler_mode = manifest["spoiler_mode"]
    r.settings.prompt_set = manifest.get("prompt_set", "v1")     # reopen with the logic the run was made with
    rerank(r)
    return r


def merge_judgement(c: PromoCandidate, zc, ej, idx, label: str, tls=None) -> List[str]:
    problems: List[str] = []
    rules_clarity = c.scores.clarity
    if zc is not None:
        checks = {"lead_identifiable": zc.can_identify_lead, "situation_clear": zc.understands_situation,
                  "conflict_clear": zc.understands_conflict, "stakes_clear": zc.understands_stakes,
                  "relationships_clear": zc.relationships_clear, "ends_on_question": zc.ends_with_question}
        c.zero_context = ZeroContext(verdict=zc.verdict, checks=checks,
                                     missing=list(dict.fromkeys(zc.confusing_points + zc.missing_context)),
                                     fix=zc.fix_suggestion + (f" — viewer is left asking: {zc.viewer_question}" if zc.viewer_question else ""),
                                     engine=label)
        llm_clarity = {"clear": 0.85, "partly_clear": 0.55, "confusing": 0.2}[zc.verdict] + 0.03 * (sum(checks.values()) - 3)
        c.scores.clarity = round(0.4 * rules_clarity + 0.6 * max(0.0, min(1.0, llm_clarity)), 3)
    if ej is not None:
        c.scores.hook = round(0.4 * c.scores.hook + 0.6 * ej.hook_score / 10, 3)
        c.scores.cliffhanger = round(0.4 * c.scores.cliffhanger + 0.6 * ej.cliff_score / 10, 3)
        c.scores.emotion = round(0.5 * c.scores.emotion + 0.5 * ej.emotion / 10, 3)
        c.why_it_works = ej.why_it_works or c.why_it_works
        c.spoiler = Spoiler(level=ej.spoiler_level, label=LEVEL_LABEL[ej.spoiler_level], reveals=ej.reveals_used,
                            note=ej.spoiler_note, earlier_alternative=ej.earlier_alternative or None, engine=label)
        for iss in ej.integrity_issues:
            c.risks.append(Risk(code="integrity", severity=iss.severity, message=f"[model] {iss.message}",
                                evidence=[e for e in iss.event_ids if e in idx]))
        c.risks.append(Risk(code="judge_notes", severity="info", message=f"Hook: {ej.hook_reason} | Cliffhanger: {ej.cliff_reason}"))
        c.spoiler.model_level = ej.spoiler_level
        if ej.depends_on_reveals:
            c.spoiler.note = (c.spoiler.note + " | depends on: " + "; ".join(ej.depends_on_reveals[:3])).strip(" |")
        if ej.situation is not None:
            c.situation = {k: str(v) for k, v in ej.situation.model_dump().items()}
        if ej.explanation is not None and tls is not None:
            from .evaluate.evidence import verify_explanation
            problems = verify_explanation(c, ej.explanation, tls)
            if problems:
                c.risks.append(Risk(code="explanation", severity="low", message="; ".join(problems)))
    if zc is not None and ej is not None:      # model-judged only if BOTH judge calls succeeded
        c.judged_by = label
    elif zc is not None or ej is not None:
        c.risks.append(Risk(code="judge_partial", severity="info",
                            message="Only one of the two model judge calls succeeded; ranked in the rule-only tier."))
    if zc is not None or ej is not None:
        from .discover.scoring import WEIGHTS
        c.scores.overall = round(sum(getattr(c.scores, k) * w for k, w in WEIGHTS.items()), 4)
    return problems


def project_feedback(r: Run) -> List[Dict]:
    """Editor decisions for this project only (matched on run id)."""
    return FeedbackStore(r.settings.feedback_file).load_for(r.run_id)


def rerank(r: Run, spoiler_mode: Optional[str] = None) -> Run:
    prefs = preferences(project_feedback(r))
    apply_feedback(r.candidates, prefs)
    mode = spoiler_mode or r.settings.spoiler_mode
    if prefs["strict_spoilers"] and mode != "conservative":
        mode = "conservative"
    r.manifest["feedback"] = {k: prefs[k] for k in ("notes", "weights", "n")}
    r.manifest["effective_spoiler_mode"] = mode
    r.rows = rank(r.candidates, mode, tiered=not r.legacy)
    if not r.legacy and r.sem is None:
        from .evaluate.evidence import situation_vectors
        r.sem = situation_vectors([c for c, _, _ in r.rows], r.tls, r.bible)
    r.dups = redundancy(r.rows, sem=r.sem)
    r.slate = portfolio(r.rows, sem=r.sem)
    r.plan = posting_plan(r.rows, r.slate)
    if prefs["n"]:
        # the same ranking functions on copies with no decisions applied: the original recommendation
        base = [c.model_copy(deep=True) for c in r.candidates]
        apply_feedback(base, preferences([]))
        brows = rank(base, spoiler_mode or r.settings.spoiler_mode, tiered=not r.legacy)
        r.baseline_slate = portfolio(brows, sem=r.sem)
        r.baseline_plan = posting_plan(brows, r.baseline_slate)
    else:
        r.baseline_slate, r.baseline_plan = r.slate, r.plan
    for c, _, _ in r.rows[:30]:
        if not c.cut_variants:
            try:
                c.cut_variants = {k: v for k, v in variants(c, r.tls, r.beats, r.bible, r.series).items()}
            except Exception as e:  # cut lab is advisory
                log.warning("cut variants failed for %s: %s", c.candidate_id, e)
    return r


def search_brief(r: Run, brief: str) -> Dict:
    system = L.prompt("system", r.settings.prompt_set)
    q = None
    if r.client.enabled:
        out = L.interpret_brief(r.client, brief, r.bible, len(r.series.episodes), system)
        if out:
            q = {**out.model_dump(), "engine": r.client.label()}
    if q is None:
        q = interpret_rules(brief, r.bible, len(r.series.episodes))
    q = normalise(q, r.bible)
    # targeted generation: anchors restricted to matching beats/characters
    names = set(q["characters"]) | {a.title() for c in r.bible.characters if c.name in q["characters"] for a in c.aliases}
    tset = set(q["beat_types"])

    def anchor_ok(e):
        b = r.beats[e.event_id]
        ok_c = not names or (e.speaker in names) or any(n.split()[0].lower() in e.text.lower() for n in names)
        ok_t = not tset or bool(set(b.types) & tset)
        return ok_c and ok_t

    eps = None
    if q["episode_min"] or q["episode_max"]:
        lo = q["episode_min"] or 1
        hi = q["episode_max"] or len(r.series.episodes)
        eps = range(lo, hi + 1)
    new = gen_single(r.series, r.tls, r.beats, r.bible, per_episode=2, anchor_filter=anchor_ok, episodes=eps)
    known = {c.candidate_id for c in r.candidates}
    added = 0
    for c in new:
        if c.candidate_id in known:
            continue
        c.origin = "brief"
        validate(c, r.series, r.tls, r.idx)
        c.spoiler = spoiler_rules(c, r.series, r.bible, r.idx)
        c.risks += integrity_rules(c, r.idx, r.tls)
        r.candidates.append(c)
        added += c.valid
    r.sem = None                      # new candidates: recompute situation vectors
    rerank(r)
    results = []
    for c, f, notes in r.rows:
        if not passes(c, q):
            continue
        rel = relevance(c, q, r.bible)
        if rel <= 0:
            continue
        results.append({"candidate_id": c.candidate_id, "relevance": round(rel, 3), "final": f,
                        "score": round(0.45 * rel + 0.55 * f, 4)})
    results.sort(key=lambda x: -x["score"])
    return {"brief": brief, "constraints": q, "new_candidates": added, "results": results[:15]}


# --------------------------------------------------------------------------- export

def cand_dict(c: PromoCandidate, idx: Dict[str, Event], final: Optional[float] = None, notes=None) -> Dict:
    d = c.model_dump()
    d["episodes"] = c.episodes
    d["final_score"] = final
    d["score_notes"] = notes or []
    for s in d["segments"]:
        s["start_tc"], s["end_tc"] = fmt_ts(s["start"]), fmt_ts(s["end"])
        s["duration"] = round(s["end"] - s["start"], 2)
    return d


def write_outputs(r: Run) -> None:
    d = r.run_dir
    for sub in ("01_parsed", "02_intelligence", "04_candidates", "05_final", "06_evaluation"):
        (d / sub).mkdir(exist_ok=True)
    (d / "01_parsed" / "series.json").write_text(r.series.model_dump_json(indent=1))
    sev = {}
    for i in r.series.issues:
        sev.setdefault(i.severity, 0)
        sev[i.severity] += 1
    (d / "01_parsed" / "parse_report.json").write_text(json.dumps({
        "episodes_found": len(r.series.episodes), "episode_numbers": [e.number for e in r.series.episodes],
        "events": sum(len(e.events) for e in r.series.episodes),
        "events_by_kind": {k: sum(1 for e in r.idx.values() if e.kind == k) for k in ("camera", "action", "dialogue", "sfx")},
        "issues_by_severity": sev, "issues": [i.model_dump() for i in r.series.issues]}, indent=1))
    (d / "02_intelligence" / "story_bible.json").write_text(r.bible.model_dump_json(indent=1))
    (d / "02_intelligence" / "beat_map.json").write_text(json.dumps({k: v.model_dump() for k, v in r.beats.items()}, indent=0))
    final = {c.candidate_id: (f, n) for c, f, n in r.rows}
    (d / "04_candidates" / "candidates_all.json").write_text(json.dumps(
        [cand_dict(c, r.idx, *final.get(c.candidate_id, (None, None))) for c in r.candidates], indent=1))
    (d / "04_candidates" / "rejected.json").write_text(json.dumps(
        [{"candidate_id": c.candidate_id, "mode": c.mode, "origin": c.origin, "runtime": c.runtime,
          "reasons": [x.message for x in c.risks if x.severity == "block"]} for c in r.rejected], indent=1))
    ranked = [{"rank": i + 1, **cand_dict(c, r.idx, f, n), "near_duplicates": r.dups.get(c.candidate_id, [])}
              for i, (c, f, n) in enumerate(r.rows)]
    (d / "05_final" / "ranked.json").write_text(json.dumps(ranked, indent=1))
    (d / "05_final" / "slate.json").write_text(json.dumps({"slate": r.slate, "posting_plan": r.plan}, indent=1))
    (d / "05_final" / "promos.md").write_text(markdown(r))
    (d / "05_final" / "promos.csv").write_text(csv_text(r))
    from .evaluate.report import quality_report
    qr = quality_report(r)
    (d / "06_evaluation" / "quality_report.json").write_text(json.dumps(qr, indent=1))
    r.manifest["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    r.manifest["outputs"] = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() and "03_raw" not in str(p))
    (d / "manifest.json").write_text(json.dumps(r.manifest, indent=2, default=str))


def decision_map(r: Run) -> Dict[str, Dict]:
    """Latest editor decision per promo, for this project only."""
    out: Dict[str, Dict] = {}
    for e in project_feedback(r):
        out[e["candidate_id"]] = e
    return out


def csv_text(r: Run) -> str:
    dec = decision_map(r)
    slot = {p["candidate_id"]: p["slot"] for p in r.plan}
    oslot = {p["candidate_id"]: p["slot"] for p in (r.baseline_plan or r.plan)}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["rank", "candidate_id", "mode", "title", "runtime_s", "segments (episode start-end)", "hook", "hook_at_s",
                "cliffhanger", "why_it_works", "overall", "final", "spoiler", "zero_context", "risks", "engine",
                "opening", "context", "escalation", "ending", "first_time_viewer", "main_weakness", "situation", "spoiler_evidence",
                "posting_slot", "original_slot", "editor_decision", "decision_reasons", "editor_note"])
    for i, (c, f, _) in enumerate(r.rows, 1):
        segs = " | ".join(f"Ep{s.episode} {fmt_ts(s.start)}-{fmt_ts(s.end)}" for s in c.segments)
        risks = "; ".join(f"{x.severity}:{x.message[:60]}" for x in c.risks if x.severity in ("high", "medium"))
        w.writerow([i, c.candidate_id, c.mode, c.title, c.runtime, segs, c.hook_text, c.hook_offset, c.cliff_text,
                    c.why_it_works, c.scores.overall, f, c.spoiler.label, c.zero_context.verdict, risks, c.judged_by,
                    *[c.explanation.get(k, "") for k in ("opening", "context", "escalation", "ending", "first_time_viewer", "main_weakness")],
                    c.situation.get("summary", ""), " | ".join(c.spoiler.evidence),
                    slot.get(c.candidate_id, ""), oslot.get(c.candidate_id, ""), dec.get(c.candidate_id, {}).get("decision", ""),
                    "; ".join(dec.get(c.candidate_id, {}).get("reasons", [])), dec.get(c.candidate_id, {}).get("note", "")])
    return buf.getvalue()


def markdown(r: Run, top: int = 25) -> str:
    by = {c.candidate_id: (c, f) for c, f, _ in r.rows}
    L_ = [f"# HookForge promos — {r.series.title}", "",
          f"Run `{r.run_id}` · engine `{r.client.label()}` · {len(r.series.episodes)} episodes · "
          f"{len(r.candidates)} candidates, {len(r.rows)} valid · spoiler mode {r.manifest.get('effective_spoiler_mode')}", "",
          *([f"> **Model coverage: {ms['state'].replace('_', ' ')}.** {ms['message']} Promos marked rule-only were not "
             f"judged by the model.", ""] if (ms := r.manifest.get("model_status") or {}).get("state") in
            ("partial", "quota_exhausted", "all_failed") else []),
          "## Post these first (diversified slate, in posting order)" + (" — after editor decisions" if decision_map(r) else ""), ""]
    for p in r.plan:
        c, f = by[p["candidate_id"]]
        L_.append(f"{p['slot']}. **{c.title}** (`{c.candidate_id}`, {c.runtime:.0f}s) — {p['why']}")
    dec = decision_map(r)
    if dec:
        titles = {c.candidate_id: c.title for c in r.candidates}
        L_ += ["", "## Original recommendation (before editor decisions)", ""]
        L_ += [f"{p['slot']}. {p['title']} (`{p['candidate_id']}`)" + ("" if p["candidate_id"] in {x["candidate_id"] for x in r.plan}
                                                                     else " — not in the current slate") for p in r.baseline_plan]
        L_ += ["", f"## Editor decisions ({len(dec)})", "", "| Promo | Decision | Reasons | Note | When |", "|---|---|---|---|---|"]
        L_ += [f"| {titles.get(k, k)} (`{k}`) | {e['decision']} | {', '.join(e.get('reasons', []))} | {e.get('note', '')} | {e['ts']} |"
               for k, e in dec.items()]
    L_ += ["", f"## Top {top} individually ranked", ""]
    for i, (c, f, notes) in enumerate(r.rows[:top], 1):
        L_.append(f"### {i}. {c.title} — `{c.candidate_id}`")
        L_.append(f"*{c.mode}* · runtime **{c.runtime:.1f}s** · score {c.scores.overall:.3f} → final {f:.3f} · judged by {c.judged_by}")
        L_.append("")
        L_.append("| # | Episode | Start | End | Duration | Role |")
        L_.append("|---|---|---|---|---|---|")
        for j, s in enumerate(c.segments, 1):
            L_.append(f"| {j} | {s.episode} | {fmt_ts(s.start)} | {fmt_ts(s.end)} | {s.duration:.2f}s | {s.role} |")
        L_.append("")
        L_.append(f"- **Hook** (at {c.hook_offset:.1f}s): {c.hook_text}")
        L_.append(f"- **Cliffhanger**: {c.cliff_text}")
        L_.append(f"- **Why it works**: {c.why_it_works}")
        for k in ("opening", "context", "escalation", "ending", "first_time_viewer", "main_weakness"):
            if c.explanation.get(k):
                L_.append(f"  - *{k.replace('_', ' ')}*: {c.explanation[k]}")
        if c.spoiler.evidence:
            L_.append("  - *spoiler evidence*: " + " | ".join(c.spoiler.evidence))
        L_.append(f"- **New-viewer test**: {c.zero_context.verdict}" + (f" — {'; '.join(c.zero_context.missing[:2])}" if c.zero_context.missing else ""))
        L_.append(f"- **Spoiler**: {c.spoiler.label}" + (f" — {c.spoiler.note}" if c.spoiler.note else ""))
        risks = [x for x in c.risks if x.severity in ("high", "medium", "low") and x.code != "judge_notes"]
        if risks:
            L_.append("- **Risks**: " + "; ".join(f"[{x.severity}] {x.message}" for x in risks))
        if notes:
            L_.append("- *Score adjustments*: " + "; ".join(notes))
        if r.dups.get(c.candidate_id):
            L_.append(f"- *Near-duplicate of*: {', '.join(r.dups[c.candidate_id])}")
        L_.append("")
    return "\n".join(L_)
