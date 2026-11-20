"""Blind human evaluation of recommended promos.

1) export: pool the top-K of one or more runs (e.g. rule engine vs LLM), de-duplicate,
   shuffle, strip scores/engine, and write an annotation sheet + a private key file.
       python scripts/human_eval.py export private/runs/<A> private/runs/<B> --k 10
2) A human fills in the sheet (y/n per criterion, 1–5 'would post').
3) score: Precision@K per run + agreement between system verdicts and the human.
       python scripts/human_eval.py score private/eval/sheet.csv

Everything is written under private/eval/ because the sheet quotes screenplay lines.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "private" / "eval"
COLS = ["item", "segments", "runtime_s", "opening_line", "closing_line", "context_note",
        "hook_in_3s_works(y/n)", "ends_unresolved(y/n)", "clear_to_stranger(y/n)", "misleading(y/n)", "would_post(1-5)", "notes"]


def export(run_dirs, k: int, seed: int = 7, name: str = "sheet"):
    OUT.mkdir(parents=True, exist_ok=True)
    pool, key = {}, {}
    for rd in run_dirs:
        rd = Path(rd)
        ranked = json.loads((rd / "05_final" / "ranked.json").read_text())
        engine = json.loads((rd / "manifest.json").read_text())["engine"]
        for row in ranked[:k]:
            sig = "|".join(f"{s['episode']}:{s['start']}-{s['end']}" for s in row["segments"])
            pool.setdefault(sig, row)
            key.setdefault(sig, []).append({"run": rd.name, "engine": engine, "rank": row["rank"],
                                            "candidate_id": row["candidate_id"],
                                            "zero_context": row["zero_context"]["verdict"],
                                            "spoiler": row["spoiler"]["label"]})
    items = list(pool.items())
    random.Random(seed).shuffle(items)
    sheet, mapping = [], {}
    for i, (sig, row) in enumerate(items, 1):
        item = f"P{i:03d}"
        mapping[item] = {"segments": sig, "appears_in": key[sig]}
        sheet.append({"item": item,
                      "segments": " + ".join(f"Ep{s['episode']} {s['start_tc']}-{s['end_tc']}" for s in row["segments"]),
                      "runtime_s": row["runtime"], "opening_line": row["hook_text"], "closing_line": row["cliff_text"],
                      "context_note": "Watch/read the exact source span; judge as a stranger."})
    with open(OUT / f"{name}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in sheet:
            w.writerow(r)
    (OUT / f"{name}_key.json").write_text(json.dumps(mapping, indent=1))
    print(f"{len(sheet)} blind items → {OUT / (name + '.csv')} (key: {name}_key.json)")


def score(sheet_path: Path, good: int = 4):
    key = json.loads((sheet_path.parent / (sheet_path.stem + "_key.json")).read_text())
    rows = list(csv.DictReader(open(sheet_path)))
    filled = [r for r in rows if r["would_post(1-5)"].strip()]
    if not filled:
        print("Sheet has no ratings yet.")
        return
    by_run = {}
    agree = {"zero_context": [0, 0]}
    for r in filled:
        g = int(r["would_post(1-5)"]) >= good
        for ap in key[r["item"]]["appears_in"]:
            by_run.setdefault((ap["run"], ap["engine"]), []).append((ap["rank"], g))
            human_clear = r["clear_to_stranger(y/n)"].strip().lower().startswith("y")
            sys_clear = ap["zero_context"] == "clear"
            agree["zero_context"][0] += int(human_clear == sys_clear)
            agree["zero_context"][1] += 1
    out = {}
    for (run, eng), v in by_run.items():
        v.sort()
        res = {}
        for K in (3, 5, 10):
            top = [g for rank, g in v if rank <= K]
            if top:
                res[f"P@{K}"] = round(sum(top) / len(top), 3)
                res[f"n@{K}"] = len(top)
        out[f"{run} ({eng})"] = res
    out["zero_context_agreement"] = round(agree["zero_context"][0] / max(1, agree["zero_context"][1]), 3)
    out["rated_items"] = len(filled)
    (sheet_path.parent / (sheet_path.stem + "_results.json")).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export"); e.add_argument("runs", nargs="+"); e.add_argument("--k", type=int, default=10); e.add_argument("--name", default="sheet")
    s = sub.add_parser("score"); s.add_argument("sheet"); s.add_argument("--good", type=int, default=4)
    a = p.parse_args()
    export(a.runs, a.k, name=a.name) if a.cmd == "export" else score(Path(a.sheet), a.good)
