"""Story units (event IDs from the discovery model) → validated clips. All timing is computed here.

For each unit, every (opening, ending) pair is tried as a single continuous cut:
    in-point  = timeline.snap_in(hook.start)      (the hook lands within 2.5 s; never inside a line)
    out-point = timeline.snap_out(cliff.end)      (finishes the line being spoken; never inside a line)
A unit too short for 20 s on its own may be joined with the next unit in time as a two-part cut
(opening span of A + closing span of B, played in story order). Nothing is stretched or shortened
to make a rule pass: combinations that break a rule are rejected with the reason.

Every clip then goes through the same `finalize` and `validate` as rule-built and model-proposed
clips, is checked against existing cuts with `cut_key`, and the best `keep` per episode are kept
(rule pre-score, at most 2 per unit, no two kept clips sharing most of their footage).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from ..evaluate.checks import integrity_rules, spoiler_rules, validate
from ..models import Event, PromoCandidate, Segment, Series, StoryBible
from ..pipeline import cut_key
from ..timeline import runtime
from .candidates import MAX_RT, MIN_RT, _cid, finalize


def _footage_overlap(a: PromoCandidate, b: PromoCandidate) -> float:
    """Shared footage as a share of the shorter clip (0..1)."""
    inter = 0.0
    for s in a.segments:
        for t in b.segments:
            if s.episode == t.episode:
                inter += max(0.0, min(s.end, t.end) - max(s.start, t.start))
    shorter = min(a.runtime or runtime(a.segments), b.runtime or runtime(b.segments)) or 1.0
    return inter / shorter


def _resolve_ids(unit, n: int, idx: Dict[str, Event], rejected: List[Dict], u: int):
    """Keep only IDs that exist and belong to episode n; log the rest."""
    def ok(eid: str, role: str) -> Optional[Event]:
        if not eid:
            return None
        ev = idx.get(eid)
        if ev is None:
            rejected.append({"unit": u, "reason": f"unknown event id {eid} ({role})"})
            return None
        if ev.episode != n:
            rejected.append({"unit": u, "reason": f"event {eid} ({role}) is from episode {ev.episode}, not {n}"})
            return None
        return ev
    hooks = [e for e in (ok(x, "hook") for x in unit.hook_event_ids[:2]) if e]
    cliffs = [e for e in (ok(x, "cliff") for x in unit.cliff_event_ids[:3]) if e]
    turn = ok(unit.turn_event_id, "turn")
    ok(unit.setup_event_id, "setup")          # validated and reported; the in-point is driven by the hook
    return hooks, cliffs, turn


def build_clips(series: Series, tls, beats, bible: StoryBible, idx: Dict[str, Event], n: int, units: Sequence,
                origin: str, existing: Dict[str, str], keep: int = 6, per_unit: int = 2) -> Tuple[List[PromoCandidate], Dict]:
    """Build, validate, de-duplicate and select discovery clips for episode n.

    existing: {cut_key: candidate_id} of valid clips already in the run (rule-built and model-proposed).
    Returns (kept clips, report)."""
    tl = tls[n]
    rejected: List[Dict] = []
    duplicates: List[Dict] = []
    built: List[Tuple[int, PromoCandidate]] = []
    resolved = {}
    for u, unit in enumerate(units, 1):
        hooks, cliffs, turn = _resolve_ids(unit, n, idx, rejected, u)
        resolved[u] = (unit, hooks, cliffs, turn)
        if not hooks or not cliffs:
            rejected.append({"unit": u, "reason": "no usable opening" if not hooks else "no usable ending"})
            continue
        for h in hooks:
            for k in cliffs:
                if k.end <= h.start:
                    rejected.append({"unit": u, "reason": f"ending {k.event_id} is not after opening {h.event_id}"})
                    continue
                t_in, t_out = tl.snap_in(h.start), tl.snap_out(k.end, max_extend=0.8)
                rt = round(t_out - t_in, 2)
                if not MIN_RT <= rt <= MAX_RT:
                    rejected.append({"unit": u, "reason": f"{h.event_id}→{k.event_id} is {rt}s (outside 20–60 s)",
                                     "runtime": rt, "too_short": rt < MIN_RT})
                    continue
                built.append((u, _clip(series, tls, beats, bible, [tl.make_segment(t_in, t_out)], "single", unit, h, k, origin)))
    # two-part cuts for units that were only too short on their own: A's opening span + B's closing span
    singles_ok = {u for u, _ in built}
    order = sorted(resolved, key=lambda u: (resolved[u][1][0].start if resolved[u][1] else 1e9))
    for i, ua in enumerate(order):
        if ua in singles_ok or not any(r.get("too_short") for r in rejected if r["unit"] == ua):
            continue
        unit_a, hooks_a, cliffs_a, turn_a = resolved[ua]
        for ub in order[i + 1:]:
            unit_b, hooks_b, cliffs_b, turn_b = resolved[ub]
            if not hooks_a or not cliffs_b:
                continue
            h = hooks_a[0]
            a_end_ev = turn_a if (turn_a and turn_a.end > h.start) else max(cliffs_a or [h], key=lambda e: e.end)
            b_start_ev = turn_b or (hooks_b[0] if hooks_b else None)
            k = cliffs_b[0]
            if b_start_ev is None or k.end <= b_start_ev.start:
                continue
            a_in, a_out = tl.snap_in(h.start), tl.snap_out(a_end_ev.end, max_extend=0.8)
            b_in, b_out = tl.snap_in_at(b_start_ev.start), tl.snap_out(k.end, max_extend=0.8)
            if not (a_in < a_out <= b_in < b_out):
                continue
            segs = [tl.make_segment(a_in, a_out, "hook"), tl.make_segment(b_in, b_out, "cliffhanger")]
            rt = runtime(segs)
            if not MIN_RT <= rt <= MAX_RT:
                rejected.append({"unit": ua, "reason": f"two-part with unit {ub} is {rt}s (outside 20–60 s)"})
                continue
            built.append((ua, _clip(series, tls, beats, bible, segs, "multi_beat", unit_a, h, k, origin,
                                    joined=f"joins unit {ua} opening with unit {ub} ending")))
            break

    # same validation as every other clip; de-duplicate against existing cuts and among themselves
    valid: List[Tuple[int, PromoCandidate]] = []
    seen: Dict[str, str] = {}
    for u, c in built:
        validate(c, series, tls, idx)
        if not c.valid:
            rejected.append({"unit": u, "reason": "validator: " + "; ".join(r.message for r in c.risks if r.severity == "block"),
                             "candidate_id": c.candidate_id})
            continue
        k = cut_key(c)
        if k in existing:
            duplicates.append({"unit": u, "candidate_id": c.candidate_id, "same_cut_as": existing[k]})
            continue
        if k in seen:
            continue
        seen[k] = c.candidate_id
        c.spoiler = spoiler_rules(c, series, bible, idx)
        c.risks += integrity_rules(c, idx, tls)
        valid.append((u, c))

    # selection: rule pre-score (same scorer as all generators), ≤ per_unit per unit, distinct footage
    kept: List[PromoCandidate] = []
    per: Dict[int, int] = {}
    for u, c in sorted(valid, key=lambda x: -x[1].scores.overall):
        if len(kept) >= keep:
            break
        if per.get(u, 0) >= per_unit or any(_footage_overlap(c, o) >= 0.6 for o in kept):
            continue
        kept.append(c)
        per[u] = per.get(u, 0) + 1
    report = {"episode": n, "units": len(units), "built": len(built), "valid": len(valid), "kept": len(kept),
              "duplicates_of_existing": duplicates, "rejected": rejected,
              "kept_ids": [c.candidate_id for c in kept]}
    return kept, report


def _clip(series, tls, beats, bible, segs: List[Segment], mode: str, unit, hook: Event, cliff: Event, origin: str,
          joined: str = "") -> PromoCandidate:
    c = PromoCandidate(candidate_id="", mode=mode, segments=segs, origin=origin, hook_event_id=hook.event_id,
                       cliff_event_id=cliff.event_id, title=unit.title, angle=(unit.angle or "").lower().strip(),
                       why_it_works=(f"Leaves a stranger asking: {unit.viewer_question}" if unit.viewer_question else ""))
    c = finalize(c, tls, beats, bible, series)
    c.candidate_id = _cid("DS" if mode == "single" else "DM", segs)
    from ..models import Risk
    note = "Story unit from scene discovery; timing computed by code." + (f" Two-part: {joined}." if joined else "")
    if unit.depends_on_earlier:
        note += f" Model says it relies on earlier knowledge: {unit.depends_on_earlier}"
    c.risks.append(Risk(code="discovery", severity="info", message=note))
    return c
