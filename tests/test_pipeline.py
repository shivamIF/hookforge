"""Timeline maths, validation, ranking, LLM plumbing (with a scripted fake provider)
and an end-to-end run on the unseen sample series."""
import json
from pathlib import Path

import pytest

from hookforge.config import ModelConfig, Settings
from hookforge.discover.candidates import resolve_proposal
from hookforge.evaluate.checks import validate
from hookforge.ingest.parser import parse_series
from hookforge.intel.beats import beat_map
from hookforge.intel.story import build_bible_rules
from hookforge.llm.base import LLMClient, Provider, ProviderError, extract_json
from hookforge.models import PromoCandidate, Segment
from hookforge.pipeline import load_run, run_pipeline, search_brief
from hookforge.timeline import EpisodeTimeline, runtime

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "the_night_nurse"


@pytest.fixture(scope="module")
def world():
    s = parse_series(SAMPLE)
    b = build_bible_rules(s)
    beats = beat_map(s.episodes, b.protagonist)
    tls = {e.number: EpisodeTimeline(e) for e in s.episodes}
    return s, b, beats, tls, s.event_index()


def settings(tmp_path, **model):
    st = Settings(model=ModelConfig(**model) if model else ModelConfig())
    st.runs_dir, st.cache_dir, st.feedback_file = tmp_path / "runs", tmp_path / "cache", tmp_path / "fb.json"
    return st


# ------------------------------------------------------------------ footage maths

def test_runtime_counts_footage_once(world):
    s, *_ = world
    a = Segment(episode=1, start=0, end=20, first_event_id="x", last_event_id="y")
    b = Segment(episode=1, start=10, end=30, first_event_id="x", last_event_id="y")
    c = Segment(episode=2, start=0, end=5, first_event_id="x", last_event_id="y")
    assert runtime([a, b]) == 30.0          # overlap is not double counted
    assert runtime([a, c]) == 25.0          # gaps between segments are not footage


def test_overlapping_descriptions_do_not_inflate(world):
    s, *_ = world
    ep = s.episode(1)
    naive = sum(e.end - e.start for e in ep.events if e.start < 30)
    seg = EpisodeTimeline(ep).make_segment(0, 30)
    assert seg.duration == 30.0 and naive > 30.0


def test_snapping_never_cuts_a_line(world):
    s, b, beats, tls, idx = world
    tl = tls[1]
    line = next(e for e in s.episode(1).events if e.kind == "dialogue" and e.end - e.start > 2)
    mid = (line.start + line.end) / 2
    assert not tl.is_safe_cut(mid)
    assert tl.snap_out(mid) >= line.end
    assert tl.snap_in_at(mid) <= line.start


# ------------------------------------------------------------------ validation

def test_validator_blocks_bad_cuts(world):
    s, b, beats, tls, idx = world
    ids = [e.event_id for e in s.episode(1).events]
    short = PromoCandidate(candidate_id="t1", mode="single", hook_event_id=ids[0],
                           segments=[Segment(episode=1, start=0, end=10, first_event_id=ids[0], last_event_id=ids[3])])
    validate(short, s, tls, idx)
    assert not short.valid and any(r.code == "duration" for r in short.risks)
    ghost = PromoCandidate(candidate_id="t2", mode="single", hook_event_id="E099-S01-B000",
                           segments=[Segment(episode=9, start=0, end=30, first_event_id="nope", last_event_id="nope")])
    validate(ghost, s, tls, idx)
    assert not ghost.valid and any(r.code == "grounding" for r in ghost.risks)
    late = [e for e in s.episode(1).events if e.kind == "dialogue" and e.start > 8][0]
    hook_late = PromoCandidate(candidate_id="t3", mode="single", hook_event_id=late.event_id,
                               segments=[Segment(episode=1, start=0, end=30, first_event_id=ids[0], last_event_id=ids[5])])
    validate(hook_late, s, tls, idx)
    assert any(r.code == "hook_timing" for r in hook_late.risks)


def test_llm_proposal_with_fake_ids_is_rejected(world):
    s, b, beats, tls, idx = world
    c, probs = resolve_proposal(s, tls, beats, b, idx, "single", [("E001-S09-B999", "E001-S01-B010")])
    assert c is None and "unknown event id" in probs[0]
    ids = [e.event_id for e in s.episode(1).events]
    c, probs = resolve_proposal(s, tls, beats, b, idx, "single", [(ids[0], ids[20])], hook_id="E777-S01-B001")
    assert c is not None and any("hook event" in p for p in probs)


# ------------------------------------------------------------------ LLM plumbing

class Scripted(Provider):
    name = "scripted"

    def __init__(self, cfg, replies):
        super().__init__(cfg)
        self.replies = list(replies)
        self.seen = []

    def complete(self, system, user, schema, schema_name):
        self.seen.append(user)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, {"input_tokens": 10, "output_tokens": 5}


