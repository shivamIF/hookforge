"""Creative-brief search. A brief becomes structured constraints (rules or LLM),
then (1) filters/re-ranks the existing validated pool and (2) runs targeted
generation anchored on matching beats. Results pass the same validation."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .models import BEAT_TYPES, StoryBible

SYNONYMS = {
    "defiance": ["defian", "defy", "stand up", "stands up", "refus", "pride", "dignity", "won't break", "strong"],
    "betrayal": ["betray", "cheat", "abandon", "jilted", "left at the altar", "backstab"],
    "rescue": ["rescue", "save", "saves", "hero", "protect"],
    "romance": ["romance", "romantic", "love", "kiss", "chemistry", "couple"],
    "revelation": ["reveal", "secret", "identity", "twist", "truth", "mystery"],
    "power_reversal": ["revenge", "payback", "reversal", "comeback", "rises", "duke", "power"],
    "humiliation": ["humiliat", "mock", "shame", "disgrace"],
    "threat": ["threat", "danger", "villain", "menac"],
    "ultimatum": ["ultimatum", "choice", "or else"],
    "violence": ["fight", "slap", "action", "attack", "torture"],
    "suspense": ["suspense", "tense", "thriller"],
    "scheming": ["scheme", "plot", "conspir"],
    "grief": ["sad", "cry", "tears", "grief", "heartbreak"],
}


def interpret_rules(brief: str, bible: StoryBible, n_eps: int) -> Dict:
    low = brief.lower()
    chars = []
    for c in bible.characters:
        names = [c.name] + list(c.aliases)
        if any(re.search(r"\b" + re.escape(n.lower().split()[0] if len(n.split()) > 1 and n.split()[0] not in ("Lady", "Lord", "The") else n.lower()) + r"\b", low) for n in names if n):
            chars.append(c.name)
    types = [t for t, syn in SYNONYMS.items() if any(s in low for s in syn) or t.replace("_", " ") in low]
    max_sp = 4
    if re.search(r"(no spoil|without spoil|avoid spoil|spoiler[- ]free|preserv|protect|keep .* secret|hide)", low):
        max_sp = 2
    ep_min, ep_max = 0, 0
    if re.search(r"\b(early|opening|first episodes|premise)\b", low):
        ep_max = max(3, n_eps // 3)
    if re.search(r"\b(late|finale|ending|last episodes)\b", low):
        ep_min = max(1, 2 * n_eps // 3)
    m = re.search(r"episodes? (\d+)\s*(?:-|to|–)\s*(\d+)", low)
    if m:
        ep_min, ep_max = int(m.group(1)), int(m.group(2))
    modes = []
    if re.search(r"(trailer|across episodes|journey|transformation|arc|stages)", low):
        modes.append("cross_episode")
    if re.search(r"(single scene|one scene|continuous)", low):
        modes.append("single")
    return {"characters": chars, "beat_types": types, "arcs": [], "keywords": [], "max_spoiler_level": max_sp,
            "episode_min": ep_min, "episode_max": ep_max, "modes": modes,
            "rationale": "Keyword interpretation (rule engine).", "engine": "rules"}


def relevance(c, q: Dict, bible: StoryBible) -> float:
    parts, got = 0, 0.0
    if q["characters"]:
        parts += 1
        aliases = {a.title() for ch in bible.characters if ch.name in q["characters"] for a in ch.aliases} | set(q["characters"])
        got += 1.0 if set(c.characters) & aliases else 0.0
    if q["beat_types"]:
        parts += 1
        bt = set(c.beat_types) | {c.angle}
        got += len(bt & set(q["beat_types"])) / len(q["beat_types"])
    if q.get("arcs"):
        parts += 1
        got += 1.0 if set(c.arc_ids) & set(q["arcs"]) else 0.0
    if q.get("modes"):
        parts += 1
        got += 1.0 if c.mode in q["modes"] else 0.0
    return got / parts if parts else 0.5


def passes(c, q: Dict) -> bool:
    if c.spoiler.level > q.get("max_spoiler_level", 4):
        return False
    if q.get("episode_min") and min(c.episodes) < q["episode_min"]:
        return False
    if q.get("episode_max") and max(c.episodes) > q["episode_max"]:
        return False
    return True


def normalise(q: Dict, bible: StoryBible) -> Dict:
    names = {c.name for c in bible.characters}
    q["characters"] = [c for c in q.get("characters", []) if c in names]
    q["beat_types"] = [t for t in q.get("beat_types", []) if t in BEAT_TYPES]
    arc_ids = {a.arc_id for a in bible.arcs}
    arc_by_name = {a.name.lower(): a.arc_id for a in bible.arcs}
    q["arcs"] = [a if a in arc_ids else arc_by_name.get(a.lower(), "") for a in q.get("arcs", [])]
    q["arcs"] = [a for a in q["arcs"] if a]
    q["modes"] = [m for m in q.get("modes", []) if m in ("single", "multi_beat", "cross_episode")]
    return q
