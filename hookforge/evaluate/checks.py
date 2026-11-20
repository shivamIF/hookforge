"""Hard validation (deterministic, blocking) and rule-based risk checks
(spoiler exposure, narrative integrity). LLM judgements, when available, are
merged on top in evaluate/llm_judge.py; the hard validation always runs last."""
from __future__ import annotations

import re
from typing import Dict, List

from ..models import Event, PromoCandidate, Risk, Series, Spoiler, StoryBible
from ..timeline import EpisodeTimeline, merge_segments, promo_offset, runtime
from ..intel.story import reveal_level_index

REACTION = re.compile(r"\b(reacts?|reaction|stunned|shocked|gasps?|stares|freezes|eyes widen|turns? toward)\b", re.I)
LEVEL_LABEL = {0: "none", 1: "premise", 2: "escalation", 3: "twist", 4: "series-defining"}


def validate(c: PromoCandidate, series: Series, tls: Dict[int, EpisodeTimeline], idx: Dict[str, Event]) -> PromoCandidate:
    """Blocking checks against the original parsed data. Never 'fixes' silently."""
    risks: List[Risk] = [r for r in c.risks if r.code not in ("duration", "grounding", "hook_timing", "cut_point", "overlap")]
    block = lambda code, msg, ev=None: risks.append(Risk(code=code, severity="block", message=msg, evidence=ev or []))  # noqa: E731
    eps = {e.number for e in series.episodes}
    for i, s in enumerate(c.segments, 1):
        if s.episode not in eps:
            block("grounding", f"Segment {i} refers to episode {s.episode}, which is not in the input.")
            continue
        tl = tls[s.episode]
        if not (0 <= s.start < s.end <= tl.ep.duration + 0.01):
            block("grounding", f"Segment {i} [{s.start}-{s.end}] lies outside episode {s.episode} (0-{tl.ep.duration}).")
        for eid in (s.first_event_id, s.last_event_id):
            ev = idx.get(eid)
            if ev is None or ev.episode != s.episode:
                block("grounding", f"Segment {i} boundary event {eid} cannot be found in episode {s.episode}.", [eid])
        if s.duration < 1.5:
            block("cut_point", f"Segment {i} is only {s.duration}s — too short to read as footage.")
        for t, edge in ((s.start, "in"), (s.end, "out")):
            line = tl.line_at(t)
            if line is not None:
                block("cut_point", f"Segment {i} {edge}-point {t}s cuts through a line ({line.event_id}).", [line.event_id])
    for ep, a, b in merge_segments(c.segments):
        pass
    total_raw = round(sum(s.duration for s in c.segments), 2)
    rt = runtime(c.segments)
    if abs(total_raw - rt) > 0.05:
        block("overlap", f"Segments overlap in source footage (raw sum {total_raw}s vs unique footage {rt}s).")
    c.runtime = rt
    if not (20.0 <= rt <= 60.0):
        block("duration", f"Runtime {rt}s is outside the 20–60s window.")
    if not c.hook_event_id or c.hook_event_id not in idx:
        block("grounding", "No grounded hook event.")
    else:
        h = idx[c.hook_event_id]
        off = promo_offset(c.segments, h.episode, h.start)
        if off is None:
            block("hook_timing", "Hook event is not inside the promo.", [h.event_id])
        else:
            c.hook_offset = off
            if off > 3.0:
                block("hook_timing", f"Hook starts {off:.1f}s in — must be within 3s.", [h.event_id])
    if c.cliff_event_id and c.cliff_event_id in idx:
        ce = idx[c.cliff_event_id]
        if promo_offset(c.segments, ce.episode, ce.start) is None:
            block("grounding", "Cliffhanger event is not inside the promo.", [ce.event_id])
    elif c.cliff_event_id:
        block("grounding", f"Cliffhanger event {c.cliff_event_id} does not exist.")
    c.risks = risks
    c.valid = not any(r.severity == "block" for r in risks)
    return c


