"""Typed data model shared by every stage.

Source-of-truth objects (Series/Episode/Scene/Event) are produced only by the
deterministic parser. Everything downstream refers to events by their stable
`event_id`, so no stage can invent a timestamp.
"""
from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

EventKind = Literal["camera", "action", "dialogue", "sfx"]


class Event(BaseModel):
    event_id: str                      # e.g. E007-S02-B015
    episode: int
    scene: int
    index: int                         # order within the episode
    kind: EventKind
    start: float                       # seconds, episode-relative
    end: float
    text: str
    speaker_raw: Optional[str] = None  # label exactly as written
    speaker: Optional[str] = None      # canonical character name
    delivery: Optional[str] = None     # e.g. "Cold, Commanding"
    offscreen: bool = False            # (O.S.) / (V.O.)
    line_no: int = 0                   # 1-based line in source file

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


class Scene(BaseModel):
    episode: int
    number: int
    heading: str
    start: float
    end: float
    event_ids: List[str] = Field(default_factory=list)


class ParseIssue(BaseModel):
    episode: Optional[int] = None
    file: str
    line_no: int = 0
    severity: Literal["error", "warning", "info"]
    code: str
    message: str


class Episode(BaseModel):
    number: int
    source_file: str
    source_id: Optional[str] = None
    logline: str = ""
    continuity: str = ""
    duration: float = 0.0
    scenes: List[Scene] = Field(default_factory=list)
    events: List[Event] = Field(default_factory=list)


class Series(BaseModel):
    title: str
    input_id: str                      # sha256 of the input files
    episodes: List[Episode] = Field(default_factory=list)
    issues: List[ParseIssue] = Field(default_factory=list)
    speaker_aliases: Dict[str, str] = Field(default_factory=dict)

    def event_index(self) -> Dict[str, Event]:
        return {e.event_id: e for ep in self.episodes for e in ep.events}

    def episode(self, n: int) -> Episode:
        for ep in self.episodes:
            if ep.number == n:
                return ep
        raise KeyError(n)


# --------------------------------------------------------------------------- beats

BEAT_TYPES = [
    "betrayal", "humiliation", "rescue", "threat", "ultimatum", "revelation",
    "power_reversal", "confrontation", "entrance", "violence", "romance",
    "suspense", "defiance", "accusation", "shock_reaction", "grief", "scheming",
]


class Beat(BaseModel):
    event_id: str
    episode: int
    intensity: float = 0.0          # 0..1 overall dramatic charge
    hook_value: float = 0.0         # 0..1 how well it stops a scroll
    cliff_value: float = 0.0        # 0..1 how unresolved a cut here feels
    visual_value: float = 0.0       # 0..1 scripted visual potential
    types: List[str] = Field(default_factory=list)
    reasons: List[str] = Field(default_factory=list)
    engine: str = "rules"


# --------------------------------------------------------------------------- story bible

class Claim(BaseModel):
    text: str
    status: Literal["explicit", "inferred", "uncertain"] = "explicit"
    episode: int
    event_ids: List[str] = Field(default_factory=list)


class Character(BaseModel):
    name: str
    aliases: List[str] = Field(default_factory=list)
    role: str = ""
    description: str = ""
    first_episode: int = 0
    line_count: int = 0
    episodes: List[int] = Field(default_factory=list)


class Reveal(BaseModel):
    reveal_id: str
    description: str
    episode: int                     # first episode the AUDIENCE learns it
    level: Literal["premise", "curiosity", "escalation", "character", "twist", "resolution", "series_defining"]
    keywords: List[str] = Field(default_factory=list)
    event_ids: List[str] = Field(default_factory=list)
    status: Literal["explicit", "inferred", "uncertain"] = "explicit"
    reveal_type: str = "other"        # identity | relationship | scheme | other
    major: bool = False               # knowing it in advance spoils a later payoff


class Arc(BaseModel):
    arc_id: str
    name: str
    summary: str = ""
    characters: List[str] = Field(default_factory=list)
    episodes: List[int] = Field(default_factory=list)
    stages: Dict[str, List[int]] = Field(default_factory=dict)   # setup/escalation/turn/resolution -> episodes


