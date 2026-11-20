"""Command line: `python -m hookforge.cli run <zip|folder> [--provider ... --model ...]`."""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import load_settings
from .pipeline import run_pipeline


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hookforge", description="Find promo clips in microdrama screenplays.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="Run discovery on a screenplay zip or folder")
    r.add_argument("source")
    r.add_argument("--provider", help="none | anthropic | openai_compat")
    r.add_argument("--model")
    r.add_argument("--base-url")
    r.add_argument("--spoiler-mode", choices=["conservative", "balanced", "aggressive"])
    r.add_argument("--max-judge", type=int)
    r.add_argument("--name", default="", help="suffix for the run folder")
    r.add_argument("--title")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    s = load_settings({"model.provider": args.provider, "model.model": args.model, "model.base_url": args.base_url,
                       "spoiler_mode": args.spoiler_mode, "max_judge": args.max_judge})
    run = run_pipeline(args.source, s, run_name=args.name, title=args.title,
                       progress=lambda m, f: print(f"[{f * 100:5.1f}%] {m}", file=sys.stderr))
    m = run.manifest
    print(json.dumps({"run_dir": str(run.run_dir), "engine": m["engine"], "counts": m["counts"], "llm": m["llm"],
                      "errors": m["errors"], "seconds": m["seconds"]}, indent=2))
    print("\nTop 5:")
    for i, (c, f, _) in enumerate(run.rows[:5], 1):
        segs = ", ".join(f"ep{s.episode} {s.start:.1f}-{s.end:.1f}s" for s in c.segments)
        print(f" {i}. [{f:.3f}] {c.title} ({c.runtime:.1f}s) {segs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
