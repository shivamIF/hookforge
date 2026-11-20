"""Candidate generation (rule engine) and LLM-proposal resolution.

Three construction modes:
  single        one continuous stretch, in-point on a hook, out-point on a cliff
  multi_beat    cold open: a 2–7 s flash-forward hook from later in the episode,
                then the build-up, cutting before the flash-forward moment happens
  cross_episode mini-trailer: hook → escalation → cliff moments from several
                episodes of one arc, kept in story order

Every segment boundary is produced by timeline snapping on real event times; the
LLM path can only name event IDs, which are resolved here the same way.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..models import Beat, Event, PromoCandidate, Segment, Series, StoryBible
from ..timeline import EpisodeTimeline, runtime
from .scoring import assemble, score_assembled

MIN_RT, MAX_RT = 20.0, 60.0


def _cid(prefix: str, segs: Sequence[Segment]) -> str:
    h = hashlib.sha1("|".join(f"{s.episode}:{s.start:.2f}-{s.end:.2f}" for s in segs).encode()).hexdigest()[:6]
    eps = "-".join(f"{e:02d}" for e in sorted({s.episode for s in segs}))
    return f"{prefix}{eps}-{h}"


def _angle(items) -> str:
    c = Counter()
    for _, ev, b in items:
        for t in b.types:
            c[t] += b.intensity
    for generic in ("confrontation", "shock_reaction"):
        if len(c) > 1:
            c[generic] *= 0.6
    return c.most_common(1)[0][0] if c else "drama"


def _quote(ev: Optional[Event], n: int = 90) -> str:
    if ev is None:
        return ""
    t = ev.text if len(ev.text) <= n else ev.text[: n - 1].rsplit(" ", 1)[0] + "…"
    return f'{ev.speaker}: "{t}"' if ev.kind == "dialogue" else f"[{ev.kind.upper()}] {t}"


def finalize(c: PromoCandidate, tls, beats, bible: StoryBible, series: Series) -> PromoCandidate:
    a = assemble(c.segments, tls, beats)
    sc, hook_ev, hook_off, cliff_ev, checks, missing = score_assembled(a, bible, series)
    c.runtime = runtime(c.segments)
    c.scores = sc
    if hook_ev is not None and (not c.hook_event_id or c.origin == "rules"):
        c.hook_event_id, c.hook_offset = hook_ev.event_id, hook_off
    if cliff_ev is not None and (not c.cliff_event_id or c.origin == "rules"):
        c.cliff_event_id = cliff_ev.event_id
    idx = {ev.event_id: (off, ev) for off, ev, _ in a.items}
    if c.hook_event_id in idx:
        c.hook_offset = idx[c.hook_event_id][0]
        c.hook_text = c.hook_text or _quote(idx[c.hook_event_id][1])
    if c.cliff_event_id in idx:
        c.cliff_text = c.cliff_text or _quote(idx[c.cliff_event_id][1])
    c.characters = sorted({ev.speaker for _, ev, _ in a.items if ev.kind == "dialogue" and ev.speaker})
    c.beat_types = sorted({t for _, _, b in a.items for t in b.types if b.intensity >= 0.3})
    c.angle = c.angle or _angle(a.items)
    c.evidence_event_ids = [ev.event_id for _, ev, b in a.items if b.intensity >= 0.35 or ev.event_id in (c.hook_event_id, c.cliff_event_id)]
    c.zero_context.checks = checks
    c.zero_context.missing = missing
    c.zero_context.verdict = ("clear" if sc.clarity >= 0.65 and len(missing) <= 1 else
                             "partly_clear" if sc.clarity >= 0.42 else "confusing")
    c.zero_context.engine = "rules"
    if not c.why_it_works:
        hook_kind = "a spoken hook" if idx.get(c.hook_event_id, (0, None))[1] is not None and idx[c.hook_event_id][1].kind == "dialogue" else "a visual hook"
        c.why_it_works = (f"Opens on {hook_kind} within {c.hook_offset:.1f}s, builds a {c.angle.replace('_', ' ')} conflict "
                          f"and cuts on an unresolved beat ({'question/threat' if sc.cliffhanger >= 0.5 else 'tension'}) before any payoff.")
    if not c.title:
        eps = ", ".join(str(e) for e in c.episodes)
        c.title = f"Ep {eps} · {c.angle.replace('_', ' ').title()}"
    for s in c.segments:   # re-resolve boundary events after any snapping
        tl = tls[s.episode]
        s.first_event_id = tl.first_event_at(s.start).event_id
        s.last_event_id = tl.last_event_before(s.end).event_id
    return c


# --------------------------------------------------------------------------- rule generators

def _anchors(ep_events: List[Event], beats: Dict[str, Beat], k: int, min_gap: float, key="hook_value") -> List[Event]:
    ranked = sorted(ep_events, key=lambda e: -getattr(beats[e.event_id], key))
    out: List[Event] = []
    for e in ranked:
        if getattr(beats[e.event_id], key) < 0.25:
            break
        if all(abs(e.start - o.start) >= min_gap for o in out):
            out.append(e)
        if len(out) >= k:
            break
    return out


def _iou(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union else 0.0


def gen_single(series: Series, tls, beats, bible, per_episode: int = 4, anchor_filter=None,
               episodes: Optional[Iterable[int]] = None) -> List[PromoCandidate]:
    out = []
    allowed = set(episodes) if episodes else None
    for ep in series.episodes:
        tl = tls[ep.number]
        if ep.duration < MIN_RT or (allowed is not None and ep.number not in allowed):
            continue
        found: List[PromoCandidate] = []
        pool = [e for e in ep.events if anchor_filter(e)] if anchor_filter else ep.events
        for anchor in _anchors(pool, beats, k=8, min_gap=6.0):
            t_in = tl.snap_in(anchor.start)
            if anchor.start - t_in > 3.0:
                continue
            outs = {tl.snap_out(e.end) for e in ep.events
                    if t_in + MIN_RT <= e.end <= t_in + MAX_RT and (beats[e.event_id].cliff_value >= 0.25 or e.end >= ep.duration - 0.05)}
            best = None
            for t_out in sorted(outs):
                if not (MIN_RT <= t_out - t_in <= MAX_RT):
                    continue
                c = PromoCandidate(candidate_id="", mode="single", segments=[tl.make_segment(t_in, t_out)], origin="rules")
                c = finalize(c, tls, beats, bible, series)
                if best is None or c.scores.overall > best.scores.overall:
                    best = c
            if best:
                best.candidate_id = _cid("S", best.segments)
                found.append(best)
        found.sort(key=lambda c: -c.scores.overall)
        kept: List[PromoCandidate] = []
        for c in found:
            span = (c.segments[0].start, c.segments[0].end)
            if all(_iou(span, (k.segments[0].start, k.segments[0].end)) < 0.4 for k in kept):
                kept.append(c)
            if len(kept) >= per_episode:
                break
        out.extend(kept)
    return out


def _moment(tl: EpisodeTimeline, anchor: Event, beats, min_len: float, max_len: float, lead: float = 2.0) -> Optional[Segment]:
    """Short self-contained segment starting on `anchor`, ending on the best cliff point in range."""
    t_in = tl.snap_in(anchor.start, max_lead=lead)
    best, best_v = None, -1.0
    for e in tl.events:
        if t_in + min_len <= e.end <= t_in + max_len:
            t_out = tl.snap_out(e.end, max_extend=1.0)
            if t_out - t_in > max_len or t_out - t_in < min_len:
                continue
            v = beats[e.event_id].cliff_value + 0.3 * beats[e.event_id].intensity
            if v > best_v:
                best, best_v = t_out, v
    if best is None:
        return None
    return tl.make_segment(t_in, best)


def gen_multibeat(series: Series, tls, beats, bible, singles: List[PromoCandidate]) -> List[PromoCandidate]:
    """Cold-open construction: flash-forward hook + build-up that stops before it."""
    out = []
    by_ep: Dict[int, List[PromoCandidate]] = {}
    for c in singles:
        by_ep.setdefault(c.segments[0].episode, []).append(c)
    for ep in series.episodes:
        tl = tls[ep.number]
        dlg = [e for e in ep.events if e.kind == "dialogue" and len(e.text.split()) <= 14]
        hooks = _anchors(dlg, beats, k=3, min_gap=10.0)
        for h in hooks:
            h_in = tl.snap_in(h.start, max_lead=1.0)
            h_out = tl.snap_out(h.end, max_extend=0.8)
            if not (1.5 <= h_out - h_in <= 7.0):
                continue
            # build-up must end before the flash-forward moment and not contain it
            budget = MAX_RT - (h_out - h_in)
            body_cands = []
            for anchor in _anchors([e for e in ep.events if e.end <= h_in - 2.0], beats, k=6, min_gap=5.0):
                t_in = tl.snap_in(anchor.start, max_lead=2.0)
                for e in ep.events:
                    if e.end <= h_in - 0.5 and t_in + max(8.0, MIN_RT - (h_out - h_in)) <= e.end <= t_in + budget:
                        t_out = tl.snap_out(e.end, max_extend=0.5)
                        if t_out <= h_in and MIN_RT <= (t_out - t_in) + (h_out - h_in) <= MAX_RT:
                            body_cands.append((t_in, t_out))
            best = None
            for t_in, t_out in set(body_cands):
                segs = [tl.make_segment(h_in, h_out, "hook"), tl.make_segment(t_in, t_out, "escalation")]
                c = PromoCandidate(candidate_id="", mode="multi_beat", segments=segs, origin="rules")
                c = finalize(c, tls, beats, bible, series)
                if best is None or c.scores.overall > best.scores.overall:
                    best = c
            if best is None:
                continue
            base = max((s.scores.overall for s in by_ep.get(ep.number, [])), default=0.0)
            if best.scores.overall >= base - 0.02:   # only keep cold opens that are competitive with the best single cut
                best.candidate_id = _cid("M", best.segments)
                best.title = f"Ep {ep.number} · Cold open: {best.angle.replace('_', ' ').title()}"
                out.append(best)
                break
    return out


def gen_cross(series: Series, tls, beats, bible: StoryBible) -> List[PromoCandidate]:
    """Mini-trailers: one per arc + a premise trailer. Story order is preserved."""
    out = []
    groups: List[Tuple[str, List[int], List[str]]] = []
    first_eps = [e.number for e in series.episodes[: max(3, len(series.episodes) // 10)]]
    groups.append(("Premise trailer", first_eps, []))
    for arc in bible.arcs:
        if len(arc.episodes) >= 3:
            groups.append((arc.name, arc.episodes, [arc.arc_id]))
    for name, eps, arc_ids in groups:
        eps = [e for e in eps if e in tls]
        if len(eps) < 2:
            continue
        ev_pool = [e for n in eps for e in series.episode(n).events]
        # opener: strongest dialogue hook in the first third of the arc
        third = eps[: max(1, len(eps) // 3)]
        openers = _anchors([e for e in ev_pool if e.episode in third and e.kind == "dialogue"], beats, k=3, min_gap=5.0)
        closers = _anchors([e for e in ev_pool if e.episode >= eps[len(eps) // 2]], beats, k=4, min_gap=5.0, key="cliff_value")
        mids = _anchors([e for e in ev_pool if eps[0] < e.episode < eps[-1] or len(eps) == 2], beats, k=4, min_gap=5.0, key="intensity")
        best = None
        for o in openers:
            so = _moment(tls[o.episode], o, beats, 4.0, 12.0, lead=1.0)
            if not so:
                continue
            for m in mids:
                if m.episode <= o.episode:
                    continue
                sm = _moment(tls[m.episode], m, beats, 6.0, 18.0)
                if not sm:
                    continue
                for cl in closers:
                    if cl.episode <= m.episode:
                        continue
                    tl = tls[cl.episode]
                    t_out = tl.snap_out(cl.end, max_extend=1.0)
                    t_in = tl.snap_in_at(max(0.0, t_out - 12.0))
                    sc_ = tl.make_segment(t_in, t_out)
                    segs = [so, sm, sc_]
                    rt = runtime(segs)
                    if not (MIN_RT <= rt <= MAX_RT) or sc_.duration < 3:
                        continue
                    for s, role in zip(segs, ("hook", "escalation", "cliffhanger")):
                        s.role = role
                    c = PromoCandidate(candidate_id="", mode="cross_episode", segments=segs, origin="rules", arc_ids=arc_ids)
                    c = finalize(c, tls, beats, bible, series)
                    if best is None or c.scores.overall > best.scores.overall:
                        best = c
        if best:
            best.candidate_id = _cid("X", best.segments)
            best.title = f"Trailer · {name} (eps {best.episodes[0]}–{best.episodes[-1]})"
            out.append(best)
    return out


# --------------------------------------------------------------------------- LLM proposals

def resolve_proposal(series: Series, tls, beats, bible, idx: Dict[str, Event], mode: str,
                     spans: Iterable[Tuple[str, str]], hook_id: str = "", cliff_id: str = "", title: str = "",
                     why: str = "", angle: str = "", origin: str = "llm") -> Tuple[Optional[PromoCandidate], List[str]]:
    """Turn model-proposed (start_event_id, end_event_id) spans into snapped segments.
    Unknown IDs, cross-episode spans or reversed spans are rejected with a reason."""
    problems: List[str] = []
    segs: List[Segment] = []
    for a_id, b_id in spans:
        a, b = idx.get(a_id), idx.get(b_id)
        if a is None or b is None:
            problems.append(f"unknown event id(s): {a_id if a is None else ''} {b_id if b is None else ''}".strip())
            continue
        if a.episode != b.episode:
            problems.append(f"span {a_id}..{b_id} crosses episodes")
            continue
        if b.end <= a.start:
            problems.append(f"span {a_id}..{b_id} is reversed")
            continue
        tl = tls[a.episode]
        segs.append(tl.make_segment(tl.snap_in_at(a.start), tl.snap_out(b.end, max_extend=0.8)))
    if not segs:
        return None, problems or ["no usable segments"]
    if hook_id and hook_id not in idx:
        problems.append(f"hook event {hook_id} does not exist")
        hook_id = ""
    if cliff_id and cliff_id not in idx:
        problems.append(f"cliffhanger event {cliff_id} does not exist")
        cliff_id = ""
    # a hook the model names must actually begin within 3 s of the cut — tighten the in-point if needed
    if hook_id:
        h = idx[hook_id]
        s0 = segs[0]
        if h.episode == s0.episode and s0.start <= h.start <= s0.end and h.start - s0.start > 3.0:
            tl = tls[h.episode]
            new_in = tl.snap_in(h.start)
            problems.append(f"in-point moved {h.start - s0.start:.1f}s→{h.start - new_in:.1f}s before the named hook to meet the 3s rule")
            segs[0] = tl.make_segment(new_in, s0.end, s0.role)
    c = PromoCandidate(candidate_id="", mode=mode, segments=segs, origin=origin, hook_event_id=hook_id,
                       cliff_event_id=cliff_id, title=title, why_it_works=why, angle=angle)
    c = finalize(c, tls, beats, bible, series)
    c.candidate_id = _cid({"single": "LS", "multi_beat": "LM", "cross_episode": "LX"}[mode], segs)
    return c, problems


def repair_duration(c: PromoCandidate, series: Series, tls, beats, bible, idx) -> Optional[PromoCandidate]:
    """Explicit, labelled repair of a model proposal that broke 20–60 s (single span only).
    Keeps the model's own hook as the in-point and looks for the best cliff point in range,
    preferring the model's named cliffhanger. The original stays in the rejected list."""
    if len(c.segments) != 1 or not c.hook_event_id or c.hook_event_id not in idx:
        return None
    s0 = c.segments[0]
    tl = tls[s0.episode]
    h = idx[c.hook_event_id]
    if h.episode != s0.episode:
        return None
    t_in = tl.snap_in(h.start)
    best, best_v = None, -1.0
    for e in tl.events:
        if t_in + MIN_RT <= e.end <= t_in + MAX_RT:
            t_out = tl.snap_out(e.end, max_extend=0.8)
            if not (MIN_RT <= t_out - t_in <= MAX_RT):
                continue
            v = beats[e.event_id].cliff_value + (0.5 if e.event_id == c.cliff_event_id else 0.0)
            if v > best_v:
                best, best_v = t_out, v
    if best is None:
        return None
    seg = tl.make_segment(t_in, best)
    r = PromoCandidate(candidate_id="", mode="single", segments=[seg], origin=c.origin + "+repaired",
                       hook_event_id=c.hook_event_id, title=c.title, angle=c.angle,
                       cliff_event_id=c.cliff_event_id if c.cliff_event_id in idx and idx[c.cliff_event_id].episode == s0.episode
                       and t_in <= idx[c.cliff_event_id].start < best else "")
    r = finalize(r, tls, beats, bible, series)
    r.candidate_id = _cid("LR", [seg])
    from ..models import Risk
    r.risks.append(Risk(code="grounding", severity="info",
                        message=f"Refitted from model proposal {c.candidate_id} ({c.runtime:.1f}s, outside 20–60s): kept the model's hook, "
                                f"re-chose the out-point. Original kept in Rejected."))
    return r