class Relationship(BaseModel):
    a: str
    b: str
    kind: str
    status: Literal["explicit", "inferred", "uncertain"] = "explicit"
    since_episode: int = 0
    note: str = ""


class StoryBible(BaseModel):
    title: str
    premise: str = ""
    protagonist: str = ""
    characters: List[Character] = Field(default_factory=list)
    relationships: List[Relationship] = Field(default_factory=list)
    arcs: List[Arc] = Field(default_factory=list)
    reveals: List[Reveal] = Field(default_factory=list)
    episode_summaries: Dict[int, str] = Field(default_factory=dict)
    claims: List[Claim] = Field(default_factory=list)
    engine: str = "rules"


# --------------------------------------------------------------------------- promos

class Segment(BaseModel):
    episode: int
    start: float
    end: float
    first_event_id: str
    last_event_id: str
    role: Literal["hook", "context", "escalation", "cliffhanger", "full"] = "full"

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 2)


class Scores(BaseModel):
    hook: float = 0.0
    cliffhanger: float = 0.0
    clarity: float = 0.0
    emotion: float = 0.0
    escalation: float = 0.0
    visual: float = 0.0
    overall: float = 0.0


class Risk(BaseModel):
    code: str                      # spoiler / integrity / weak_context / duration / grounding / redundancy
    severity: Literal["block", "high", "medium", "low", "info"]
    message: str
    evidence: List[str] = Field(default_factory=list)   # event ids


class ZeroContext(BaseModel):
    verdict: Literal["clear", "partly_clear", "confusing"] = "partly_clear"
    checks: Dict[str, bool] = Field(default_factory=dict)
    missing: List[str] = Field(default_factory=list)
    fix: str = ""
    engine: str = "rules"


class Spoiler(BaseModel):
    level: int = 0                 # 0 none, 1 premise, 2 curiosity/escalation, 3 twist, 4 series-defining
    label: str = "none"
    reveals: List[str] = Field(default_factory=list)
    note: str = ""
    earlier_alternative: Optional[str] = None
    engine: str = "rules"
    model_level: Optional[int] = None                  # what the judge said, before evidence checks
    evidence: List[str] = Field(default_factory=list)  # registry-based reasons the level was raised


class PromoCandidate(BaseModel):
    candidate_id: str
    mode: Literal["single", "multi_beat", "cross_episode"]
    title: str = ""
    segments: List[Segment]
    runtime: float = 0.0
    hook_event_id: str = ""
    hook_offset: float = 0.0          # seconds into the assembled promo
    hook_text: str = ""
    cliff_event_id: str = ""
    cliff_text: str = ""
    why_it_works: str = ""
    angle: str = ""                   # promotional angle e.g. "betrayal", "rescue"
    characters: List[str] = Field(default_factory=list)
    beat_types: List[str] = Field(default_factory=list)
    arc_ids: List[str] = Field(default_factory=list)
    scores: Scores = Field(default_factory=Scores)
    zero_context: ZeroContext = Field(default_factory=ZeroContext)
    spoiler: Spoiler = Field(default_factory=Spoiler)
    risks: List[Risk] = Field(default_factory=list)
    evidence_event_ids: List[str] = Field(default_factory=list)
    origin: str = "rules"             # which generator proposed it
    judged_by: str = "rules"          # which engine evaluated it
    valid: bool = True
    feedback_adjustment: float = 0.0
    feedback_notes: List[str] = Field(default_factory=list)
    cut_variants: Dict[str, dict] = Field(default_factory=dict)
    explanation: Dict[str, str] = Field(default_factory=dict)   # opening/context/escalation/ending/first_time_viewer/main_weakness
    explanation_ids: List[str] = Field(default_factory=list)    # event ids the explanation cites (verified inside the clip)
    situation: Dict[str, str] = Field(default_factory=dict)     # summary/conflict_type/emotional_situation/outcome/physical_action

    @property
    def episodes(self) -> List[int]:
        return sorted({s.episode for s in self.segments})
