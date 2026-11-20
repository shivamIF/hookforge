"""Scene-discovery pilot: story units → clips, and the resumable pilot runner. Fake models only, sample series only."""
import json
from pathlib import Path

import pytest

from hookforge.config import ModelConfig, Settings
from hookforge.discover.scene_builder import build_clips
from hookforge.discovery_pilot import estimate_tokens, hash_tree, run_pilot
from hookforge.intel.discovery import StoryUnitOut, episode_context
from hookforge.intel.llm_stages import prompt, prompt_fingerprint
from hookforge.llm.base import Provider, ProviderError
from hookforge.models import Reveal
from hookforge.pipeline import cut_key, load_run, run_pipeline

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "the_night_nurse"


def _settings(tmp_path, **model):
    st = Settings(model=ModelConfig(**model) if model else ModelConfig())
    st.runs_dir, st.cache_dir, st.feedback_file = tmp_path / "runs", tmp_path / "cache", tmp_path / "fb.json"
    return st


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """A stored rules-only run of the sample series (the pilot's read-only source)."""
    tmp = tmp_path_factory.mktemp("src")
    run = run_pipeline(SAMPLE, _settings(tmp), run_name="source")
    return tmp, run


def good_unit(run, n, lo=25.0, hi=45.0, title="good"):
    """A unit whose hook→cliff span is comfortably inside 20–60 s once snapped."""
    tl = run.tls[n]
    for h in [e for e in tl.events if e.kind == "dialogue"]:
        for k in tl.events:
            if lo <= k.end - h.start <= hi:
                return StoryUnitOut(title=title, angle="betrayal", hook_event_ids=[h.event_id], turn_event_id=k.event_id,
                                    cliff_event_ids=[k.event_id], viewer_question="What happens next?")
    raise AssertionError("no span found")


def _build(run, n, units, existing=None):
    return build_clips(run.series, run.tls, run.beats, run.bible, run.idx, n, units, "discovery:fake:fake-1",
                       existing if existing is not None else {})


# ------------------------------------------------------------------ builder

def test_invalid_event_ids_are_rejected(source):
    _, run = source
    other = run.series.episode(2).events[5].event_id
    units = [StoryUnitOut(hook_event_ids=["E001-S99-B999"], cliff_event_ids=[run.series.episode(1).events[30].event_id]),
             StoryUnitOut(hook_event_ids=[run.series.episode(1).events[2].event_id], cliff_event_ids=[other])]
    kept, rep = _build(run, 1, units)
    reasons = " | ".join(x["reason"] for x in rep["rejected"])
    assert kept == [] and "unknown event id E001-S99-B999" in reasons and f"{other} (cliff) is from episode 2" in reasons


def test_reversed_span_is_rejected(source):
    _, run = source
    g = good_unit(run, 1)
    rev = StoryUnitOut(hook_event_ids=g.cliff_event_ids, cliff_event_ids=g.hook_event_ids)
    kept, rep = _build(run, 1, [rev])
    assert kept == [] and any("is not after opening" in x["reason"] for x in rep["rejected"])


def test_duration_and_cut_rules_are_enforced_by_code(source):
    _, run = source
    tl = run.tls[1]
    h = next(e for e in tl.events if e.kind == "dialogue")
    far = max(tl.events, key=lambda e: e.end)                                  # > 60 s after the hook
    near = next(e for e in tl.events if 1.0 < e.end - h.start < 10.0)         # < 20 s
    units = [StoryUnitOut(hook_event_ids=[h.event_id], cliff_event_ids=[far.event_id]),
             StoryUnitOut(hook_event_ids=[h.event_id], cliff_event_ids=[near.event_id]), good_unit(run, 1)]
    kept, rep = _build(run, 1, units)
    assert any("outside 20–60 s" in x["reason"] and x.get("runtime", 0) > 60 for x in rep["rejected"])
    assert any(x.get("too_short") for x in rep["rejected"])
    assert kept, "the good unit must produce a clip"
    for c in kept:
        assert c.valid and 20 <= c.runtime <= 60 and c.hook_offset <= 3.0
        assert all(tl.is_safe_cut(s.start) and tl.is_safe_cut(s.end) for s in c.segments)
        assert c.candidate_id.startswith(("DS", "DM")) and c.origin.startswith("discovery")


def test_duplicate_cuts_are_dropped(source):
    _, run = source
    unit = good_unit(run, 1)
    kept, _ = _build(run, 1, [unit, unit])                                     # same unit twice → one clip
    assert len({cut_key(c) for c in kept}) == len(kept) == 1
    kept2, rep = _build(run, 1, [unit], existing={cut_key(kept[0]): "S01-existing"})
    assert kept2 == [] and rep["duplicates_of_existing"][0]["same_cut_as"] == "S01-existing"


