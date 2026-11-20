"""LLM stages: schemas, prompt rendering, and merging model output into the
deterministic structures. Every function degrades to "return None / no change"
when the model is unavailable or its output fails validation, and the caller
records that in the run manifest."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from string import Template
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from ..llm.base import LLMClient
from ..models import (BEAT_TYPES, Arc, Beat, Character, Event, PromoCandidate, Relationship, Reveal, Series,
                      StoryBible)
from ..ingest.parser import fmt_ts

log = logging.getLogger("hookforge.stages")
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
Status = Literal["explicit", "inferred", "uncertain"]
Level = Literal["premise", "curiosity", "escalation", "character", "twist", "resolution", "series_defining"]


def prompt_dir(prompt_set: str) -> Path:
    """A prompt set is a folder of .md templates. HOOKFORGE_PROMPT_DIR (e.g. a private archive of
    the exact templates a past run used) is searched before the packaged prompts/ folder."""
    import os
    extra = os.environ.get("HOOKFORGE_PROMPT_DIR")
    if extra and (Path(extra) / prompt_set).is_dir():
        return Path(extra) / prompt_set
    return PROMPTS / prompt_set


def prompt_fingerprint(prompt_set: str) -> dict:
    import hashlib
    d = prompt_dir(prompt_set)
    return {"prompt_set": prompt_set, "source": str(d),
            "sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in sorted(d.glob("*.md"))}}


def prompt(name: str, prompt_set: str = "v1", **kw) -> str:
    return Template((prompt_dir(prompt_set) / f"{name}.md").read_text()).safe_substitute(**kw)


# --------------------------------------------------------------------------- schemas

class SpeakerMap(BaseModel):
    label: str
    character: str


class FactOut(BaseModel):
    text: str
    status: Status = "explicit"
    event_ids: List[str] = Field(default_factory=list)


class RevealOut(BaseModel):
    description: str
    level: Level
    keywords: List[str] = Field(default_factory=list)
    event_ids: List[str] = Field(default_factory=list)
    reveal_type: Literal["identity", "relationship", "scheme", "other"] = "other"
    major: bool = False


class BeatOut(BaseModel):
    event_id: str
    types: List[str] = Field(default_factory=list)
    hook: int = Field(ge=0, le=10)
    cliff: int = Field(ge=0, le=10)
    intensity: int = Field(ge=0, le=10)
    note: str = ""


class SpanOut(BaseModel):
    start_event_id: str
    end_event_id: str


class PromoOut(BaseModel):
    title: str
    mode: Literal["single", "multi_beat", "cross_episode"] = "single"
    spans: List[SpanOut]
    hook_event_id: str
    cliff_event_id: str
    angle: str = ""
    why_it_works: str = ""


class EpisodeAnalysisOut(BaseModel):
    summary: str
    speakers: List[SpeakerMap] = Field(default_factory=list)
    facts: List[FactOut] = Field(default_factory=list)
    reveals: List[RevealOut] = Field(default_factory=list)
    beats: List[BeatOut] = Field(default_factory=list)
    promos: List[PromoOut] = Field(default_factory=list)


class CharOut(BaseModel):
    name: str
    aliases: List[str] = Field(default_factory=list)
    role: str = ""
    description: str = ""
    first_episode: int = 0


class RelOut(BaseModel):
    a: str
    b: str
    kind: str
    status: Status = "inferred"
    since_episode: int = 0
    note: str = ""


class ArcOut(BaseModel):
    name: str
    summary: str = ""
    characters: List[str] = Field(default_factory=list)
    episodes: List[int] = Field(default_factory=list)
    setup: List[int] = Field(default_factory=list)
    escalation: List[int] = Field(default_factory=list)
    turn: List[int] = Field(default_factory=list)


class RevealTierOut(BaseModel):
    description: str
    episode: int
    level: Level
    keywords: List[str] = Field(default_factory=list)
    reveal_type: Literal["identity", "relationship", "scheme", "other"] = "other"
    major: bool = False


class SeriesOut(BaseModel):
    premise: str
    protagonist: str
    characters: List[CharOut] = Field(default_factory=list)
    relationships: List[RelOut] = Field(default_factory=list)
    arcs: List[ArcOut] = Field(default_factory=list)
    reveal_tiers: List[RevealTierOut] = Field(default_factory=list)
    trailers: List[PromoOut] = Field(default_factory=list)


class ZeroContextOut(BaseModel):
    can_identify_lead: bool
    understands_situation: bool
    understands_conflict: bool
    understands_stakes: bool
    relationships_clear: bool
    ends_with_question: bool
    confusing_points: List[str] = Field(default_factory=list)
    missing_context: List[str] = Field(default_factory=list)
    viewer_question: str = ""
    verdict: Literal["clear", "partly_clear", "confusing"]
    fix_suggestion: str = ""


class IssueOut(BaseModel):
    severity: Literal["low", "medium", "high"]
    message: str
    event_ids: List[str] = Field(default_factory=list)


class ExplanationOut(BaseModel):
    opening: str
    context: str
    escalation: str
    ending: str
    first_time_viewer: str
    main_weakness: str
    evidence_ids: List[str] = Field(default_factory=list)


ConflictType = Literal["betrayal", "humiliation", "physical_threat", "torture", "rescue", "accusation_trial", "romance",
                       "power_reversal", "scheming", "identity_reveal", "confrontation", "other"]
Emotion = Literal["helplessness", "defiance", "grief", "triumph", "fear", "tenderness", "outrage", "shock", "suspicion", "other"]
Outcome = Literal["threat_pending", "interrupted", "reveal_pending", "decision_pending", "rescue_pending", "reversal_pending", "other"]


class SituationOut(BaseModel):
    summary: str
    conflict_type: ConflictType = "other"
    emotional_situation: Emotion = "other"
    outcome: Outcome = "other"
    physical_action: str = "none"


class JudgeOut(BaseModel):
    hook_score: int = Field(ge=0, le=10)
    hook_reason: str
    cliff_score: int = Field(ge=0, le=10)
    cliff_reason: str
    emotion: int = Field(ge=0, le=10)
    why_it_works: str
    spoiler_level: int = Field(ge=0, le=4)
    spoiler_note: str = ""
    reveals_used: List[str] = Field(default_factory=list)
    earlier_alternative: str = ""
    integrity_issues: List[IssueOut] = Field(default_factory=list)
    explanation: Optional[ExplanationOut] = None          # prompt set v2+
    situation: Optional[SituationOut] = None              # prompt set v2+
    depends_on_reveals: List[str] = Field(default_factory=list)


class BriefOut(BaseModel):
    characters: List[str] = Field(default_factory=list)
    beat_types: List[str] = Field(default_factory=list)
    arcs: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    max_spoiler_level: int = Field(default=4, ge=0, le=4)
    episode_min: int = 0
    episode_max: int = 0
    modes: List[str] = Field(default_factory=list)
    rationale: str = ""


# --------------------------------------------------------------------------- rendering helpers

def event_line(ev: Event, t: Optional[float] = None) -> str:
    when = f"{t:5.1f}s" if t is not None else f"{fmt_ts(ev.start)}-{fmt_ts(ev.end)}"
    if ev.kind == "dialogue":
        d = f" ({ev.delivery})" if ev.delivery else ""
        o = " [off-screen]" if ev.offscreen else ""
        return f'{ev.event_id} | {when} | {(ev.speaker_raw or ev.speaker or "").upper()}{d}{o}: "{ev.text}"'
    return f"{ev.event_id} | {when} | {ev.kind.upper()}: {ev.text}"


# --------------------------------------------------------------------------- stage 1: per-episode analysis

def analyse_episodes(client: LLMClient, series: Series, system: str) -> Dict[int, EpisodeAnalysisOut]:
    n = len(series.episodes)

    def one(ep) -> Tuple[int, Optional[EpisodeAnalysisOut]]:
        prior = [e for e in series.episodes if e.number < ep.number]
        so_far = "\n".join(f"Ep {e.number}: {e.logline}" for e in prior) or "(this is the first episode)"
        user = prompt("episode_analysis", client.prompt_set, title=series.title, episode=ep.number, n_episodes=n,
                      duration=fmt_ts(ep.duration), story_so_far=so_far, logline=ep.logline, continuity=ep.continuity,
                      events="\n".join(event_line(e) for e in ep.events), beat_types=", ".join(BEAT_TYPES))
        r = client.structured("episode_analysis", system, user, EpisodeAnalysisOut, item=f"ep{ep.number:03d}")
        return ep.number, (r.parsed if r.ok else None)

    with ThreadPoolExecutor(max_workers=max(1, client.cfg.concurrency)) as pool:
        return {k: v for k, v in pool.map(one, series.episodes) if v is not None}


def merge_beats(beats: Dict[str, Beat], analyses: Dict[int, EpisodeAnalysisOut], idx: Dict[str, Event]) -> Dict[str, int]:
    """Blend model beat scores into the rule beat map. Returns counts incl. rejected ids."""
    stats = {"merged": 0, "unknown_ids": 0}
    touched_eps = set(analyses)
    mentioned = set()
    for epno, a in analyses.items():
        for b in a.beats:
            if b.event_id not in beats or idx[b.event_id].episode != epno:
                stats["unknown_ids"] += 1
                continue
            r = beats[b.event_id]
            r.hook_value = round(0.4 * r.hook_value + 0.6 * b.hook / 10, 3)
            r.cliff_value = round(0.4 * r.cliff_value + 0.6 * b.cliff / 10, 3)
            r.intensity = round(0.4 * r.intensity + 0.6 * b.intensity / 10, 3)
            r.types = sorted(set(r.types) | {t for t in b.types if t in BEAT_TYPES})
            if b.note:
                r.reasons.append(f"model: {b.note}")
            r.engine = "rules+llm"
            mentioned.add(b.event_id)
            stats["merged"] += 1
    for eid, r in beats.items():
        if eid not in mentioned and idx[eid].episode in touched_eps:
            r.hook_value = round(r.hook_value * 0.8, 3)
            r.cliff_value = round(r.cliff_value * 0.8, 3)
            r.intensity = round(r.intensity * 0.85, 3)
    return stats


def apply_aliases(series: Series, analyses: Dict[int, EpisodeAnalysisOut]) -> Dict[str, str]:
    """Collect label->name maps; keep a mapping only when the model gives the same answer consistently."""
    votes: Dict[str, Dict[str, int]] = {}
    for a in analyses.values():
        for m in a.speakers:
            lab = m.label.strip().title()
            name = m.character.strip()
            if not name or name.title() == lab:
                continue
            votes.setdefault(lab, {}).setdefault(name, 0)
            votes[lab][name] += 1
    out = {}
    for lab, cand in votes.items():
        name, n = max(cand.items(), key=lambda kv: kv[1])
        if n >= 1 and n >= sum(cand.values()) * 0.6:
            out[lab] = name
    # canonical names should themselves match existing speaker names when possible
    known = {e.speaker for ep in series.episodes for e in ep.events if e.speaker}
    for lab, name in list(out.items()):
        first = name.split()[0].title()
        match = [k for k in known if k == name.title() or k == first]
        out[lab] = match[0] if match else name
    return out


# --------------------------------------------------------------------------- stage 2: series synthesis

def synthesise(client: LLMClient, series: Series, analyses: Dict[int, EpisodeAnalysisOut], beats: Dict[str, Beat],
               idx: Dict[str, Event], system: str) -> Optional[SeriesOut]:
    eps_txt = []
    for n in sorted(analyses):
        a = analyses[n]
        rv = "; ".join(f"[{r.level}] {r.description}" for r in a.reveals[:4])
        sp = ", ".join(f"{m.label}={m.character}" for m in a.speakers if m.label.title() != m.character.title())
        eps_txt.append(f"Ep {n}: {a.summary} | reveals: {rv or '-'} | aliases: {sp or '-'}")
    top = []
    for ep in series.episodes:
        evs = sorted(ep.events, key=lambda e: -(beats[e.event_id].hook_value + beats[e.event_id].cliff_value + beats[e.event_id].intensity))[:5]
        top += sorted(evs, key=lambda e: e.index)
    beats_txt = "\n".join(f"{e.event_id} | ep{e.episode} | {event_line(e).split(' | ', 1)[1]}" for e in top)
    user = prompt("series_synthesis", client.prompt_set, title=series.title, n_episodes=len(series.episodes),
                  episodes="\n".join(eps_txt), beats=beats_txt)
    r = client.structured("series_synthesis", system, user, SeriesOut, item="series")
    return r.parsed if r.ok else None


def bible_from_llm(rules_bible: StoryBible, so: Optional[SeriesOut], analyses: Dict[int, EpisodeAnalysisOut],
                   series: Series, idx: Dict[str, Event]) -> StoryBible:
    b = rules_bible.model_copy(deep=True)
    for n, a in analyses.items():
        b.episode_summaries[n] = a.summary
        for f in a.facts:
            from ..models import Claim
            b.claims.append(Claim(text=f.text, status=f.status, episode=n, event_ids=[e for e in f.event_ids if e in idx]))
    # reveal registry: per-episode reveals (temporal: learned in that episode)
    reveals = []
    for n in sorted(analyses):
        for i, r in enumerate(analyses[n].reveals):
            reveals.append(Reveal(reveal_id=f"R{n:03d}.{i + 1}", description=r.description, episode=n, level=r.level,
                                  keywords=[k.lower() for k in r.keywords], event_ids=[e for e in r.event_ids if e in idx],
                                  status="inferred", reveal_type=r.reveal_type, major=r.major))
    if so:
        order = ["premise", "curiosity", "escalation", "character", "twist", "resolution", "series_defining"]
        for i, t in enumerate(so.reveal_tiers):   # series-level view can promote a reveal's tier
            hit = False
            for r in reveals:
                if r.episode == t.episode and set(k.lower() for k in t.keywords) & set(r.keywords):
                    hit = True
                    if order.index(t.level) > order.index(r.level):
                        r.level = t.level
                    if t.major:
                        r.major = True
                    if r.reveal_type == "other":
                        r.reveal_type = t.reveal_type
            if not hit and (t.major or t.reveal_type in ("identity", "relationship")):
                # a series-level reveal no single episode analysis recorded (e.g. a secret identity built up over episodes)
                reveals.append(Reveal(reveal_id=f"RS{i + 1:02d}", description=t.description, episode=t.episode, level=t.level,
                                      keywords=[k.lower() for k in t.keywords], status="inferred",
                                      reveal_type=t.reveal_type, major=t.major))
        b.premise = so.premise or b.premise
        # Protagonist stays the most frequent speaker (a counted fact). The model's name is
        # only display text: an earlier version took its first word and got "Lady".
        b.premise = so.premise or b.premise
        known = {c.name: c for c in b.characters}
        merged = []
        for c in so.characters:
            base = known.get(c.name) or known.get(c.name.split()[0])
            eps = set(base.episodes) if base else set()
            lines = base.line_count if base else 0
            for al in c.aliases:
                k = known.get(al.title())
                if k and k is not base:
                    eps |= set(k.episodes)
                    lines += k.line_count
            merged.append(Character(name=c.name, aliases=c.aliases, role=c.role, description=c.description,
                                    first_episode=c.first_episode or (min(eps) if eps else 0), line_count=lines,
                                    episodes=sorted(eps)))
        if merged:
            b.characters = sorted(merged, key=lambda c: -c.line_count)
        b.relationships = [Relationship(**r.model_dump()) for r in so.relationships] or b.relationships
        if so.arcs:
            b.arcs = [Arc(arc_id=f"A{i + 1}", name=a.name, summary=a.summary, characters=a.characters, episodes=sorted(set(a.episodes)),
                          stages={k: v for k, v in (("setup", a.setup), ("escalation", a.escalation), ("turn", a.turn)) if v})
                      for i, a in enumerate(so.arcs)]
    if reveals:
        b.reveals = reveals
    b.engine = "rules+llm"
    return b


# --------------------------------------------------------------------------- stage 3: judging

def transcript(c: PromoCandidate, tls) -> str:
    rows, acc = [], 0.0
    for s in c.segments:
        for ev in tls[s.episode].events_in(s.start, s.end):
            rows.append(event_line(ev, acc + max(0.0, ev.start - s.start)))
        acc += s.end - s.start
        rows.append(f"--- cut ({'next segment' if s is not c.segments[-1] else 'END OF PROMO'}) ---")
    return "\n".join(rows)


def judge(client: LLMClient, c: PromoCandidate, tls, bible: StoryBible, system: str) -> Tuple[Optional[ZeroContextOut], Optional[JudgeOut]]:
    tr = transcript(c, tls)
    # Zero-context test is BLINDED: the model sees only the clip, never the story bible.
    zc = client.structured("zero_context", system, prompt("zero_context", client.prompt_set, transcript=tr),
                           ZeroContextOut, item=c.candidate_id)
    last = max(c.episodes)
    ctx = "\n".join(f"Ep {n}: {s}" for n, s in sorted(bible.episode_summaries.items()) if n <= last)[-6000:]
    if client.prompt_set == "v1":
        rv = "\n".join(f"{r.episode}: {r.level}: {r.description}" for r in bible.reveals if r.episode <= last)[-4000:]
    else:
        rv = "\n".join(f"{r.episode} | {r.reveal_type} | {r.level}{' | MAJOR' if r.major else ''} | {r.description}"
                       for r in bible.reveals if r.episode <= last and (r.major or r.level in ("twist", "series_defining")
                                                                        or r.reveal_type in ("identity", "relationship")))[-5000:]
    segs = "; ".join(f"ep{s.episode} {fmt_ts(s.start)}-{fmt_ts(s.end)}" for s in c.segments)
    ej = client.structured("editorial_judge", system,
                           prompt("editorial_judge", client.prompt_set, premise=bible.premise, mode=c.mode, runtime=c.runtime,
                                  segments=segs, context=ctx, reveals=rv or "(none)", transcript=tr),
                           JudgeOut, item=c.candidate_id)
    return (zc.parsed if zc.ok else None), (ej.parsed if ej.ok else None)


def interpret_brief(client: LLMClient, brief: str, bible: StoryBible, n_eps: int, system: str) -> Optional[BriefOut]:
    chars = "; ".join(f"{c.name}: {', '.join(c.aliases)}" for c in bible.characters[:25])
    arcs = "; ".join(f"{a.arc_id} {a.name}" for a in bible.arcs)
    r = client.structured("creative_brief", system, prompt("creative_brief", client.prompt_set, brief=brief, characters=chars,
                                                            arcs=arcs, beat_types=", ".join(BEAT_TYPES), n_episodes=n_eps),
                          BriefOut, item="brief")
    return r.parsed if r.ok else None