def premise_window(n_episodes: int) -> int:
    """Editorial policy: what the first ~10% of episodes reveal is the show's premise."""
    return max(3, n_episodes // 10)


def spoiler_rules(c: PromoCandidate, series: Series, bible: StoryBible, idx: Dict[str, Event]) -> Spoiler:
    """Reveal exposure = what the audience has learned by the latest episode used,
    matched against the reveal registry. A late episode alone is not a spoiler —
    showing the reveal's keywords is."""
    text = " ".join(idx[e].text for e in c.evidence_event_ids if e in idx).lower()
    last_ep = max(c.episodes)
    hits = []
    for r in bible.reveals:
        if r.episode > last_ep:
            continue
        kws = [k for k in r.keywords if len(k) > 3]
        shown = [k for k in kws if k in text]
        lvl = reveal_level_index(r.level)
        if r.episode <= premise_window(len(series.episodes)):
            continue                      # the opening episodes' reveals ARE the pitch, not spoilers
        if lvl >= 3 and (r.episode >= last_ep - 1 or len(shown) >= 2):
            hits.append((lvl, r, shown))
    n = max(1, len(series.episodes))
    pos_level = 1 if last_ep <= max(3, n // 10) else (2 if last_ep <= n * 0.5 else 3 if last_ep <= n * 0.8 else 3)
    level = max([pos_level] + [h[0] for h in hits])
    sp = Spoiler(level=level, label=LEVEL_LABEL[level], reveals=[h[1].reveal_id for h in hits], engine="rules")
    if hits:
        top = max(hits, key=lambda h: h[0])
        sp.note = f"Uses material from ep {top[1].episode}, where the audience learns: {top[1].description[:140]}"
        earlier = [x for x in bible.reveals if x.episode < top[1].episode and reveal_level_index(x.level) <= 2]
        if earlier:
            e = max(earlier, key=lambda x: x.episode)
            sp.earlier_alternative = f"Ep {e.episode} raises the same tension with less exposure: {e.description[:120]}"
    else:
        sp.note = f"Material from ep {last_ep}; no registered twist is shown on screen."
    return sp


def integrity_rules(c: PromoCandidate, idx: Dict[str, Event], tls) -> List[Risk]:
    risks: List[Risk] = []
    if len(c.segments) < 2:
        # single stretch: only the 'reply without question' and off-screen attribution checks apply
        pass
    order = [(s.episode, s.start) for s in c.segments]
    if order != sorted(order):
        sev = "low" if c.mode == "multi_beat" and c.segments[0].role == "hook" else "medium"
        risks.append(Risk(code="integrity", severity=sev,
                          message="Non-linear cut: a later moment is shown first (flash-forward). Intentional cold-open "
                                  "structure — make sure the opening line is not read as a reply to what follows."))
    for prev, nxt in zip(c.segments, c.segments[1:]):
        if (prev.episode, prev.end) == (nxt.episode, nxt.start):
            continue
        first = [e for e in tls[nxt.episode].events_in(nxt.start, min(nxt.end, nxt.start + 3.0))]
        react = [e for e in first if e.kind in ("camera", "action") and REACTION.search(e.text)]
        if react:
            risks.append(Risk(code="integrity", severity="medium" if prev.episode != nxt.episode else "low",
                              message=f"Segment from ep {nxt.episode} opens on a reaction shot right after a cut from "
                                      f"ep {prev.episode} — viewers will read it as a reaction to the previous line (false causality).",
                              evidence=[react[0].event_id]))
        if nxt.episode != prev.episode:
            lines = [e for e in first if e.kind == "dialogue"]
            if lines and lines[0].offscreen:
                risks.append(Risk(code="integrity", severity="low",
                                  message="Cross-episode cut lands on an off-screen voice; attribution may be unclear.",
                                  evidence=[lines[0].event_id]))
    if c.mode == "cross_episode":
        gap = max(c.episodes) - min(c.episodes)
        if gap >= 8:
            risks.append(Risk(code="integrity", severity="low",
                              message=f"Spans {gap} episodes; joined moments may imply they happen in one sitting."))
    return risks
