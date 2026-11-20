"""Cut-Point Lab: alternative in/out points for the same source material.

  balanced      the recommended cut
  max_hook      start exactly on the strongest hook beat
  max_clarity   start earlier to include set-up — only offered if the earlier
                in-point still has a hook inside 3 s (otherwise it is reported as
                not viable rather than silently breaking the rule)
  max_suspense  end on the highest cliffhanger value in range
"""
from __future__ import annotations

from typing import Dict, List

from .discover.scoring import assemble, score_assembled
from .models import PromoCandidate, Segment
from .timeline import runtime


def variants(c: PromoCandidate, tls, beats, bible, series) -> Dict[str, Dict]:
    out: Dict[str, Dict] = {}

    def evaluate(segs: List[Segment], note: str) -> Dict:
        a = assemble(segs, tls, beats)
        sc, hook_ev, hook_off, cliff_ev, *_ = score_assembled(a, bible, series)
        rt = runtime(segs)
        ok = 20 <= rt <= 60 and hook_ev is not None and hook_off <= 3.0
        return {"segments": [s.model_dump() for s in segs], "runtime": rt, "scores": sc.model_dump(),
                "hook_offset": hook_off, "hook_event_id": hook_ev.event_id if hook_ev else None,
                "cliff_event_id": cliff_ev.event_id if cliff_ev else None, "viable": ok, "note": note}

    out["balanced"] = evaluate(c.segments, "Recommended cut.")
    first, last = c.segments[0], c.segments[-1]
    tl0, tlz = tls[first.episode], tls[last.episode]
    fixed = sum(s.duration for s in c.segments) - first.duration
    # max hook
    evs = tl0.events_in(first.start, first.end)
    if evs:
        h = max(evs, key=lambda e: beats[e.event_id].hook_value)
        t_in = tl0.snap_in(h.start, max_lead=0.5)
        if t_in > first.start and first.end - t_in + fixed >= 20:
            segs = [tl0.make_segment(t_in, first.end, first.role)] + c.segments[1:]
            out["max_hook"] = evaluate(segs, f"Starts on the strongest hook beat ({h.event_id}).")
    # max clarity: earlier in-point (scene start or up to 15 s earlier)
    scene_start = max((sc.start for sc in tl0.ep.scenes if sc.start <= first.start), default=0.0)
    for back in (15.0, 10.0, 6.0):
        t_in = tl0.snap_in_at(max(scene_start, first.start - back))
        if t_in >= first.start - 0.5:
            continue
        segs = [tl0.make_segment(t_in, first.end, first.role)] + c.segments[1:]
        if runtime(segs) > 60:
            continue
        v = evaluate(segs, f"Starts {first.start - t_in:.1f}s earlier to include set-up.")
        if v["viable"]:
            out["max_clarity"] = v
            break
        out["max_clarity"] = {**v, "note": v["note"] + " Not viable: the earlier in-point has no hook in the first 3 s."}
    # max suspense: end on best cliff within range
    budget_lo = 20 - (sum(s.duration for s in c.segments) - last.duration)
    budget_hi = 60 - (sum(s.duration for s in c.segments) - last.duration)
    cands = [e for e in tlz.events if last.start + max(2.0, budget_lo) <= e.end <= last.start + budget_hi]
    if cands:
        best = max(cands, key=lambda e: beats[e.event_id].cliff_value)
        t_out = tlz.snap_out(best.end, max_extend=0.8)
        if abs(t_out - last.end) > 0.5 and t_out - last.start <= budget_hi:
            segs = c.segments[:-1] + [tlz.make_segment(last.start, t_out, last.role)]
            out["max_suspense"] = evaluate(segs, f"Ends on the highest-tension beat in range ({best.event_id}).")
    return out
