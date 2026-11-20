"""Promo-level scoring from the beat map.

Weights (sum 1.0) — the three properties the brief *defines* a promo by carry 70%:
    hook 0.25 · cliffhanger 0.25 · standalone clarity 0.20
    emotion 0.15 · escalation 0.08 · scripted visual 0.07
Risks (spoiler, integrity, weak context) are kept *separate* and applied as
explicit, explained penalties at ranking time, so a high score cannot hide them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from ..models import Beat, Event, Scores, Segment, Series, StoryBible
from ..timeline import EpisodeTimeline

WEIGHTS = {"hook": 0.25, "cliffhanger": 0.25, "clarity": 0.20, "emotion": 0.15, "escalation": 0.08, "visual": 0.07}
RELATION_WORDS = re.compile(r"\b(sister|brother|husband|wife|father|mother|son|daughter|fianc[eé]e?|family|married|marry|"
                            r"wedding|bride|groom|duke|duchess|my lord|my lady|nurse|doctor|boss|king|queen)\b", re.I)
REPLY_START = re.compile(r"^(and|but|so|yes|no|because|then|well|\.\.\.|that's|it's|of course)\b", re.I)
TITLE_WORDS = {"FATHER", "MOTHER", "HIGH", "LADY", "LORD", "ROYAL", "ELDER", "NOBLE", "BLOND", "MYSTERIOUS", "THE", "CROWN",
               "PEASANT", "POLICE", "THUG", "BALD", "LOYALIST", "ARISTOCRATIC", "OFF-SCREEN", "DOWAGER", "HEAD", "DR.", "MR.",
               "MRS.", "MAID", "JUDGE", "GUARD", "PRIEST", "NOBLEMAN", "NOBLEWOMAN", "MATRIARCH", "INFORMANT", "CONSTABLE",
               "HOUSEKEEPER", "NURSE", "DOCTOR", "WOMAN", "MAN", "GIRL", "BOY", "LORD", "SIR", "KING", "QUEEN", "DUKE", "DUCHESS"}
RESOLUTION = re.compile(r"\b(smiles warmly|relief|relieved|laughs together|safe now|peaceful|content|happily|hug|embrace)\b", re.I)


@dataclass
class Assembled:
    segments: List[Segment]
    items: List[Tuple[float, Event, Beat]]   # (promo offset of event start, event, beat)
    runtime: float


def assemble(segs: Sequence[Segment], tls: Dict[int, EpisodeTimeline], beats: Dict[str, Beat]) -> Assembled:
    items = []
    acc = 0.0
    for s in segs:
        for ev in tls[s.episode].events_in(s.start, s.end):
            off = acc + max(0.0, ev.start - s.start)
            items.append((round(off, 2), ev, beats[ev.event_id]))
        acc += s.end - s.start
    items.sort(key=lambda x: (x[0], x[1].index))
    return Assembled(list(segs), items, round(acc, 2))


def hook_of(a: Assembled, window: float = 3.0) -> Tuple[float, Optional[Event], float]:
    early = [(off, ev, b) for off, ev, b in a.items if off <= window]
    if not early:
        return 0.0, None, 0.0
    dlg = [x for x in early if x[1].kind == "dialogue"]
    vis = [x for x in early if x[1].kind != "dialogue"]
    bd = max(dlg, key=lambda x: x[2].hook_value, default=None)
    bv = max(vis, key=lambda x: x[2].hook_value, default=None)
    hd = bd[2].hook_value if bd else 0.0
    hv = bv[2].hook_value if bv else 0.0
    score = 0.75 * max(hd, hv) + 0.25 * min(hd, hv)
    best = bd if (bd and hd >= hv * 0.8) else (bv or bd)   # prefer a spoken hook when close: it survives without sound-off visuals
    if best and best[0] <= 1.0:
        score += 0.08
    return min(1.0, score), best[1], best[0]


def cliff_of(a: Assembled, tail: float = 7.0) -> Tuple[float, Optional[Event]]:
    end = a.runtime
    best, best_ev = 0.0, None
    for off, ev, b in a.items:
        ev_end_off = off + (ev.end - ev.start)
        if ev_end_off < end - tail:
            continue
        prox = 1.0 - max(0.0, end - min(ev_end_off, end)) / tail * 0.5
        v = b.cliff_value * prox
        if v > best or (best_ev is not None and v == best and ev.kind == "dialogue" and best_ev.kind != "dialogue"):
            best, best_ev = v, ev
    tail_text = " ".join(ev.text for off, ev, b in a.items if off >= end - tail)
    if RESOLUTION.search(tail_text):
        best -= 0.2
    # the last spoken line carries the cliffhanger more than a camera note does
    last_lines = [ev for off, ev, b in a.items if ev.kind == "dialogue" and off >= end - tail]
    if last_lines and best_ev is not None and best_ev.kind != "dialogue":
        lb = max(last_lines, key=lambda e: e.index)
        if lb.text.rstrip().endswith(("?", "!", "...", "—")):
            best += 0.05
    return max(0.0, min(1.0, best)), best_ev


def clarity_of(a: Assembled, bible: StoryBible, series: Series) -> Tuple[float, Dict[str, bool], List[str]]:
    speakers = {ev.speaker for _, ev, _ in a.items if ev.kind == "dialogue" and ev.speaker}
    text = " ".join(ev.text for _, ev, _ in a.items)
    first_names = set()
    for c in bible.characters:
        if c.line_count < 5:
            continue
        for n in [c.name] + list(c.aliases):
            w = n.split()
            # proper names only: 'Victor', 'Irene' — not descriptive labels ('High Priest', "Owen's Mother")
            if len(w) == 1 and w[0][0].isupper() and w[0].upper() not in TITLE_WORDS and "'" not in w[0]:
                first_names.add(w[0].title())
    prot = bible.protagonist
    checks = {
        "protagonist_present": bool(prot) and (prot in speakers or any(
            w.lower() in text.lower() for w in prot.split() if w.upper() not in TITLE_WORDS and len(w) > 2)),
        "relationship_cue": bool(RELATION_WORDS.search(text)),
        "few_speakers": len(speakers) <= 3,
        "conflict_visible": any(set(b.types) & {"confrontation", "threat", "accusation", "betrayal", "humiliation", "violence", "ultimatum"}
                                for _, _, b in a.items),
        "stakes_stated": any(b.intensity >= 0.5 for _, ev, b in a.items if ev.kind == "dialogue"),
        "starts_clean": True,
    }
    missing = []
    dlg = [ev for _, ev, _ in a.items if ev.kind == "dialogue"]
    if dlg and REPLY_START.match(dlg[0].text.strip()):
        checks["starts_clean"] = False
        missing.append(f"Opens on a reply ('{dlg[0].text[:40]}') — the question it answers is cut off.")
    unexplained = []
    for fn in sorted(first_names):
        if fn.lower() in text.lower() and not any(sp.startswith(fn) for sp in speakers) and fn not in prot.split():
            unexplained.append(fn)
    score = 0.45
    score += 0.15 if checks["protagonist_present"] else -0.05
    score += 0.10 if checks["relationship_cue"] else 0
    score += 0.08 if checks["few_speakers"] else -0.05
    score += 0.10 if checks["conflict_visible"] else 0
    score += 0.07 if checks["stakes_stated"] else 0
    score -= 0.10 if not checks["starts_clean"] else 0
    score -= min(0.2, 0.07 * len(unexplained))
    if unexplained:
        missing.append("Mentions characters the viewer never meets in the clip: " + ", ".join(unexplained) + ".")
    if not checks["protagonist_present"]:
        missing.append(f"The lead ({prot}) is not seen or named — a stranger may not know whose story this is.")
    if not checks["relationship_cue"]:
        missing.append("No line tells the viewer how the characters are related.")
    if not checks["conflict_visible"]:
        missing.append("The central conflict is not visible inside the clip.")
    n_eps = max(1, len(series.episodes))
    late = max(s.episode for s in a.segments) / n_eps
    score -= 0.12 * max(0.0, late - 0.3)          # later episodes lean on more backstory
    if max(s.episode for s in a.segments) <= max(2, n_eps // 15):
        score += 0.08                               # premise episodes are written to orient a newcomer
    checks["unexplained_references"] = not unexplained
    return max(0.0, min(1.0, score)), checks, missing


def score_assembled(a: Assembled, bible: StoryBible, series: Series, weights: Dict[str, float] = WEIGHTS):
    hook, hook_ev, hook_off = hook_of(a)
    cliff, cliff_ev = cliff_of(a)
    clarity, checks, missing = clarity_of(a, bible, series)
    ints = sorted((b.intensity for _, _, b in a.items), reverse=True)
    emotion = sum(ints[:6]) / max(1, min(6, len(ints))) if ints else 0.0
    half = a.runtime / 2
    first = [b.intensity for off, _, b in a.items if off < half]
    second = [b.intensity for off, _, b in a.items if off >= half]
    mean = lambda xs: sum(xs) / len(xs) if xs else 0.0  # noqa: E731
    escalation = max(0.0, min(1.0, 0.5 + (mean(second) - mean(first)) * 1.5))
    vis = sorted((b.visual_value for _, _, b in a.items), reverse=True)
    visual = sum(vis[:3]) / 3 if vis else 0.0
    # pacing: dead air (stretches with no dialogue) hurts short-form promos
    talk = sum(ev.end - ev.start for _, ev, _ in a.items if ev.kind == "dialogue")
    pace = min(1.0, talk / max(1.0, a.runtime) / 0.45)
    emotion = 0.8 * emotion + 0.2 * pace
    sc = Scores(hook=round(hook, 3), cliffhanger=round(cliff, 3), clarity=round(clarity, 3), emotion=round(emotion, 3),
                escalation=round(escalation, 3), visual=round(visual, 3))
    sc.overall = round(sum(getattr(sc, k) * w for k, w in weights.items()), 4)
    # runtime sweet spot for vertical short-form: 25–45 s
    if a.runtime < 25 or a.runtime > 50:
        sc.overall = round(sc.overall - 0.02, 4)
    return sc, hook_ev, hook_off, cliff_ev, checks, missing
