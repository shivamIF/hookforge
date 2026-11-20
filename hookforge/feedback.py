"""Editorial feedback → transparent ranking adjustments.

Nothing is 'learned' by a model. Feedback is stored as structured records and
converted by fixed, inspectable rules into (a) scoring-weight shifts, (b) per-angle
and per-mode affinities and (c) a stricter spoiler mode. Every adjustment is
written onto the candidate as a human-readable note.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from .discover.scoring import WEIGHTS
from .models import PromoCandidate

REASONS = {
    "weak_hook": "Hook is weak", "weak_cliffhanger": "Ending resolves / no cliffhanger",
    "insufficient_context": "Confusing without context", "spoiler": "Spoils too much",
    "misleading": "Misleading combination", "redundant": "Too similar to another promo",
    "great_hook": "Great hook", "great_cliffhanger": "Great cliffhanger", "love_angle": "More of this angle",
}
WEIGHT_FOR = {"weak_hook": "hook", "weak_cliffhanger": "cliffhanger", "insufficient_context": "clarity"}


class FeedbackStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> List[Dict]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except json.JSONDecodeError:
                return []
        return []

    def add(self, c: PromoCandidate, decision: str, reasons: List[str], note: str = "", run_id: str = "") -> Dict:
        entries = self.load()
        reasons = [r for r in reasons if r in REASONS]
        prev = next((e for e in entries if e["candidate_id"] == c.candidate_id and e.get("run_id") == run_id), None)
        if decision == "neutral" and prev is not None:
            # a note-only save never erases an earlier approve/reject; reasons stay unless new ones are given
            if prev.get("decision") in ("approve", "reject"):
                decision = prev["decision"]
            if not reasons:
                reasons = list(prev.get("reasons", []))
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "run_id": run_id, "candidate_id": c.candidate_id,
               "decision": decision, "reasons": reasons, "note": note[:500],
               "angle": c.angle, "mode": c.mode, "beat_types": c.beat_types, "spoiler_level": c.spoiler.level,
               "episodes": c.episodes}
        entries = [e for e in entries if not (e["candidate_id"] == c.candidate_id and e.get("run_id") == run_id)] + [rec]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(entries, indent=2))
        return rec

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def load_for(self, run_id: str) -> List[Dict]:
        """Decisions recorded for one project (run). Decisions never carry over between projects."""
        return [e for e in self.load() if e.get("run_id") == run_id]

    def clear_for(self, run_id: str) -> None:
        """Remove one project's decisions, keeping every other project's."""
        rest = [e for e in self.load() if e.get("run_id") != run_id]
        if rest:
            self.path.write_text(json.dumps(rest, indent=2))
        else:
            self.clear()


def preferences(entries: List[Dict]) -> Dict:
    weights = dict(WEIGHTS)
    notes: List[str] = []
    rej = Counter(r for e in entries if e["decision"] == "reject" for r in e["reasons"])
    for reason, comp in WEIGHT_FOR.items():
        n = min(rej.get(reason, 0), 3)
        if n:
            weights[comp] += 0.03 * n
            notes.append(f"'{REASONS[reason]}' flagged {rej[reason]}× → weight of {comp} +{0.03 * n:.2f}")
    tot = sum(weights.values())
    weights = {k: round(v / tot, 4) for k, v in weights.items()}

    def affinity(key: str) -> Dict[str, float]:
        c: Dict[str, List[int]] = {}
        for e in entries:
            v = 1 if e["decision"] == "approve" or "love_angle" in e["reasons"] else (-1 if e["decision"] == "reject" else 0)
            c.setdefault(e.get(key, ""), []).append(v)
        return {k: round(sum(v) / (len(v) + 2), 3) for k, v in c.items() if k}   # +2 = shrink toward 0 with few votes

    angle_aff, mode_aff = affinity("angle"), affinity("mode")
    for k, v in angle_aff.items():
        if abs(v) >= 0.2:
            notes.append(f"angle '{k}' affinity {v:+.2f} from approvals/rejections")
    strict = rej.get("spoiler", 0) >= 2
    if strict:
        notes.append(f"'Spoils too much' flagged {rej['spoiler']}× → spoiler mode tightened to conservative")
    return {"weights": weights, "angle_affinity": angle_aff, "mode_affinity": mode_aff, "strict_spoilers": strict,
            "decisions": {e["candidate_id"]: e["decision"] for e in entries}, "notes": notes, "n": len(entries)}


def apply(cands: List[PromoCandidate], prefs: Dict) -> None:
    w = prefs["weights"]
    for c in cands:
        s = c.scores
        s.overall = round(sum(getattr(s, k) * wt for k, wt in w.items()) - (0.02 if c.runtime < 25 or c.runtime > 50 else 0), 4)
        adj, notes = 0.0, []
        a = prefs["angle_affinity"].get(c.angle, 0.0)
        if a:
            adj += 0.08 * a
            notes.append(f"angle '{c.angle}' {0.08 * a:+.3f}")
        m = prefs["mode_affinity"].get(c.mode, 0.0)
        if m:
            adj += 0.04 * m
            notes.append(f"mode '{c.mode}' {0.04 * m:+.3f}")
        d = prefs["decisions"].get(c.candidate_id)
        if d == "reject":
            adj -= 0.5
            notes.append("rejected by editor")
        elif d == "approve":
            adj += 0.05
            notes.append("approved by editor")
        c.feedback_adjustment = round(adj, 4)
        c.feedback_notes = notes