def test_extract_json_tolerates_fences_and_prose():
    assert extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here: {"a": [1,2]} thanks') == {"a": [1, 2]}


def test_client_retries_repairs_and_caches(tmp_path):
    from hookforge.intel.llm_stages import BriefOut
    cfg = ModelConfig(provider="scripted", model="m", max_retries=3)
    p = Scripted(cfg, [ProviderError("429", retryable=True, wait=0.01), "not json at all",
                       '{"characters": [], "max_spoiler_level": 9}', '{"characters": ["Elena"], "max_spoiler_level": 2}'])
    cl = LLMClient(cfg, p, tmp_path / "cache", tmp_path / "raw")
    r = cl.structured("creative_brief", "sys", "user", BriefOut, item="b1")
    assert r.ok and r.parsed.characters == ["Elena"] and r.attempts == 4
    assert "REJECTED by the validator" in p.seen[-1]           # repair prompt was used
    r2 = cl.structured("creative_brief", "sys", "user", BriefOut, item="b1")
    assert r2.cached and r2.parsed.max_spoiler_level == 2      # served from cache, no new call
    raws = list((tmp_path / "raw" / "creative_brief").glob("*.json"))
    assert any("invalid" in f.name for f in raws)              # invalid raw outputs are kept, labelled


def test_client_gives_up_cleanly(tmp_path):
    from hookforge.intel.llm_stages import BriefOut
    cfg = ModelConfig(provider="scripted", model="m", max_retries=1)
    p = Scripted(cfg, [ProviderError("401 bad key"), "x"])
    cl = LLMClient(cfg, p, tmp_path / "c", tmp_path / "r")
    r = cl.structured("creative_brief", "s", "u", BriefOut)
    assert not r.ok and "401" in r.error and cl.failures == 1


# ------------------------------------------------------------------ end to end on unseen input

def test_end_to_end_rules_on_unseen_series(tmp_path):
    run = run_pipeline(SAMPLE, settings(tmp_path), run_name="t")
    assert run.manifest["status"] == "complete"
    assert run.rows, "no promos found"
    for c, f, _ in run.rows:
        assert 20 <= c.runtime <= 60
        assert c.hook_offset <= 3.0
        for sg in c.segments:
            tl = run.tls[sg.episode]
            assert tl.is_safe_cut(sg.start) and tl.is_safe_cut(sg.end)
            assert sg.first_event_id in run.idx and sg.last_event_id in run.idx
    q = json.loads((run.run_dir / "06_evaluation" / "quality_report.json").read_text())
    assert sum(q["hard_constraint_violations_in_final_list"].values()) == 0
    for f in ("manifest.json", "05_final/promos.md", "05_final/promos.csv", "05_final/slate.json", "01_parsed/parse_report.json"):
        assert (run.run_dir / f).exists()
    assert run.slate and run.plan[0]["slot"] == 1
    r2 = load_run(run.run_dir, run.settings)                   # reopen without re-running
    assert [c.candidate_id for c, _, _ in r2.rows] == [c.candidate_id for c, _, _ in run.rows]
    res = search_brief(run, "Elena defiance without spoilers")
    assert res["constraints"]["max_spoiler_level"] == 2 and "Elena" in res["constraints"]["characters"]


def test_misconfigured_model_falls_back_loudly(tmp_path):
    run = run_pipeline(SAMPLE, settings(tmp_path, provider="nonexistent", model="x"), run_name="bad")
    assert run.manifest["engine"] == "rules"
    assert any("provider unavailable" in e for e in run.manifest["errors"])


