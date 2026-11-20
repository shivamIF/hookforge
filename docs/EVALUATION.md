# Evaluation

> Public copy: numbers only. Clip-level examples (which quote Kuku's script) are in the private
> submission (`private/submission/`: solution PDF, raw outputs, blind annotation sheet).

## Original submission run (prompt set v1) — kept unchanged for comparison

| | Rule engine only | Gemini `gemini-3.5-flash-lite` (+ rules) |
|---|---|---|
| Episodes discovered / parsed / with errors | 50 / 50 / 0 | 50 / 50 / 0 |
| Events parsed | 3,727 | 3,727 |
| Parse notes | 96 camera gaps, 1 camera overlap (info) | same |
| Candidates / valid / rejected | 149 / 148 / 1 | 241 / 207 / 34 |
| Rejection reasons | hook drifted past 3 s (own generator) | duration (all 34 are model proposals: 9–189 s) |
| Model proposals resolved / repaired (labelled) | – | 58 of 60 resolved; 29 of 34 duration failures refitted |
| Candidates judged by model (blinded zero-context + editorial) | 0 | 60 |
| Hard-constraint violations in final list (runtime, hook > 3 s, cut inside a line, double-counted footage, unresolvable IDs) | **0** | **0** |
| Runtime (min / median / max) | 20.2 / 36.2 / 60.0 s | 20.0 / 39.0 / 60.0 s |
| Hook offset (median / max) | 0.0 / 3.0 s | 0.2 / 2.5 s |
| Zero-context verdict, top 25 | 24 clear, 1 partly | 20 clear, 5 partly |
| Spoiler level, top 25 | 8 twist, 6 premise, 10 escalation, 1 series-defining | 18 escalation, 7 premise |
| Mean pairwise similarity: plain top-8 → diversified slate | 0.141 → 0.067 | 0.113 → 0.025 |
| Distinct angles: top-8 → slate | 3 → 4 | 4 → 8 |
| Distinct episodes: top-8 → slate | 8 → 11 | 8 → 10 |
| Cost / time | 0.7 s, no cost | first uncached run 162 calls, 1 failed (503), 565k in / 115k out tokens, 16 min at 12 req/min (free tier); reruns use cache |

The two engines' top-25 lists share 0 identical cuts but 13 episodes: they find the same
dramatic regions and choose different in/out points.

## What is measured automatically
`06_evaluation/quality_report.json` in every run: parse issues, candidate funnel, rejection
reasons, an independent re-check of all hard constraints on the final list, runtime and hook
distributions, top-25 profiles, diversity, model usage, and automatic weak-spot warnings.

## Human evaluation (protocol ready, ratings pending)
`scripts/human_eval.py export` pooled the top-10 of both engines into **20 unique clips**,
shuffled, with scores and engine removed (`private/eval/sheet.csv`). For each clip, an editor
reads the exact source span and marks: hook works in 3 s (y/n), ends unresolved (y/n), clear to
a stranger (y/n), misleading (y/n), would post (1–5). `score` then reports Precision@3/5/10 per
engine (good = would-post ≥ 4) and agreement between the human's clarity call and the model's
zero-context verdict. **No ratings have been entered yet, so no precision figure is claimed.**
With one rater and 20 clips this is a sanity check, not a benchmark.

## Where it picks badly (observed on the final run)
1. **Visual hooks are read from camera text.** 10 of the top 25 open on a camera/action
   description rather than a line; how strong that is depends on footage HookForge cannot see.
2. **Same situation, different footage.** Two slate slots come from adjacent episodes with the
   same set-up and the same closing image; the similarity measure compares footage, episodes,
   angle and characters, not situations.
3. **Under-called spoiler.** A late-episode clip that only makes sense after the central identity
   reveal was rated "escalation" by the lite model.
4. **Premise read as twist (fixed).** The model's reveal registry labelled episode-1 events as
   twists, so the best premise promos were penalised and a mid-series scene was posted first.
   Fixed with a code policy: what the first 10% of episodes reveal is the premise.
5. **Generic explanations.** The lite model's "why it works" lines are often formulaic.
6. **Near-duplicates in the individual ranking** (5 of the top 25) — intended to be handled by the
   slate, which is why both views exist.

Full failure history with root causes and corrections: `FAILURE_LOG.md`.


---

## Quality cycle — improved run (prompt set v2), compared with the original

Runs: original `20261120-133614-gemini-final2` (v1) vs improved `20261120-152120-v2-improved-clean` (v2, run with an empty feedback file so editor feedback cannot affect the comparison).
Same input (`3c039fefeaff6cc0`), same model (`gemini-3.5-flash-lite`). Comparison file:
`private/eval/comparison_original_vs_v2.json` (recomputed by `scripts/compare_runs.py`).

| | Original (v1) | Improved (v2) |
|---|---|---|
| Valid candidates | 207 | 204 |
| Judged by the model (both judge calls) | 60 (29%) | 190 (93%) |
| Rule-only candidates | 147, **mixed into one ranking** | 14, **ranked in a separate tier below every judged promo** (first at rank 191); slate drawn only from judged promos |
| Why not 100% | judging was a top-60 shortlist by design | 22 judge calls hit the free-tier rate limit on the final run and on retry |
| Hard-constraint violations, recomputed (runtime, hook ≤ 3 s, cut inside a line, footage outside episode, unresolvable IDs, double-counted footage) | 0 | 0 |
| Runtime min / median / max | 20.0 / 39.0 / 60.0 s | 20.3 / 39.2 / 60.0 s |
| Hook offset median / max | 0.2 / 2.5 s | 0.2 / 2.5 s |
| Most similar pair inside the slate (situation measure) | **1.00** — same situation in adjacent episodes | **0.26** |
| Same-situation pair in the plain top 8 | — | yes (1.00, adjacent episodes): expected in the individual ranking, flagged as near-duplicate, kept out of the slate |
| Promos with a six-part explanation citing in-clip event IDs | 0 | 195 model-written + rule-built for the rest; top 25: 25/25 complete, 1 with a citation problem flagged |
| Explanations citing IDs outside the clip | not checked | 11 of 204 flagged and marked "(not in clip)" |
| Spoiler level raised by reveal-registry evidence | not available | 35 of 204 (2 of top 25) |
| Late-episode identity-dependent clip (the known under-call) | rated "escalation", in slate | rated "twist" with evidence: shows a reveal scene of its own episode and links two terms the script only links from an earlier identity reveal. Still in the **balanced** slate as the last slot with "hold until premise promos have run"; **excluded in conservative mode** |
| Zero-context verdict, top 25 | 20 clear, 5 partly | 23 clear, 2 partly |
| Spoiler level, top 25 | 18 escalation, 7 premise | 19 escalation, 4 premise, 2 twist |
| Distinct episodes / angles in slate | 10 / 8 | 8 / 7 |
| Top-25 overlap with original | — | 5 identical cuts, 13 shared episodes |
| Model calls / tokens | 162 calls (first uncached run) | 382 calls, 949k in / 208k out tokens (episode analysis was re-run under v2) |

### What changed in the code
1. **One rubric for every valid candidate** (v2): both judge calls run on all valid promos. A promo counts as
   model-judged only if *both* calls succeed; otherwise it is ranked in a separate, labelled rule-only tier.
2. **Situation-level duplicates:** TF-IDF over what happens in the clip (actions, objects, lines) with character
   names removed, combined with model situation tags (conflict type, emotion, outcome, physical action).
   Calibrated on the original run (known duplicate pair = raw 0.22, median pair = 0.03). Same-situation picks are
   excluded from the slate, not just penalised. Sharing characters alone does not make two promos similar.
3. **Spoiler evidence from the reveal registry:** reveals now carry a type (identity / relationship / scheme /
   other) and a major flag; the series synthesis must list every hidden identity and relationship. A promo's level
   is raised (never lowered) when it shows a qualifying reveal scene, shows ≥ 2 distinctive reveal keywords, or
   links two terms the script never links before a reveal. The model's own level is kept alongside.
4. **Explanations:** opening / context / escalation / ending / first-time viewer / main weakness, each with event
   IDs that are verified to be inside the clip.
5. **Reproducibility:** prompt sets are frozen folders (`prompts/v1`, `prompts/v2`); each run records prompt
   fingerprints, model, configuration, input ID, run ID and code fingerprint, and copies the prompts it used.
   The exact v1 text used by the original run is archived privately; replaying the original run with it made
   **0 model calls (171 cache hits)** and reproduced every original field of the ranking, slate and story bible.

### Found during the cycle (not hidden)
- One editor approval (made in the app at 15:04 during this session) was stored in `private/feedback.json` and
  applied to the first "final" improved run (+0.013 to every single-stretch promo via the mode-affinity rule). The
  comparison run was repeated with an empty feedback file: slate and all metrics above are identical; only scores
  shifted. The approval itself is left in place — it is the editor's data.
- The first v2 run crashed in new code (failure B8); the first complete v2 run over-applied spoiler evidence
  (153/204 raised, mostly common words) — the policy was tightened to 35/204 (failure B9).
- Episode analysis is not deterministic: re-running it under v2 produced different candidates, so the original
  and improved top 25 share only 5 identical cuts. Part of the ranking change is model variance, not the new logic.

### Still unresolved
- 14 promos (7%) are not model-judged because of free-tier rate limits.
- 30 judged promos came back without situation tags; for them duplicate detection uses text similarity only.
- Spoiler level depends on how the registry rates each reveal: the main identity reveal is split across several
  episode-level reveals rated "escalation"/"resolution", so identity-dependent clips reach "twist" (3), not
  "series-defining" (4). Balanced mode still admits them (last in the posting order); conservative mode does not.
- Visual hooks are still judged from camera text (12 of the top 25).
- No human ratings yet — see the new sheet below.

### Human evaluation sheet to use
`private/eval/sheet_v2.csv` (key `sheet_v2_key.json`): 16 blind, shuffled clips pooled from the top 10 of the
original and the improved run. Score with `python scripts/human_eval.py score private/eval/sheet_v2.csv`.
(`sheet.csv` from the first cycle compares the original run with the rules-only baseline; it is kept but superseded.)
