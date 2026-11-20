"""Adversarial comparison of two runs (original vs improved). Prints JSON; writes nothing
unless --out is given. Everything is recomputed from each run's own files.

    python scripts/compare_runs.py <original_run> <improved_run> [--out file.json]
"""
import argparse
import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import itertools
import json
from pathlib import Path

from hookforge.config import load_settings
from hookforge.evaluate.evidence import situation_similarity, situation_vectors
from hookforge.pipeline import load_run
from hookforge.timeline import runtime


def hard_checks(r):
    bad = []
    for c, _, _ in r.rows:
        rt = runtime(c.segments)
        if not 20 <= rt <= 60:
            bad.append((c.candidate_id, f"runtime {rt}"))
        if c.hook_offset > 3.0:
            bad.append((c.candidate_id, f"hook at {c.hook_offset}"))
        if abs(sum(s.duration for s in c.segments) - rt) > 0.05:
            bad.append((c.candidate_id, "overlapping footage"))
        for s in c.segments:
            tl = r.tls[s.episode]
            if not (0 <= s.start < s.end <= tl.ep.duration + 0.01):
                bad.append((c.candidate_id, "segment outside episode"))
            if not tl.is_safe_cut(s.start) or not tl.is_safe_cut(s.end):
                bad.append((c.candidate_id, "cut inside a line"))
            for eid in (s.first_event_id, s.last_event_id):
                if eid not in r.idx or r.idx[eid].episode != s.episode:
                    bad.append((c.candidate_id, f"unresolvable {eid}"))
        if c.hook_event_id not in r.idx:
            bad.append((c.candidate_id, "hook id missing"))
    return bad


def slate_situations(r, sem):
    ids = [x["candidate_id"] for x in r.slate]
    cs = [r.cand(i) for i in ids]
    pairs = []
    for a, b in itertools.combinations(cs, 2):
        v, why = situation_similarity(a, b, sem)
        pairs.append({"a": a.candidate_id, "b": b.candidate_id, "eps": [a.episodes, b.episodes], "situation_sim": v, "why": why})
    pairs.sort(key=lambda p: -p["situation_sim"])
    return pairs[:5]


def describe(r, n=8):
    out = []
    for i, x in enumerate(r.plan[:n], 1):
        c = r.cand(x["candidate_id"])
        out.append({"slot": i, "id": c.candidate_id, "episodes": c.episodes, "runtime": c.runtime, "hook_at": c.hook_offset,
                    "spoiler": c.spoiler.label, "model_spoiler": c.spoiler.model_level, "judged_by": c.judged_by,
                    "situation": c.situation.get("summary", ""), "title": c.title})
    return out


def main(a_dir, b_dir):
    s = load_settings()
    A, B = load_run(Path(a_dir), s), load_run(Path(b_dir), load_settings())
    # judge both slates with the SAME situation measure (built over the union of both runs' valid candidates)
    sem_a = situation_vectors([c for c, _, _ in A.rows], A.tls, A.bible)
    sem_b = B.sem or situation_vectors([c for c, _, _ in B.rows], B.tls, B.bible)
    ep45 = {}
    for name, r in (("original", A), ("improved", B)):
        rows = [(i + 1, c) for i, (c, _, _) in enumerate(r.rows) if 45 in c.episodes]
        ep45[name] = [{"rank": i, "id": c.candidate_id, "spoiler": c.spoiler.label, "level": c.spoiler.level,
                       "model_level": c.spoiler.model_level, "evidence": c.spoiler.evidence[:2],
                       "in_slate": c.candidate_id in {x['candidate_id'] for x in r.slate}} for i, c in rows[:6]]
    top_a = [c.candidate_id for c, _, _ in A.rows[:25]]
    top_b = [c.candidate_id for c, _, _ in B.rows[:25]]
    return {
        "runs": {"original": A.run_id, "improved": B.run_id},
        "valid": {"original": len(A.rows), "improved": len(B.rows)},
        "judged_valid": {"original": sum(c.judged_by != "rules" for c, _, _ in A.rows),
                         "improved": sum(c.judged_by != "rules" for c, _, _ in B.rows)},
        "hard_constraint_failures": {"original": hard_checks(A), "improved": hard_checks(B)},
        "slate": {"original": describe(A), "improved": describe(B)},
        "slate_most_similar_pairs": {"original": slate_situations(A, sem_a), "improved": slate_situations(B, sem_b)},
        "episode_45": ep45,
        "top25_overlap_ids": len(set(top_a) & set(top_b)),
        "top25_overlap_episodes": len({e for i in top_a for e in A.cand(i).episodes} & {e for i in top_b for e in B.cand(i).episodes}),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("original"); p.add_argument("improved"); p.add_argument("--out")
    a = p.parse_args()
    res = main(a.original, a.improved)
    txt = json.dumps(res, indent=1, default=str)
    if a.out:
        Path(a.out).write_text(txt)
    print(txt)