def test_llm_path_with_scripted_model(tmp_path, monkeypatch):
    """Full LLM path with a fake model: proves model output is grounded, merged and
    that hallucinated IDs are rejected — without any network call."""
    from hookforge.llm import providers
    s = parse_series(SAMPLE)
    ids = {n: [e.event_id for e in s.episode(n).events] for n in (1, 2, 3)}

    class Fake(Provider):
        name = "fake"

        def complete(self, system, user, schema, schema_name):
            if schema_name == "EpisodeAnalysisOut":
                n = int(user.split("EPISODE ")[1].split(" ")[0])
                e = ids[n]
                return json.dumps({"summary": f"ep {n}", "speakers": [{"label": "Dr. Hale", "character": "Victor Hale"}],
                                   "facts": [{"text": "Hale framed Elena", "status": "explicit", "event_ids": [e[2]]}],
                                   "reveals": [{"description": "Crane is founder", "level": "series_defining", "keywords": ["founder", "crane"], "event_ids": [e[3]]}] if n == 3 else [],
                                   "beats": [{"event_id": e[2], "types": ["accusation"], "hook": 9, "cliff": 3, "intensity": 8},
                                             {"event_id": "E999-S01-B001", "types": [], "hook": 9, "cliff": 9, "intensity": 9}],
                                   "promos": [{"title": "real", "mode": "single", "spans": [{"start_event_id": e[0], "end_event_id": e[25]}],
                                               "hook_event_id": e[1], "cliff_event_id": e[25], "angle": "betrayal", "why_it_works": "x"},
                                              {"title": "hallucinated", "mode": "single", "spans": [{"start_event_id": "E001-S07-B123", "end_event_id": e[5]}],
                                               "hook_event_id": e[1], "cliff_event_id": e[5]}]}), {}
            if schema_name == "SeriesOut":
                return json.dumps({"premise": "A fired nurse fights back.", "protagonist": "Nurse Elena Ruiz",
                                   "characters": [{"name": "Elena", "aliases": ["ELENA"], "role": "protagonist"}]}), {}
            if schema_name == "ZeroContextOut":
                return json.dumps({"can_identify_lead": True, "understands_situation": True, "understands_conflict": True,
                                   "understands_stakes": True, "relationships_clear": False, "ends_with_question": True,
                                   "verdict": "clear"}), {}
            if schema_name == "JudgeOut":
                return json.dumps({"hook_score": 8, "hook_reason": "r", "cliff_score": 7, "cliff_reason": "r", "emotion": 6,
                                   "why_it_works": "model line", "spoiler_level": 1, "integrity_issues": []}), {}
            raise AssertionError(schema_name)

    monkeypatch.setitem(providers.PROVIDERS, "fake", Fake)
    run = run_pipeline(SAMPLE, settings(tmp_path, provider="fake", model="fake-1", concurrency=2), run_name="fake")
    m = run.manifest
    assert m["engine"] == "fake:fake-1"
    assert m["stages"]["episode_analysis"]["ok"] == 3
    assert m["stages"]["beat_merge"]["unknown_ids"] == 3          # hallucinated beat ids counted, ignored
    props = m["llm_proposals"]
    assert any(p["title"] == "hallucinated" and not p["accepted"] for p in props)
    assert any(p["title"] == "real" and p["accepted"] for p in props)
    assert any(c.judged_by == "fake:fake-1" for c, _, _ in run.rows)
    assert (run.run_dir / "03_raw_model_responses" / "episode_analysis").exists()
    assert run.bible.premise == "A fired nurse fights back."
    assert run.bible.protagonist == "Elena"            # not the first word of the model's "Nurse Elena Ruiz"


def test_length_fix_never_duplicates_an_existing_cut(world):
    """Regression (blind eval item P009): a too-long model proposal was length-fixed into exactly
    the same cut as a rule clip, after identical-cut de-duplication had already run, so one clip
    took two ranking places. Sample case: hook E001-S01-B002 refits to the rule clip S01-0a9d9c."""
    from hookforge.discover.candidates import gen_cross, gen_multibeat, gen_single, repair_duration
    from hookforge.pipeline import cut_key, repair_invalid_proposals
    s, b, beats, tls, idx = world
    rules = gen_single(s, tls, beats, b)
    rules += gen_multibeat(s, tls, beats, b, rules) + gen_cross(s, tls, beats, b)
    prop, _ = resolve_proposal(s, tls, beats, b, idx, "single", [("E001-S01-B002", "E001-S02-B040")],
                               "E001-S01-B002", "", "too long", "w", "a", origin="llm:fake")
    cands = rules + [prop]
    for c in cands:
        validate(c, s, tls, idx)
    assert not prop.valid and {r.code for r in prop.risks if r.severity == "block"} == {"duration"}
    # precondition: the length fix on its own reproduces the duplicate (different ID, same cut)
    fx = repair_duration(prop, s, tls, beats, b, idx)
    existing = {cut_key(c): c.candidate_id for c in rules if c.valid}
    assert fx.candidate_id not in existing.values() and existing.get(cut_key(fx)) == "S01-0a9d9c"

    repaired, dropped = repair_invalid_proposals(cands, s, tls, beats, b, idx)
    assert dropped == [{"repaired_from": prop.candidate_id, "refit_id": fx.candidate_id, "same_cut_as": "S01-0a9d9c"}]
    keys = [cut_key(c) for c in cands + repaired if c.valid]
    assert len(keys) == len(set(keys))                           # every valid clip is a distinct cut


def test_length_fix_still_adds_new_cuts(world):
    """The duplicate guard must not block a refit that produces a genuinely new cut."""
    from hookforge.pipeline import cut_key, repair_invalid_proposals
    s, b, beats, tls, idx = world
    last = s.episode(1).events[-1].event_id
    prop, _ = resolve_proposal(s, tls, beats, b, idx, "single", [("E001-S01-B002", last)],
                               "E001-S01-B002", "", "too long", "w", "a", origin="llm:fake")
    validate(prop, s, tls, idx)
    repaired, dropped = repair_invalid_proposals([prop], s, tls, beats, b, idx)  # no rule clips to collide with
    assert dropped == [] and len(repaired) == 1 and repaired[0].valid
    assert repaired[0].candidate_id.startswith("LR") and "+repaired" in repaired[0].origin