def test_context_uses_only_this_and_earlier_episodes(source):
    _, run = source
    b = run.bible.model_copy(deep=True)
    b.episode_summaries = {1: "SUM-ONE", 2: "SUM-TWO", 3: "SUM-THREE"}
    b.reveals = [Reveal(reveal_id="R002.1", description="REVEAL-TWO", episode=2, level="twist"),
                 Reveal(reveal_id="R003.1", description="REVEAL-THREE", episode=3, level="twist"),
                 Reveal(reveal_id="RS01", description="SERIES-LEVEL", episode=2, level="twist")]
    ctx = " ".join(episode_context(run.series, b, 2).values())
    assert "SUM-ONE" in ctx and "SUM-TWO" in ctx and "REVEAL-TWO" in ctx
    assert "SUM-THREE" not in ctx and "REVEAL-THREE" not in ctx and "SERIES-LEVEL" not in ctx


def test_discovery_prompt_is_outside_the_frozen_sets():
    for ps in ("v1", "v2"):
        assert "scene_discovery.md" not in prompt_fingerprint(ps)["sha256"]


# ------------------------------------------------------------------ pilot runner

class Fake(Provider):
    """Scripted model. Counts calls per schema; can fail the discovery call for chosen episodes."""
    name = "fake"

    def __init__(self, cfg, run, fail_eps=()):
        super().__init__(cfg)
        self.run, self.fail_eps, self.calls = run, set(fail_eps), {}

    def complete(self, system, user, schema, schema_name):
        self.calls[schema_name] = self.calls.get(schema_name, 0) + 1
        if schema_name == "SceneDiscoveryOut":
            n = int(user.split("EPISODE ")[1].split(" ")[0])
            if n in self.fail_eps:
                raise ProviderError("simulated outage", retryable=False)
            return json.dumps({"units": [good_unit(self.run, n).model_dump(),
                                         {"hook_event_ids": ["E099-S01-B001"], "cliff_event_ids": ["E099-S01-B002"]}]}), {}
        if schema_name == "ZeroContextOut":
            return json.dumps({"can_identify_lead": True, "understands_situation": True, "understands_conflict": True,
                               "understands_stakes": True, "relationships_clear": True, "ends_with_question": True,
                               "verdict": "clear"}), {"input_tokens": 10, "output_tokens": 5}
        if schema_name == "JudgeOut":
            return json.dumps({"hook_score": 8, "hook_reason": "r", "cliff_score": 8, "cliff_reason": "r", "emotion": 7,
                               "why_it_works": "w", "spoiler_level": 2, "integrity_issues": []}), {"input_tokens": 10, "output_tokens": 5}
        raise AssertionError(schema_name)


def test_pilot_resumes_without_repeating_successful_calls(source, tmp_path):
    src_tmp, run = source
    src = run.run_dir
    before = hash_tree(src)
    st = _settings(tmp_path, provider="fake", model="fake-1")
    cfg = st.model
    # 1st invocation: episode 3 discovery fails (simulated outage) → incomplete, nothing for ep 3
    f1 = Fake(cfg, run, fail_eps={3})
    rep1 = run_pilot(src, [1, 3], "pilot", st, execute=True, provider=f1)
    assert rep1["status"] == "incomplete" and rep1["per_episode"][3]["discovery_call"]["ok"] is False
    assert rep1["per_episode"][1]["build"]["kept"] >= 1 and f1.calls["SceneDiscoveryOut"] == 2
    j1 = f1.calls.get("JudgeOut", 0)
    # 2nd invocation: only episode 3's discovery and its new clips' judging reach the model
    f2 = Fake(cfg, run)
    rep2 = run_pilot(src, [1, 3], "pilot", st, execute=True, provider=f2)
    assert rep2["status"] == "complete" and f2.calls["SceneDiscoveryOut"] == 1
    assert f2.calls.get("JudgeOut", 0) == rep2["per_episode"][3]["build"]["kept"] and j1 == rep1["per_episode"][1]["build"]["kept"]
    # 3rd invocation: everything from cache, identical result
    f3 = Fake(cfg, run)
    rep3 = run_pilot(src, [1, 3], "pilot", st, execute=True, provider=f3)
    assert f3.calls == {} and rep3["llm"]["calls"] == 0 and rep3["llm"]["cache_hits"] > 0
    assert rep1["engine"] == rep3["engine"] == "fake:fake-1" and rep3["source_engine"] == "rules"
    # API-reported usage is kept apart from the estimate (fake replies report no usage for discovery → None)
    dc = rep2["per_episode"][3]["discovery_call"]
    assert dc["api_reported_usage"] is None and dc["estimated_input_tokens"] > 0
    assert [e["build"]["kept_ids"] for e in rep3["per_episode"].values()] == [e["build"]["kept_ids"] for e in rep2["per_episode"].values()]
    # source untouched, pilot folder is a loadable run with the discovery clips ranked among the rest
    assert hash_tree(src) == before and rep3["source_run_unchanged"]
    pr = load_run(st.runs_dir / "pilot", st)
    ids = {c.candidate_id for c, _, _ in pr.rows}
    assert all(i in ids for e in rep3["per_episode"].values() for i in e["build"]["kept_ids"])
    valid_keys = [cut_key(c) for c, _, _ in pr.rows]
    assert len(valid_keys) == len(set(valid_keys))
    assert any(r["reason"].startswith("unknown event id") for r in rep3["per_episode"][1]["build"]["rejected"])


