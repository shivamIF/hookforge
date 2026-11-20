"""Tests for the quality cycle (prompt set v2): tiered ranking, situation-level duplicates,
verified explanations and reveal-registry spoiler evidence. Sample series only."""
from pathlib import Path

import pytest

from hookforge.discover.candidates import gen_single
from hookforge.evaluate.checks import validate
from hookforge.evaluate.evidence import (clip_events, reveal_vocabulary, situation_similarity, situation_vectors,
                                         spoiler_evidence, verify_explanation)
from hookforge.ingest.parser import parse_series
from hookforge.intel.beats import beat_map
from hookforge.intel.llm_stages import ExplanationOut
from hookforge.intel.story import build_bible_rules
from hookforge.models import PromoCandidate, Reveal, Scores, Segment
from hookforge.rank import portfolio, rank
from hookforge.timeline import EpisodeTimeline

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "the_night_nurse"


@pytest.fixture(scope="module")
def world():
    s = parse_series(SAMPLE)
    b = build_bible_rules(s)
    beats = beat_map(s.episodes, b.protagonist)
    tls = {e.number: EpisodeTimeline(e) for e in s.episodes}
    cands = gen_single(s, tls, beats, b)
    for c in cands:
        validate(c, s, tls, s.event_index())
    return s, b, beats, tls, cands


def _cand(cid, judged, overall):
    c = PromoCandidate(candidate_id=cid, mode="single", runtime=30,
                       segments=[Segment(episode=1, start=0, end=30, first_event_id="a", last_event_id="b")])
    c.scores = Scores(overall=overall)
    c.judged_by = "model:x" if judged else "rules"
    return c


def test_unjudged_never_outrank_judged():
    rows = rank([_cand("rules_high", False, 0.95), _cand("judged_low", True, 0.40)])
    assert [r[0].candidate_id for r in rows] == ["judged_low", "rules_high"]
    assert any("rule-only tier" in n for n in rows[1][2])
    legacy = rank([_cand("rules_high", False, 0.95), _cand("judged_low", True, 0.40)], tiered=False)
    assert legacy[0][0].candidate_id == "rules_high"            # v1 replay keeps the original ordering


def test_same_situation_flagged_but_same_character_is_not(world):
    s, b, beats, tls, cands = world
    a = PromoCandidate(candidate_id="A", mode="single", runtime=30, segments=[], situation={
        "summary": "captor threatens bound prisoner with burning weapon", "conflict_type": "torture",
        "emotional_situation": "defiance", "outcome": "threat_pending", "physical_action": "hot iron"})
    a2 = a.model_copy(deep=True, update={"candidate_id": "A2"})
    c = PromoCandidate(candidate_id="C", mode="single", runtime=30, segments=[], situation={
        "summary": "couple shares a tender moment by the fire", "conflict_type": "romance",
        "emotional_situation": "tenderness", "outcome": "decision_pending", "physical_action": "embrace"})
    vecs = {"A": {"burning": 0.8, "weapon": 0.6}, "A2": {"burning": 0.7, "weapon": 0.7},
            "C": {"tender": 0.8, "fire": 0.6}}
    assert situation_similarity(a, a2, vecs)[0] >= 0.55
    assert situation_similarity(a, c, vecs)[0] < 0.3
    # character names are removed from situation vectors: same people, different situation -> low
    v = situation_vectors(cands, tls, b)
    assert all(not any(n.lower() in w for w in vv for n in ("elena", "hale", "crane")) for vv in v.values())


def test_slate_excludes_situation_duplicates():
    x = _cand("X", True, 0.9); y = _cand("Y", True, 0.89); z = _cand("Z", True, 0.8)
    y.segments = [Segment(episode=2, start=0, end=30, first_event_id="a", last_event_id="b")]
    z.segments = [Segment(episode=3, start=0, end=30, first_event_id="a", last_event_id="b")]
    for c, sit in ((x, "torture"), (y, "torture"), (z, "romance")):
        c.situation = {"summary": sit, "conflict_type": sit, "emotional_situation": "fear", "outcome": "threat_pending",
                       "physical_action": "iron" if sit == "torture" else "kiss"}
    vecs = {"X": {"iron": 1.0}, "Y": {"iron": 1.0}, "Z": {"kiss": 1.0}}
    rows = rank([x, y, z])
    picked = [p["candidate_id"] for p in portfolio(rows, sem=vecs)]
    assert picked == ["X", "Z"]                                  # Y is the same situation as X in another episode


def test_explanation_ids_must_be_inside_clip(world):
    s, b, beats, tls, cands = world
    c = cands[0]
    inside = [e.event_id for _, e in clip_events(c, tls)]
    ex = ExplanationOut(opening=f"line {inside[0]}", context="none", escalation=f"{inside[1]} then E003-S01-B040",
                        ending=f"cut on {inside[-1]}", first_time_viewer="ok", main_weakness="x",
                        evidence_ids=[inside[0], "E099-S01-B001"])
    problems = verify_explanation(c, ex, tls)
    assert any("not in this clip" in p for p in problems)
    assert "E099-S01-B001" not in c.explanation_ids and inside[0] in c.explanation_ids
    assert "(not in clip)" in c.explanation["escalation"]


def test_registry_evidence_raises_spoiler(world):
    s, b, beats, tls, cands = world
    b = b.model_copy(deep=True)
    reveal_ev = next(e for e in s.episode(3).events if "never died" in e.text.lower())
    b.reveals = [Reveal(reveal_id="R3", description="Mr. Crane is the presumed-dead founder Harold Crane", episode=3,
                        level="series_defining", keywords=["founder", "harold", "crane"], reveal_type="identity",
                        major=True, event_ids=[reveal_ev.event_id])]
    tl = tls[3]
    c = PromoCandidate(candidate_id="T", mode="single", runtime=30, segments=[tl.make_segment(10.0, 40.0)])
    c.spoiler.level, c.spoiler.label = 2, "escalation"
    vocab = reveal_vocabulary(s, b, premise_eps=1)
    spoiler_evidence(c, s, b, tls, vocab, premise_eps=1)
    assert c.spoiler.level == 4 and c.spoiler.model_level == 2 and c.spoiler.evidence
    early = PromoCandidate(candidate_id="E", mode="single", runtime=30, segments=[tls[1].make_segment(0.0, 30.0)])
    early.spoiler.level = 1
    spoiler_evidence(early, s, b, tls, vocab, premise_eps=1)
    assert early.spoiler.level == 1                              # episode 1 cannot spoil an episode-3 reveal


def test_rule_explanation_handles_simultaneous_events(world):
    """Regression: the first full v2 run crashed sorting (time, Event) pairs with equal times."""
    from hookforge.evaluate.evidence import rule_explanation
    s, b, beats, tls, cands = world
    for c in cands:
        rule_explanation(c, tls, beats)                         # camera + dialogue often start together
        assert c.explanation.get("opening") and c.explanation.get("ending")
        assert set(c.explanation_ids) <= {e.event_id for _, e in clip_events(c, tls)}
