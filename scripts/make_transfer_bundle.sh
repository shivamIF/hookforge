#!/usr/bin/env bash
# Build a ZIP to move HookForge to another computer (e.g. a Windows laptop):
# the committed code plus your private/ workspace (runs, cache, feedback, study),
# leaving out API keys (.env*, model_keys.json) and macOS junk.
# Usage: scripts/make_transfer_bundle.sh [path/to/private] [output.zip]
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
private_dir="${1:-$here/private}"
out="${2:-$HOME/Desktop/hookforge-transfer.zip}"
stage="$(mktemp -d)"; trap 'rm -rf "$stage"' EXIT

git -C "$here" archive --format=tar --prefix=hookforge/ HEAD | tar -x -C "$stage"
if [ -d "$private_dir" ]; then
  rsync -a --exclude '.env*' --exclude 'model_keys.json' --exclude '.DS_Store' \
    "$private_dir/" "$stage/hookforge/private/"
else
  echo "No private folder at $private_dir - bundling code only."
fi
rm -f "$out"
(cd "$stage" && zip -qr "$out" hookforge)
echo "Wrote $out ($(du -h "$out" | cut -f1)). API keys were NOT included."
