"""Run the scene-discovery pilot on a stored run (see hookforge/discovery_pilot.py).

Dry run (default): no model attached, nothing is sent anywhere; writes the pilot folder with prompt-size estimates.
    python scripts/pilot_discovery.py
Real pilot (makes model calls, at most --max-calls new ones; rerun the same command to resume):
    python scripts/pilot_discovery.py --execute

Outputs go to <runs_dir>/<name> (default private/runs/pilot-discovery-d1-e13-36-45). The source run is read-only.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hookforge.config import load_settings  # noqa: E402
from hookforge.discovery_pilot import run_pilot  # noqa: E402

DEFAULT_SOURCE = ROOT / "private" / "runs" / "20261120-152120-v2-improved-clean"

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", default=str(DEFAULT_SOURCE), help="stored run to add discovery clips to (read-only)")
    p.add_argument("--episodes", default="13,36,45")
    p.add_argument("--name", default="")
    p.add_argument("--execute", action="store_true", help="attach the configured model and make calls (default: dry run)")
    p.add_argument("--max-calls", type=int, default=40, help="cap on NEW model calls in this invocation (cache hits are free)")
    p.add_argument("--keep", type=int, default=6, help="discovery clips kept per episode")
    p.add_argument("--judge", type=int, default=6, help="discovery clips judged per episode (2 calls each)")
    p.add_argument("--max-units", type=int, default=8, help="story units requested per episode")
    a = p.parse_args()
    s = load_settings()
    runs = Path(s.runs_dir).resolve()
    if "private" not in runs.parts:
        sys.exit(f"Refusing to write pilot outputs outside a private/ folder: {runs}")
    rep = run_pilot(a.source, [int(x) for x in a.episodes.split(",")], a.name, s, execute=a.execute,
                    max_new_calls=a.max_calls, keep=a.keep, judge_per_episode=a.judge, max_units=a.max_units)
    print(json.dumps({"pilot_run": rep["pilot_run"], "status": rep["status"], "engine": rep["engine"],
                      "source_engine": rep["source_engine"], "source_run_unchanged": rep["source_run_unchanged"],
                      "llm": rep["llm"], "discovery_added": {n: e["build"].get("kept", 0) for n, e in rep["per_episode"].items()},
                      "estimated_discovery_input_tokens": rep["estimated_discovery_input_tokens"]},
                     indent=1))
    print(f"Report: {Path(s.runs_dir) / rep['pilot_run'] / 'pilot_report.md'}")
