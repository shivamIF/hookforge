"""Ranking, redundancy detection, the diversified slate and the posting plan.

Final score = overall quality − explicit risk penalties + editor-feedback adjustment.
Each adjustment is written onto the candidate so the UI can explain it.

Portfolio = maximal-marginal-relevance selection with a quality floor:
    pick argmax  final(c) − λ · max_sim(c, already picked)
among candidates whose final score is within `floor` of the best. A weak promo is
never added just to fill a category.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .models import PromoCandidate

SPOILER_PENALTY = {
    "conservative": {4: 0.30, 3: 0.15, 2: 0.03},
    "balanced": {4: 0.15, 3: 0.05},
    "aggressive": {4: 0.03},
}
SEV_PENALTY = {"high": 0.10, "medium": 0.04, "low": 0.01}


def final_score(c: PromoCandidate, spoiler_mode: str) -> Tuple[float, List[str]]:
    notes = []
    s = c.scores.overall
    p = SPOILER_PENALTY.get(spoiler_mode, {}).get(c.spoiler.level, 0.0)
    if p:
        s -= p
        notes.append(f"−{p:.2f} spoiler ({c.spoiler.label}, {spoiler_mode} mode)")
    for r in c.risks:
        if r.code == "integrity" and r.severity in SEV_PENALTY:
            s -= SEV_PENALTY[r.severity]
            notes.append(f"−{SEV_PENALTY[r.severity]:.2f} integrity: {r.message[:50]}…")
    if c.zero_context.verdict == "confusing":
        s -= 0.06
        notes.append("−0.06 confusing to a new viewer")
    if c.feedback_adjustment:
        s += c.feedback_adjustment
        notes.append(f"{c.feedback_adjustment:+.2f} editor feedback")
    return round(s, 4), notes


def footage_similarity(a: PromoCandidate, b: PromoCandidate) -> float:
    """Original measure: shared footage, episodes, angle, characters, arc, hook."""
    ov = 0.0
    for sa in a.segments:
        for sb in b.segments:
            if sa.episode == sb.episode:
                ov += max(0.0, min(sa.end, sb.end) - max(sa.start, sb.start))
    footage = ov / max(1.0, min(a.runtime, b.runtime))
    eps = len(set(a.episodes) & set(b.episodes)) / max(1, len(set(a.episodes) | set(b.episodes)))
    angle = 1.0 if a.angle == b.angle else 0.0
    chars = len(set(a.characters) & set(b.characters)) / max(1, len(set(a.characters) | set(b.characters)))
    arcs = 1.0 if set(a.arc_ids) & set(b.arc_ids) else 0.0
    hook_same = 1.0 if a.hook_event_id == b.hook_event_id else 0.0
    return round(min(1.0, 0.45 * footage + 0.15 * eps + 0.15 * angle + 0.1 * chars + 0.05 * arcs + 0.1 * hook_same + (0.3 if footage > 0.5 else 0)), 3)


def similarity(a: PromoCandidate, b: PromoCandidate, sem: Optional[Dict] = None) -> float:
    """max(footage similarity, situation similarity). Situation similarity ignores character
    names, so two promos are not 'the same' merely because the same people are in them."""
    f = footage_similarity(a, b)
    if not sem:
        return f
    from .evaluate.evidence import situation_similarity
    s, _ = situation_similarity(a, b, sem)
    return max(f, s)


def explain_similarity(a, b, sem) -> str:
    from .evaluate.evidence import situation_similarity
    f = footage_similarity(a, b)
    s, why = situation_similarity(a, b, sem) if sem else (0.0, "")
    return f"same situation ({why}; {s:.2f})" if s >= f else f"shared footage/episode ({f:.2f})"


def tier_of(c: PromoCandidate) -> int:
    """0 = evaluated by the model judge, 1 = rule-only. Scores from the two are not calibrated
    against each other, so they are never interleaved in one list."""
    return 0 if c.judged_by != "rules" else 1


def rank(cands: List[PromoCandidate], spoiler_mode: str = "balanced", tiered: bool = True) -> List[Tuple[PromoCandidate, float, List[str]]]:
    rows = []
    any_judged = tiered and any(c.valid and tier_of(c) == 0 for c in cands)
    for c in cands:
        if not c.valid:
            continue
        f, notes = final_score(c, spoiler_mode)
        if any_judged and tier_of(c) == 1:
            notes = notes + ["rule-only tier: not model-judged, listed after all judged promos"]
        rows.append((c, f, notes))
    rows.sort(key=lambda r: ((tier_of(r[0]) if any_judged else 0), -r[1]))
    return rows


def redundancy(rows, threshold: float = 0.55, sem: Optional[Dict] = None) -> Dict[str, List[str]]:
    dup: Dict[str, List[str]] = {}
    for i, (a, fa, _) in enumerate(rows):
        for b, fb, _ in rows[:i]:
            if similarity(a, b, sem) >= threshold:
                dup.setdefault(a.candidate_id, []).append(b.candidate_id)
    return dup


def portfolio(rows, k: int = 8, lam: float = 0.35, floor: float = 0.12, sem: Optional[Dict] = None,
              dup_threshold: float = 0.55) -> List[Dict]:
    """MMR with a quality floor, drawn only from the top tier so every slate pick was evaluated
    the same way. A candidate that is a situation-level duplicate (>= dup_threshold) of a pick is
    excluded outright, not just penalised."""
    if not rows:
        return []
    top_tier = 0 if (sem is not None and any(tier_of(r[0]) == 0 for r in rows)) else None   # tiers only in v2+ ranking
    pool_rows = [r for r in rows if top_tier is None or tier_of(r[0]) == top_tier]
    best = pool_rows[0][1]
    pool = [r for r in pool_rows if r[1] >= best - floor]
    picked: List[Tuple[PromoCandidate, float, List[str]]] = []
    out = []
    while pool and len(picked) < k:
        def mmr(r):
            sims = [(similarity(r[0], p[0], sem), p) for p in picked]
            ms = max((x for x, _ in sims), default=0.0)
            return r[1] - lam * ms, ms
        if sem is not None:
            pool = [r for r in pool if mmr(r)[1] < dup_threshold]
        if not pool:
            break
        r = max(pool, key=lambda r: mmr(r)[0])
        val, ms = mmr(r)
        pool.remove(r)
        if picked and sem is None:      # original (v1) wording, kept so the recorded run replays byte-for-byte
            reason = (f"adds a new angle ({r[0].angle.replace('_', ' ')}, eps {', '.join(map(str, r[0].episodes))}); "
                      f"max similarity to slate {ms:.2f}")
        elif picked:
            nearest = max(picked, key=lambda p: similarity(r[0], p[0], sem))
            reason = (f"adds a new situation ({r[0].situation.get('summary') or r[0].angle.replace('_', ' ')}; eps "
                      f"{', '.join(map(str, r[0].episodes))}); closest slate pick {nearest[0].candidate_id}: "
                      f"{explain_similarity(r[0], nearest[0], sem)}")
        else:
            reason = "highest-scoring promo"
        picked.append(r)
        out.append({"candidate_id": r[0].candidate_id, "final": r[1], "mmr": round(val, 4), "max_similarity": ms, "reason": reason})
    return out


def posting_plan(rows, slate: List[Dict]) -> List[Dict]:
    """Order the slate for release: sell the premise first, keep twists for later."""
    by_id = {r[0].candidate_id: r for r in rows}
    items = [by_id[s["candidate_id"]] for s in slate]
    # spoiler level first, then story position: a cold audience should meet the premise before later arcs
    items.sort(key=lambda r: (r[0].spoiler.level, min(r[0].episodes), -r[1]))
    plan = []
    for i, (c, f, _) in enumerate(items, 1):
        if i == 1:
            why = ("Post first: premise-level, earliest in the story — introduces the core conflict to cold audiences."
                   if c.spoiler.level <= 1 else
                   f"Post first: lowest spoiler exposure in the slate ({c.spoiler.label}); no premise-level promo qualified.")
        elif c.spoiler.level <= 1:
            why = "Premise-level: safe for any audience, reinforces the core conflict."
        elif c.spoiler.level == 2:
            why = "Escalation: raises stakes for viewers who saw the premise promo."
        else:
            why = f"Hold until the premise promos have run — contains {c.spoiler.label} material."
        plan.append({"slot": i, "candidate_id": c.candidate_id, "title": c.title, "spoiler": c.spoiler.label, "why": why})
    return plan
