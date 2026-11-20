# Interview prep — how each part works, and its limits

**Source events.** `ingest/parser.py` is a line-state machine over the Kuku format: headers
(case-insensitive), `SCENE nn`, block labels `**CAMERA:**` / `**ACTION:**` / `**SOUND FX:**` /
`**SPEAKER (delivery):**`, one `Start: (MM:SS.cc) | End: (…)` line, then text. Events are sorted
by time and given IDs `E{ep}-S{scene}-B{index}`; same input → same IDs (input hash in the
manifest). Defects (missing/zero-length timestamps, missing episodes, empty files, out-of-scene
events, scene gaps, camera gaps) become typed `ParseIssue`s, never silent drops.

**Story bible.** Rules give speakers, line counts, arcs (runs of episodes dominated by one
supporting character) and a reveal registry from the writers' loglines. With a model, each episode
is analysed with *only earlier loglines* as context (no future leakage, parallelisable), producing
aliases, facts (explicit/inferred/uncertain + event IDs), reveals with levels and keywords, beat
scores and promo proposals; one synthesis call merges characters/arcs/reveal tiers.

**Candidate construction.** (1) single: anchors = top hook beats; in-point = nearest shot start ≤
2.5 s before the hook that doesn't cut a line; out-points = events with cliff value, snapped to line
and shot ends; best window per anchor; NMS per episode. (2) cold open: a ≤7 s flash-forward line +
the build-up that ends before it. (3) trailer: hook moment from early in an arc, escalation from the
middle, closer with best cliff value later, in story order. Model proposals arrive as event-ID spans
and go through the same snapping.

**Timestamps verified.** Model output can't carry times. `validate()` re-checks every candidate
against parsed data: episode exists, boundaries inside the episode, boundary IDs resolve, no cut
inside a dialogue line, segments ≥1.5 s, no overlap, runtime 20–60 s, hook ≤3 s, hook/cliff inside
the promo. The quality report re-checks the final list independently (all zero on both runs).

**Duration.** Union of segment intervals per episode. Overlapping camera/action/dialogue
descriptions are the same footage; gaps between segments are not footage.

**Hooks/cliffs judged.** Rules: lexical/structural signals per channel (stakes words, delivery
intensity, threats, accusations, reveals, questions; violence/entrance/reveal images; close-ups; hard
or ominous SFX; writer-marked cliffhangers; last 12% of an episode). Window hook = best dialogue +
visual event starting ≤3 s; cliff = best cliff value in the last 7 s, minus resolution cues. Model:
0–10 hook/cliff with reasons; blended 40/60.

**Cross-episode validation.** Story order enforced in generation; integrity rules flag reaction shots
right after a cross-episode cut (false causality), off-screen voices after a cut, long spans; the model
judge lists misleading implications with severity and IDs, separating deliberate rearrangement.

**Spoilers.** Reveal registry says *when the audience learns what*. A promo's level = max of
positional level and registered twists whose keywords appear in it (rules), or the judge's 0–4
level with notes and an earlier alternative (model). Modes penalise levels differently.

**Ranking.** Quality = 0.25 hook + 0.25 cliff + 0.20 clarity + 0.15 emotion + 0.08 escalation +
0.07 visual (the three defining properties = 70%). Final = quality − spoiler penalty (mode) −
integrity penalties − confusing penalty ± feedback. Every adjustment is shown.

**Diversity.** Similarity = footage overlap, shared episodes, angle, characters, arc, same hook.
Slate = MMR (λ 0.35) among candidates within 0.12 of the best, so diversity never admits a weak
promo. Posting plan orders the slate by spoiler level then score.

**Model replacement.** `config.py` (env / toml / UI) → `llm/providers.py` (`anthropic` via SDK,
`openai_compat` via HTTP; add a class to add a backend) → `LLMClient` (schema validation, repair
prompt, retries with backoff, RPM limiter, cache keyed by provider+model+prompt set, raw logging).
Structured output auto-degrades json_schema → json_object/prompt when a host lacks it.

**Failures measured.** Parse issues, rejected candidates with reasons, model-proposal grounding log,
unknown-ID counts from the beat merge, judge coverage, hard-constraint re-check, automatic weak-spot
warnings, plus the blind human sheet (`scripts/human_eval.py`) for Precision@K.

**Scale.** Rules: ~1 s per 50-episode show. Model: ~1 call/episode + 1 synthesis + 2 per judged
candidate (≈130 calls/show), cached by content hash; a weekly slate of shows is a batch job. Costs
scale linearly with episodes; the judge shortlist caps the expensive part.

**What it cannot know.** Actual footage (performances, timing drift from the script, visual quality),
audio/music, audience response, platform policy. Visual-hook scores are screenplay estimates. The
zero-context test is a model's simulation of a stranger, not viewer research.
