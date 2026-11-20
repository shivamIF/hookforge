"""Automatic quality report for a run. Only measured facts — no invented results."""
from __future__ import annotations

import statistics
from collections import Counter
from typing import Dict, List

from ..rank import similarity
from ..timeline import runtime


def _dist(xs: List[float]) -> Dict:
    if not xs:
        return {}
    return {"min": round(min(xs), 2), "median": round(statistics.median(xs), 2), "max": round(max(xs), 2), "n": len(xs)}


def _mean_pairwise(cs, sem=None) -> float:
    pairs = [(a, b) for i, a in enumerate(cs) for b in cs[i + 1:]]
    return round(sum(similarity(a, b, sem) for a, b in pairs) / len(pairs), 3) if pairs else 0.0


def _max_situation(cs, sem) -> Dict:
    from ..evaluate.evidence import situation_similarity
    best = (0.0, "", "", "")
    for i, a in enumerate(cs):
        for b in cs[i + 1:]:
            v, why = situation_similarity(a, b, sem)
            if v > best[0]:
                best = (v, a.candidate_id, b.candidate_id, why)
    return {"max": best[0], "pair": [best[1], best[2]], "why": best[3]}


def quality_report(r) -> Dict:
    s = r.series
    files = {i.file for i in s.issues if i.severity == "error"}
    valid = [c for c in r.candidates if c.valid]
    rej_reasons = Counter(x.code for c in r.candidates if not c.valid for x in c.risks if x.severity == "block")
    # independent re-checks of the hard constraints on the final list
    viol = {"runtime": 0, "hook_after_3s": 0, "cut_inside_line": 0, "double_counted_footage": 0, "unresolvable_ids": 0}
    for c, _, _ in r.rows:
        rt = runtime(c.segments)
        if not 20 <= rt <= 60:
            viol["runtime"] += 1
        if c.hook_offset > 3.0:
            viol["hook_after_3s"] += 1
        for sg in c.segments:
            tl = r.tls[sg.episode]
            if not tl.is_safe_cut(sg.start) or not tl.is_safe_cut(sg.end):
                viol["cut_inside_line"] += 1
            if sg.first_event_id not in r.idx or sg.last_event_id not in r.idx:
                viol["unresolvable_ids"] += 1
        if abs(sum(sg.duration for sg in c.segments) - rt) > 0.05:
            viol["double_counted_footage"] += 1
    top = [c for c, _, _ in r.rows[:8]]
    slate = [r.cand(x["candidate_id"]) for x in r.slate]
    warn: List[str] = []
    camera_hooks = sum(1 for c, _, _ in r.rows[:25] if c.hook_event_id in r.idx and r.idx[c.hook_event_id].kind != "dialogue")
    if camera_hooks:
        warn.append(f"{camera_hooks}/25 top promos rely on a visual (non-dialogue) hook — judged from screenplay text, "
                    f"not footage; verify on the cut.")
    eps_top = Counter(e for c, _, _ in r.rows[:25] for e in c.episodes)
    if eps_top and eps_top.most_common(1)[0][1] >= 4:
        e, n = eps_top.most_common(1)[0]
        warn.append(f"Episode {e} appears in {n} of the top 25 — concentration; see the diversified slate.")
    conf = sum(1 for c, _, _ in r.rows[:25] if c.zero_context.verdict == "confusing")
    if conf:
        warn.append(f"{conf}/25 top promos are rated 'confusing' for a new viewer.")
    dup_top = sum(1 for c, _, _ in r.rows[:25] if r.dups.get(c.candidate_id))
    if dup_top:
        warn.append(f"{dup_top}/25 top promos are near-duplicates of a higher-ranked one (shared footage/hook).")
    judged = [c for c in r.candidates if c.judged_by != "rules"]
    sem = getattr(r, "sem", None)
    valid_rows = [c for c, _, _ in r.rows]
    extra = {}
    if sem:
        extra = {
            "judging_coverage": {"valid": len(valid_rows), "model_judged": sum(1 for c in valid_rows if c.judged_by != "rules"),
                                 "rule_only": sum(1 for c in valid_rows if c.judged_by == "rules")},
            "situation_similarity": {"slate_max_pair": _max_situation(slate, sem), "top8_max_pair": _max_situation(top, sem),
                                     "slate_mean_pairwise_combined": _mean_pairwise(slate, sem),
                                     "top8_mean_pairwise_combined": _mean_pairwise(top, sem)},
            "spoiler_evidence": {"top25_raised_by_registry": sum(1 for c, _, _ in r.rows[:25] if c.spoiler.model_level is not None
                                                                 and c.spoiler.level > c.spoiler.model_level),
                                 "top25_with_evidence": sum(1 for c, _, _ in r.rows[:25] if c.spoiler.evidence)},
            "explanations": {"top25_complete": sum(1 for c, _, _ in r.rows[:25] if len([v for v in c.explanation.values() if v]) == 6),
                             "top25_with_citation_problems": sum(1 for c, _, _ in r.rows[:25] if any(x.code == "explanation" for x in c.risks))},
        }
    return {
        "run_id": r.run_id, "engine": r.client.label(), "input": r.manifest.get("input"),
        "parsing": {"files_with_errors": len(files), "episodes_parsed": len(s.episodes),
                    "issues": dict(Counter(f"{i.severity}:{i.code}" for i in s.issues))},
        "candidates": {"total": len(r.candidates), "valid": len(valid), "rejected": len(r.candidates) - len(valid),
                       "rejection_reasons": dict(rej_reasons),
                       "by_mode": dict(Counter(c.mode for c in r.candidates)),
                       "by_origin": dict(Counter(c.origin.split(":")[0] for c in r.candidates)),
                       "judged_by_model": len(judged)},
        "hard_constraint_violations_in_final_list": viol,
        "runtime_s": _dist([c.runtime for c, _, _ in r.rows]),
        "hook_offset_s": _dist([c.hook_offset for c, _, _ in r.rows]),
        "segments_per_promo": dict(Counter(len(c.segments) for c, _, _ in r.rows)),
        "zero_context_top25": dict(Counter(c.zero_context.verdict for c, _, _ in r.rows[:25])),
        "spoiler_top25": dict(Counter(c.spoiler.label for c, _, _ in r.rows[:25])),
        "diversity": {"top8_mean_pairwise_similarity": _mean_pairwise(top),
                      "slate_mean_pairwise_similarity": _mean_pairwise(slate),
                      "top8_distinct_angles": len({c.angle for c in top}), "slate_distinct_angles": len({c.angle for c in slate}),
                      "top8_distinct_episodes": len({e for c in top for e in c.episodes}),
                      "slate_distinct_episodes": len({e for c in slate for e in c.episodes}),
                      "episodes_covered_by_valid_candidates": len({e for c in valid for e in c.episodes})},
        "llm": r.client.stats(),
        "auto_warnings": warn,
        **extra,
    }