def test_pilot_respects_call_budget(source, tmp_path):
    _, run = source
    st = _settings(tmp_path, provider="fake", model="fake-1")
    f = Fake(st.model, run)
    rep = run_pilot(run.run_dir, [1, 3], "budget", st, execute=True, provider=f, max_new_calls=1)
    assert sum(f.calls.values()) == 1 and rep["status"] == "incomplete"
    assert "budget" in rep["per_episode"][3]["discovery_call"]["error"]


def test_pilot_falls_back_without_a_model(source, tmp_path):
    _, run = source
    st = _settings(tmp_path)                                   # provider "none"
    for execute, status in ((False, "dry_run"), (True, "incomplete")):
        rep = run_pilot(run.run_dir, [1, 3], f"fallback-{execute}", st, execute=execute)
        assert rep["status"] == status and rep["llm"]["calls"] == 0
        assert all(e["build"].get("skipped") for e in rep["per_episode"].values())
        # engine label describes THIS pilot, never the source run's engine; the source engine is kept as provenance
        m = json.loads((st.runs_dir / f"fallback-{execute}" / "manifest.json").read_text())
        assert m["engine"] == rep["engine"] and m["engine"].startswith("rules (") and "fake" not in m["engine"]
        assert ("dry run" in m["engine"]) == (not execute)
        assert m["source_engine"] == json.loads((run.run_dir / "manifest.json").read_text())["engine"]
        # token figures: estimate includes the system prompt; no API usage is claimed when no call was made
        for e in rep["per_episode"].values():
            dc = e["discovery_call"]
            assert dc["system_chars"] == len(prompt("system", "v2")) > 0
            assert dc["estimated_input_tokens"] == estimate_tokens(dc["system_chars"], dc["prompt_chars"])
            assert dc["estimated_input_tokens"] > round(dc["prompt_chars"] * 0.33)
            assert dc["api_reported_usage"] is None
        md = (st.runs_dir / f"fallback-{execute}" / "pilot_report.md").read_text()
        assert "ESTIMATED input" in md and "API-reported: none (no call made)" in md
        assert "Engine used by this pilot: **rules (" in md
        pr = load_run(st.runs_dir / f"fallback-{execute}", st)
        assert [c.candidate_id for c, _, _ in pr.rows] == [c.candidate_id for c, _, _ in run.rows]   # rule results unchanged


def test_pilot_refuses_to_write_into_the_source(source):
    _, run = source
    st = _settings(run.run_dir.parent.parent)
    st.runs_dir = run.run_dir
    with pytest.raises(ValueError):
        run_pilot(run.run_dir, [1], "inside", st)


def test_pilot_uses_the_source_runs_model_unless_one_is_configured():
    """Regression: the first real pilot invocation fell back to rules because no model was configured in the
    environment, although the source run records the model that judged its clips."""
    from hookforge.discovery_pilot import pilot_model_config
    src = {"model": {"provider": "openai_compat", "model": "m-1", "base_url": "https://x", "api_key_env": "K", "rpm": 14,
                     "api_key_present": True}}
    cfg, how = pilot_model_config(ModelConfig(), src)
    assert how == "source run manifest" and (cfg.provider, cfg.model, cfg.base_url, cfg.api_key_env, cfg.rpm) == \
        ("openai_compat", "m-1", "https://x", "K", 14)
    explicit = ModelConfig(provider="anthropic", model="other")
    assert pilot_model_config(explicit, src) == (explicit, "configured")
    assert pilot_model_config(ModelConfig(), {"model": {"provider": "none"}})[1] == "configured (none)"
