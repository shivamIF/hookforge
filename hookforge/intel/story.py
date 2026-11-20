"""Story Bible — rule-based construction.

What rules can know reliably: who speaks, how often, where; the writers' own
loglines and continuity notes (explicit facts); which supporting character
dominates which stretch of episodes (a usable arc map). What they cannot know
(aliases like 'Lady In Red Coat' = Mara, motives, who-knows-what) is left to
the LLM stage and marked as such.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Dict, List

from ..models import Arc, Character, Claim, Relationship, Reveal, Series, StoryBible

REVEAL_CUES = {
    "series_defining": ["true identity", "rightful", "presumed-dead", "presumed dead", "proclaimed", "never died", "is the duke",
                        "secret identity", "real identity", "is alive", "returns from the dead", "reclaim"],
    "twist": ["discovers", "realizes", "realises", "unmask", "uncover", "framed", "frame her", "frame him", "exposes",
              "expose", "confession", "learns", "recognizes", "recognises", "witnessed", "poisoned"],
    "escalation": ["arrest", "trial", "dungeon", "execution", "gallows", "ablaze", "attack", "threat", "ultimatum", "imprisoned"],
}
LEVEL_ORDER = ["premise", "curiosity", "escalation", "character", "twist", "resolution", "series_defining"]
STOP = set("the a an and or of to in on at for with her his their its as by from into is are was were be been that this "
           "who whom which while after before when where only just then than she he they it them him".split())


def _keywords(text: str) -> List[str]:
    words = re.findall(r"[A-Za-z][A-Za-z'\-]+", text)
    caps = [w for w in words if w[0].isupper() and w.lower() not in STOP]
    return list(dict.fromkeys(w.lower() for w in caps))[:8]


def build_bible_rules(series: Series) -> StoryBible:
    lines = Counter()
    eps_by_char: Dict[str, set] = defaultdict(set)
    raw_labels: Dict[str, set] = defaultdict(set)
    for ep in series.episodes:
        for ev in ep.events:
            if ev.kind == "dialogue" and ev.speaker:
                lines[ev.speaker] += 1
                eps_by_char[ev.speaker].add(ep.number)
                raw_labels[ev.speaker].add(ev.speaker_raw or ev.speaker)
    protagonist = lines.most_common(1)[0][0] if lines else ""
    chars = []
    for name, n in lines.most_common():
        eps = sorted(eps_by_char[name])
        role = "protagonist" if name == protagonist else ("major" if n >= 30 else "supporting" if n >= 8 else "minor")
        chars.append(Character(name=name, aliases=sorted(a for a in raw_labels[name] if a.title() != name), role=role,
                               first_episode=eps[0], line_count=n, episodes=eps))

    # explicit facts = writers' loglines / continuity notes
    claims = []
    for ep in series.episodes:
        if ep.logline:
            claims.append(Claim(text=ep.logline, status="explicit", episode=ep.number))

    # reveal registry from loglines (audience learns X in episode N)
    reveals: List[Reveal] = []
    for ep in series.episodes:
        low = ep.logline.lower()
        level = None
        for lvl in ("series_defining", "twist", "escalation"):
            if any(c in low for c in REVEAL_CUES[lvl]):
                level = lvl
                break
        if level is None and ep.number <= max(3, len(series.episodes) // 10):
            level = "premise"
        if level:
            reveals.append(Reveal(reveal_id=f"R{ep.number:03d}", description=ep.logline, episode=ep.number, level=level,
                                  keywords=_keywords(ep.logline), status="inferred"))

    # arc map: contiguous runs of episodes sharing the dominant non-protagonist speaker
    dom = {}
    for ep in series.episodes:
        c = Counter(ev.speaker for ev in ep.events if ev.kind == "dialogue" and ev.speaker and ev.speaker != protagonist)
        dom[ep.number] = c.most_common(1)[0][0] if c else ""
    arcs: List[Arc] = []
    run: List[int] = []
    cur = None
    eps_sorted = [e.number for e in series.episodes]

    def close():
        if run:
            name = f"{protagonist} & {cur}" if cur else f"{protagonist} alone"
            n = len(run)
            stages = {"setup": run[: max(1, n // 4)], "escalation": run[max(1, n // 4): max(2, 3 * n // 4)],
                      "turn": run[max(2, 3 * n // 4):]}
            arcs.append(Arc(arc_id=f"A{len(arcs) + 1}", name=name, characters=[c for c in (protagonist, cur) if c],
                            episodes=list(run), stages={k: v for k, v in stages.items() if v},
                            summary=" / ".join(series.episode(e).logline.split(",")[0] for e in run[:2])))

    for n in eps_sorted:
        d = dom[n]
        # tolerate one-episode interruptions
        if cur is None or d == cur:
            cur = cur or d
            run.append(n)
        else:
            nxt = dom.get(n + 1)
            if nxt == cur:
                run.append(n)
            else:
                close()
                run, cur = [n], d
    close()
    # merge tiny arcs into neighbours
    merged: List[Arc] = []
    for a in arcs:
        if merged and len(a.episodes) < 2:
            merged[-1].episodes += a.episodes
            continue
        merged.append(a)
    for i, a in enumerate(merged):
        a.arc_id = f"A{i + 1}"

    rels = []
    co = Counter()
    for ep in series.episodes:
        sp = sorted({ev.speaker for ev in ep.events if ev.kind == "dialogue" and ev.speaker})
        for i, a in enumerate(sp):
            for b in sp[i + 1:]:
                co[(a, b)] += 1
    for (a, b), n in co.most_common(15):
        rels.append(Relationship(a=a, b=b, kind=f"share scenes in {n} episodes", status="inferred",
                                 since_episode=min(set(eps_by_char[a]) & set(eps_by_char[b]))))

    first = series.episodes[0] if series.episodes else None
    return StoryBible(title=series.title, premise=first.logline if first else "", protagonist=protagonist,
                      characters=chars, relationships=rels, arcs=merged, reveals=reveals,
                      episode_summaries={ep.number: ep.logline for ep in series.episodes}, claims=claims, engine="rules")


def reveal_level_index(level: str) -> int:
    return {"premise": 1, "curiosity": 1, "escalation": 2, "character": 2, "twist": 3, "resolution": 3,
            "series_defining": 4}.get(level, 0)
