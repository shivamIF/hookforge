"""Gemini-led scene discovery (pilot, prompt set "d1").

One model call per episode returns *story units* as event IDs only. Python (discover/scene_builder.py)
turns them into clips; the model never supplies times or durations.

The discovery prompt lives in its own frozen folder (prompts/discovery/<version>), separate from the
v1/v2 prompt sets, so adding it changes neither the v2 fingerprint nor any existing cache key.
Context comes from the stored story bible (episode summaries and per-episode reveals written by the
earlier episode analysis) — no analysis call is repeated.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from string import Template
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from ..ingest.parser import fmt_ts
from ..llm.base import LLMClient
from ..models import Series, StoryBible
from .llm_stages import event_line

DISCOVERY_PROMPTS = Path(__file__).resolve().parent.parent / "prompts" / "discovery"
DEFAULT_VERSION = "d1"


class StoryUnitOut(BaseModel):
    title: str = ""
    angle: str = ""
    hook_event_ids: List[str] = Field(default_factory=list)
    setup_event_id: str = ""
    turn_event_id: str = ""
    cliff_event_ids: List[str] = Field(default_factory=list)
    viewer_question: str = ""
    depends_on_earlier: str = ""


class SceneDiscoveryOut(BaseModel):
    units: List[StoryUnitOut] = Field(default_factory=list)


def discovery_prompt_dir(version: str = DEFAULT_VERSION) -> Path:
    return DISCOVERY_PROMPTS / version


def discovery_fingerprint(version: str = DEFAULT_VERSION) -> dict:
    d = discovery_prompt_dir(version)
    return {"prompt_set": f"discovery/{version}", "source": str(d),
            "sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in sorted(d.glob("*.md"))}}


def episode_context(series: Series, bible: StoryBible, n: int) -> Dict[str, str]:
    """Short context for episode n: this episode's summary and reveals, the two previous summaries and the
    speaker map. Only episode n and earlier are used (no later knowledge). Falls back to the writers'
    logline when no stored analysis exists for an episode."""
    ep = series.episode(n)

    def summary(k: int) -> str:
        s = bible.episode_summaries.get(k) or bible.episode_summaries.get(str(k))  # tolerate JSON string keys
        return s or (series.episode(k).logline if k in {e.number for e in series.episodes} else "")

    prev = [f"Ep {k}: {summary(k)}" for k in (n - 2, n - 1) if k >= 1 and summary(k)]
    reveals = [f"{r.reveal_type}: {r.description}" for r in bible.reveals
               if r.episode == n and r.reveal_id.startswith("R") and not r.reveal_id.startswith("RS")]
    labels = sorted({e.speaker_raw or e.speaker for e in ep.events if e.kind == "dialogue" and (e.speaker_raw or e.speaker)})
    speakers = []
    for lab in labels:
        name = series.speaker_aliases.get(lab) or series.speaker_aliases.get(lab.upper())
        speakers.append(f"{lab.upper()} = {name}" if name and name.upper() != lab.upper() else lab.upper())
    return {"previously": " ".join(prev) or "(this is the first episode)", "summary": summary(n) or ep.logline,
            "speakers": "; ".join(speakers) or "(none)", "reveals": " | ".join(reveals) or "(none recorded)"}


def render(series: Series, bible: StoryBible, n: int, max_units: int = 8, version: str = DEFAULT_VERSION) -> str:
    ep = series.episode(n)
    tpl = Template((discovery_prompt_dir(version) / "scene_discovery.md").read_text())
    return tpl.safe_substitute(title=series.title, episode=n, n_episodes=len(series.episodes), duration=fmt_ts(ep.duration),
                               events="\n".join(event_line(e) for e in ep.events), max_units=max_units,
                               **episode_context(series, bible, n))


def discover_scenes(client: LLMClient, series: Series, bible: StoryBible, episodes: List[int], system: str,
                    max_units: int = 8, version: str = DEFAULT_VERSION) -> Dict[int, Dict]:
    """One call per episode, sequential (so a call budget and an interruption stop cleanly).
    Returns {episode: {"ok", "units", "cached", "error", "usage"}}. Successful replies are cached on disk by
    LLMClient, so a rerun only calls the model for episodes that have no successful reply yet."""
    out: Dict[int, Dict] = {}
    for n in episodes:
        user = render(series, bible, n, max_units, version)
        r = client.structured(f"scene_discovery_{version}", system, user, SceneDiscoveryOut, item=f"ep{n:03d}")
        out[n] = {"ok": r.ok, "units": r.parsed.units if r.ok else [], "cached": r.cached, "error": r.error,
                  "usage": r.usage, "prompt_chars": len(user)}
    return out
