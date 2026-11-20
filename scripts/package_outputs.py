"""Copy finished runs, unedited, into private/submission/raw_outputs/ and zip them.
Files are copied byte-for-byte; a README explains the folders. The zip contains
Kuku's confidential content — share it only through the submission form.

    python scripts/package_outputs.py <run_dir> [<run_dir> ...]
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "private" / "submission" / "raw_outputs"

README = """HookForge raw outputs — CONFIDENTIAL (contains Kuku screenplay content)

Each folder is one complete, unedited run on the full 50-episode input pack.
  manifest.json            what ran: input hash, engine/model, prompt set, stage stats, errors, timing
  run.log                  processing log
  01_parsed/               parser output (series.json) and parse_report.json
  02_intelligence/         story_bible.json, beat_map.json
  03_raw_model_responses/  every model reply exactly as received, incl. invalid/failed ones (model runs only)
  04_candidates/           all candidates (valid + invalid) and rejected.json with reasons
  05_final/                ranked.json, slate.json (slate + posting plan), promos.md, promos.csv
  06_evaluation/           quality_report.json
Raw model responses (03) are the only 'raw model output'; 01/02/04/05/06 are produced by code from them.
"""

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for rd in map(Path, sys.argv[1:]):
        dst = OUT / rd.name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(rd, dst)
        print("copied", rd.name)
    (OUT / "README.txt").write_text(README)
    z = shutil.make_archive(str(OUT.parent / "hookforge_raw_outputs"), "zip", OUT)
    print("zip:", z)
