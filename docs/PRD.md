# HookForge — Product & Technical Decision Summary

> Confidentiality: character names and labels from Kuku's script are replaced with placeholders (Ana, Mara, Owen…) in this public copy. The unredacted version is in the private submission.

*Story-aware promo finder for microdrama screenplays (Kuku Problem 1).*

## 1. What the source data actually is (verified, not assumed)

| Fact | Evidence |
|---|---|
| 50 `.txt` files, one per episode, `episode-NNN-Episode <id>.txt` | `unzip -l`, file count = 50 |
| Header: `EPISODE NUMBER`, `EPISODE LOGLINE`, `CONTINUITY NOTES` | present in 50/50 |
| 1–8 scenes per episode, each with heading + `Scene start/end` | 98 scenes total |
| Four block types: `**CAMERA:**`, `**ACTION:**`, `**SOUND FX:**`, `**SPEAKER (Delivery):**` | 1754 / 372 / 114 / ~1490 blocks |
| Every block has `Start: (MM:SS.cc) \| End: (MM:SS.cc)` | 3727/3727 match one format |
| Timestamps are **episode-relative and continuous** across scenes (scene 2 starts where scene 1 ends) | ep 18, 39, 6 |
| CAMERA blocks **tile the timeline** (consecutive shots); ACTION / dialogue / SFX **overlap** them and each other | ep 1 |
| Episodes run 1:10–3:20 | scene ends |
| Variants: ep 6 uses UPPER-CASE `SCENE HEADING:` / `SCENE START:`; SFX sometimes in `[brackets]`; `(O.S.)` / `(V.O.)` speakers | grep |
| Same character under several labels: a titled name and its short form, a descriptive label later revealed as a named character, a role label with and without an adjective | label census |
| Writers mark designed cliffhangers in stage directions (a rising sound cue, an explicit cut to black) | ep 1 last blocks |

**Consequence for duration maths:** footage = an interval on one episode's timeline. A promo's runtime is the sum of its (merged) segment intervals — never the sum of event durations, which would double-count the overlapping camera/action/dialogue descriptions.

## 2. Critique of the proposed concept

Kept (they solve real editor problems): evidence-grounded event IDs, hook/cliff/standalone scoring, zero-context test, spoiler control, integrity check for multi-segment cuts, portfolio vs individual ranking, cut-point alternatives, feedback.

Changed:
- **Temporal Story Bible without leakage, cheaply.** Instead of a sequential, expensive “what everyone knows” simulation, each episode is analysed with *story-so-far = loglines of earlier episodes only*. That gives a temporal knowledge boundary for free, lets episodes run in parallel, and makes “first episode where X is revealed” a queryable fact used by the spoiler check.
- **Character-level knowledge-state tracking is cut** to a reveal registry (what the *audience* learns, and when). Per-character epistemics are expensive to extract reliably and add little to promo selection; the integrity checker instead asks the model, per multi-segment candidate, whether the cut implies false causality/knowledge.
- **A deterministic engine is a first-class citizen, not a stub.** Every LLM stage has a transparent rule-based fallback. This (a) keeps the tool runnable with zero API keys (free-tier requirement), (b) gives a baseline to measure the LLM against, (c) means a model outage degrades quality instead of breaking the run. Every output is labelled with the engine that produced it.
- **Added: posting plan.** “Which would you post first?” is answered as a sequence (premise → escalation → twist), not just a sort, because a promo that spoils ep 40 should not run before the premise has been sold.
- **Added: writer-intent signal.** Episode endings are designed cliffhangers; the screenplay labels them. We use that as a strong prior for cut-out points.
- **Not built:** video editing, multi-agent framework, vector DB, fine-tuning, performance prediction (no audience data exists — listed as future work only).

## 3. Product definition

**User:** promo editor / growth marketer at Kuku who today watches every episode to pick clips.
**Job:** “Give me a short, defensible list of clips — exact in/out points — that will stop a scroll, make sense to a stranger and leave them needing episode N+1; tell me which to post first and what could go wrong.”

**Workflow:** load screenplay pack (zip or folder) → run discovery → review ranked list / recommended slate → open dossier (segments, timecodes, hook, cliffhanger, evidence, scores, risks) → compare cut variants → approve / reject with reasons → export.

**Core:** parser + validator; beat map; candidate builder (single-stretch, multi-beat same-episode, cross-episode trailer); scorer; zero-context / spoiler / integrity checks; cut-point lab; individual ranking + diversified slate + posting order; creative-brief search; feedback-weighted re-ranking; JSON/CSV/Markdown export; run logs.

**Non-goals:** rendering video, music, overlays, predicting CTR, publishing.

## 4. Assumptions (brief is silent)
1. Screenplay timestamps match the final cut closely enough to use as edit points (no footage available). Edit points are snapped to shot boundaries and never cut inside a dialogue line.
2. “Hook within 3 s” = a hook-bearing event (line, action, reveal) *begins* within the first 3.0 s of the assembled promo.
3. Gaps between non-contiguous segments are not footage; transitions are hard cuts of zero length.
4. Target platform is vertical short-form (TikTok/Reels/Shorts); 25–45 s is the sweet spot, 20–60 s is the hard limit.
5. Promos should, by default, avoid the series' central identity reveal (balanced spoiler mode); editors can relax this.
6. The protagonist is the most frequent speaker; the show's premise lives in the first ~10% of episodes.
7. Scores are editorial estimates from text, not audience predictions.

## 5. Acceptance criteria
- 50/50 episodes parsed; parse problems surfaced, not hidden.
- Every recommended promo: 20 ≤ runtime ≤ 60 s, hook starts ≤ 3 s, all segment boundaries resolve to real source events, no segment overlaps.
- Each promo has hook, cliffhanger, why-it-works line, zero-context verdict, spoiler level, integrity flags, evidence.
- Individual ranking and diversified slate both produced; redundancy explained.
- Model swappable via config only; runs with no key (rule engine) or any Anthropic / OpenAI-compatible endpoint.
- Re-runs on a new screenplay pack (tested on an original synthetic series).
- Confidential content never enters git or the public demo.
