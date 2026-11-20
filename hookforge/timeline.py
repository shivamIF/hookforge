"""Footage maths. Everything here is deterministic.

Model: each episode is one continuous timeline. CAMERA blocks tile it; ACTION,
dialogue and SFX blocks *describe the same footage* and overlap the shots. A
segment is an interval [start, end] on one episode's timeline, so

    runtime(promo) = sum of merged segment intervals

and never the sum of event durations.
"""
from __future__ import annotations

from bisect import bisect_left
from typing import Dict, List, Optional, Sequence, Tuple

from .models import Episode, Event, Segment

CUT_TOL = 0.12  # a cut this close to a line's edge is treated as "on" the edge


class EpisodeTimeline:
    def __init__(self, ep: Episode):
        self.ep = ep
        self.events = ep.events
        self.dialogue = [e for e in ep.events if e.kind == "dialogue"]
        self.shots = [e for e in ep.events if e.kind == "camera"]
        pts = {0.0, round(ep.duration, 3)}
        for e in ep.events:
            pts.add(e.start)
            pts.add(e.end)
        for sc in ep.scenes:
            pts.add(sc.start)
            pts.add(sc.end)
        self.boundaries = sorted(p for p in pts if 0 <= p <= ep.duration)
        self.shot_starts = sorted({s.start for s in self.shots} | {sc.start for sc in ep.scenes})
        self.shot_ends = sorted({s.end for s in self.shots} | {sc.end for sc in ep.scenes})

    # ------------------------------------------------------------------ cut safety
    def line_at(self, t: float) -> Optional[Event]:
        """Dialogue line that would be cut by a cut at time t (strictly inside it)."""
        for d in self.dialogue:
            if d.start + CUT_TOL < t < d.end - CUT_TOL:
                return d
        return None

    def is_safe_cut(self, t: float) -> bool:
        return self.line_at(t) is None

    # ------------------------------------------------------------------ snapping
    def snap_in(self, hook_start: float, max_lead: float = 2.5) -> float:
        """In-point for a segment whose hook starts at `hook_start`.
        Prefer a shot start within `max_lead` s before the hook, never inside a line."""
        cands = [b for b in self.shot_starts if hook_start - max_lead <= b <= hook_start + 1e-6 and self.is_safe_cut(b)]
        if cands:
            return max(cands)   # closest shot start before the hook: hook lands as early as possible
        t = hook_start
        while not self.is_safe_cut(t) and t > 0:
            t = self.line_at(t).start
        return max(0.0, t)

    def snap_out(self, t: float, max_extend: float = 1.5) -> float:
        """Out-point at or after t: finish any line being spoken, then the shot if close."""
        guard = 0
        while not self.is_safe_cut(t) and guard < 10:
            t = self.line_at(t).end
            guard += 1
        i = bisect_left(self.shot_ends, t - 1e-6)
        if i < len(self.shot_ends) and self.shot_ends[i] - t <= max_extend and self.is_safe_cut(self.shot_ends[i]):
            t = self.shot_ends[i]
        return min(t, self.ep.duration)

    def snap_in_at(self, t: float) -> float:
        """Generic in-point at or before t that does not cut a line."""
        guard = 0
        while not self.is_safe_cut(t) and guard < 10:
            t = self.line_at(t).start
            guard += 1
        i = bisect_left(self.shot_starts, t + 1e-6) - 1
        if i >= 0 and t - self.shot_starts[i] <= 1.0 and self.is_safe_cut(self.shot_starts[i]):
            t = self.shot_starts[i]
        return max(0.0, t)

    # ------------------------------------------------------------------ lookup
    def events_in(self, start: float, end: float) -> List[Event]:
        """Events whose footage mostly falls inside [start, end]."""
        out = []
        for e in self.events:
            ov = min(e.end, end) - max(e.start, start)
            if ov <= 0:
                continue
            if ov >= 0.5 * (e.end - e.start) or (e.start >= start - 1e-6 and e.start < end):
                out.append(e)
        return out

    def first_event_at(self, t: float) -> Event:
        cands = [e for e in self.events if e.end > t + 1e-6]
        return min(cands, key=lambda e: (abs(e.start - t), e.index)) if cands else self.events[-1]

    def last_event_before(self, t: float) -> Event:
        cands = [e for e in self.events if e.start < t - 1e-6]
        return max(cands, key=lambda e: (e.end if e.end <= t + 1e-6 else -1, e.index)) if cands else self.events[0]

    def make_segment(self, start: float, end: float, role: str = "full") -> Segment:
        return Segment(episode=self.ep.number, start=round(start, 2), end=round(end, 2),
                       first_event_id=self.first_event_at(start).event_id,
                       last_event_id=self.last_event_before(end).event_id, role=role)


def merge_segments(segs: Sequence[Segment]) -> List[Tuple[int, float, float]]:
    """Union of footage per episode (used to detect accidental double counting)."""
    by_ep: Dict[int, List[Tuple[float, float]]] = {}
    for s in segs:
        by_ep.setdefault(s.episode, []).append((s.start, s.end))
    merged = []
    for ep, ivs in by_ep.items():
        ivs.sort()
        cur = list(ivs[0])
        for a, b in ivs[1:]:
            if a <= cur[1]:
                cur[1] = max(cur[1], b)
            else:
                merged.append((ep, cur[0], cur[1]))
                cur = [a, b]
        merged.append((ep, cur[0], cur[1]))
    return merged


def runtime(segs: Sequence[Segment]) -> float:
    return round(sum(b - a for _, a, b in merge_segments(segs)), 2)


def promo_offset(segs: Sequence[Segment], episode: int, t: float) -> Optional[float]:
    """Map a source time to seconds-into-the-assembled-promo (None if not included)."""
    acc = 0.0
    for s in segs:
        if s.episode == episode and s.start - 1e-6 <= t <= s.end + 1e-6:
            return round(acc + (t - s.start), 2)
        acc += s.end - s.start
    return None
