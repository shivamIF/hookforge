# HookForge — story-aware promo finder for microdramas

HookForge reads a microdrama screenplay pack and recommends **promo clips**: exact
source segments (episode, in-point, out-point, in order) that open on a hook within
3 seconds, end on an unresolved cliffhanger, and make sense to someone who has never
seen the show. It ranks them, builds a non-repetitive slate with a posting order, and
shows why each recommendation works and what could go wrong (spoilers, misleading
joins, missing context).

It is an editor's assistant: it recommends and explains; the editor decides.

> Built for the Kuku AI Generalist assignment, Problem 1 ("Find the Promos").
> The Kuku input pack is confidential and is **not** in this repository.

---

## Running modes

HookForge has two modes. Same code; the mode is chosen when the server starts.

| | **Private workspace** (default) | **Public demo** (`HOOKFORGE_PUBLIC_DEMO=1`) |
|---|---|---|
| Who can reach it | This computer only — or, on a server, only people who sign in with `HOOKFORGE_ACCESS_CODE` | Anyone with the link |
| Upload a ZIP/TXT pack, run analysis | ✅ | ❌ (403) |
| Open saved projects | ✅ | ❌ — stored runs are never listed or opened |
| Editor decisions, spoiler re-rank, brief search | ✅ | ❌ (403) — read-only |
| Model & API settings, API keys | ✅ | ❌ (403); always rules only |
| What's shown | Your projects | Only the bundled fictional sample, "The Night Nurse" |

The public restrictions are enforced by the server on every endpoint, not just hidden in the UI.

**Private workspace on your laptop (e.g. the interview demo):**
```bash
.venv/bin/uvicorn app.server:app --port 8765          # open http://localhost:8765
```
Upload a new screenplay on Home, pick the model in Home → Advanced settings → Model & API.
It answers only requests from this computer: a request from another machine, or through a
tunnel such as ngrok, gets 403. To keep the interview separate from your other projects,
give it its own folders:
```bash
HOOKFORGE_RUNS_DIR=private/interview/runs HOOKFORGE_FEEDBACK_FILE=private/interview/feedback.json \
  .venv/bin/uvicorn app.server:app --port 8765
```

**Private workspace on a server** (to share with interviewers): deploy the same image with
`HOOKFORGE_PUBLIC_DEMO=0` and a secret `HOOKFORGE_ACCESS_CODE`. Every page and API then
requires signing in with that code (session cookie, HttpOnly, until the server restarts).
Anything uploaded is visible to everyone who has the code, and files live only as long as
the server's disk.

**Public demo locally** (to see exactly what the public site shows):
```bash
HOOKFORGE_PUBLIC_DEMO=1 HOOKFORGE_PROVIDER=none .venv/bin/uvicorn app.server:app --port 8768
```

---

## Running on Windows

1. Install Python 3.10+ from python.org (tick **Add python.exe to PATH**).
2. Get the code: `git clone https://github.com/shivamIF/hookforge.git`, or unzip a bundle made on
   your Mac with `scripts/make_transfer_bundle.sh` (code + your `private/` runs, **without** API keys).
3. Double-click `setup_windows.bat` once, then `start_windows.bat` (opens http://localhost:8765).
   Pass another port as an argument: `start_windows.bat 8770`.
4. Re-enter your API key in Home → Advanced settings → Model & API (keys are never copied over).

---

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate      # Python 3.10+ (3.12 used)
pip install -r requirements.txt
pytest -q                                                 # ~100 tests, no network, no confidential data
uvicorn app.server:app --port 8765                        # open http://localhost:8765
```

On first launch with no stored runs, the app analyses the bundled sample series
(`samples/the_night_nurse`, an original 3-episode script written for this project).
Use **New run** in the UI to analyse your own pack (`.zip` or episode `.txt` files),
or the CLI:

```bash
python -m hookforge.cli run path/to/scripts.zip                       # rule engine, no key needed
```

### Choosing the model (any provider, no code changes)

**In the app:** Home → *Advanced settings* → **Model & API**. Pick a provider and model (or
type a custom model ID / OpenAI-compatible endpoint), paste a key, *Save for next run*. Each
provider's choices are remembered, so switching between e.g. Gemini and a company endpoint
needs no re-typing. Keys never go back to the browser: they are held in the server's memory
until it restarts, or — with *Remember on this computer* — in `private/model_keys.json`
(owner-only, git-ignored). Saved projects always open without model calls.

Presets live in `hookforge/llm/presets.json` (checked against provider docs on the date in
the file; free tiers, quotas and model lists change — the labels are *free tier*, *paid*,
*depends on plan* or *on this computer*, never a guarantee).

**From the environment** (wins over the app; the app then shows the setting as locked):

| Provider | Settings |
|---|---|
| Gemini | `HOOKFORGE_PROVIDER=gemini` (+ optional `HOOKFORGE_MODEL`) and `GEMINI_API_KEY` |
| Anthropic | `HOOKFORGE_PROVIDER=anthropic HOOKFORGE_MODEL=claude-opus-5-5` + `ANTHROPIC_API_KEY` |
| Groq / OpenRouter | `HOOKFORGE_PROVIDER=groq` or `openrouter` + `GROQ_API_KEY` / `OPENROUTER_API_KEY` |
| Any OpenAI-compatible endpoint | `HOOKFORGE_PROVIDER=openai_compat HOOKFORGE_MODEL=<id> HOOKFORGE_BASE_URL=<url> HOOKFORGE_API_KEY_ENV=<VAR>`; optional `HOOKFORGE_AUTH_HEADER` (e.g. `x-api-key`), `HOOKFORGE_AUTH_SCHEME` (`Bearer` or empty), `HOOKFORGE_TOKEN_PARAM` (e.g. `max_completion_tokens`) |
| Local (Ollama) | `HOOKFORGE_PROVIDER=ollama HOOKFORGE_MODEL=llama3.2` |
| Rules only | `HOOKFORGE_PROVIDER=none` |

**A different API format:** copy `hookforge/llm/provider_template.py`, implement
`complete()`, register it with `@register_provider("name")`, then set
`HOOKFORGE_PROVIDER_MODULE=<module>` and `HOOKFORGE_PROVIDER=<name>` (environment or toml only).
Parsing, validation, repair, retries, caching and quota handling stay in the shared client.

**Safety rules built in:** a key is only ever sent to the host it was configured for;
key values are scrubbed from logs, errors, raw responses and manifests; each
provider/model/endpoint has its own cache space (saved runs' cache keys are unchanged).

**Quota:** quota/credit exhaustion is never retried; after 3 in a row the run stops calling
that model, finishes with the rule engine for the remaining steps, and says so — the
manifest's `model_status` / `model_coverage`, the report and the app show which steps and
episodes were model-analysed and which used rules only. HookForge never switches model on
its own: pick another one in Model & API and run again.

If the model is missing, misconfigured or failing, the run continues on the rule
engine and says so in the manifest — it never silently pretends a model ran.

---

## What it does

| Stage | Who does it | Output |
|---|---|---|
| Parse zip/txt → episodes, scenes, events with stable IDs (`E007-S02-B015`), timestamps, speakers, delivery, SFX | code | `01_parsed/` + parse issues |
| Beat map: hook / cliff / intensity / visual value per event from dialogue, delivery, camera, action, sound | rules (+ model refinement) | `02_intelligence/beat_map.json` |
| Story bible: characters + aliases, relationships, arcs, **reveal registry by episode** | rules (+ model) | `story_bible.json` |
| Candidates: single stretch, cold-open multi-beat, cross-episode trailer | rules + model proposals (by event ID only) | `04_candidates/` |
| Validation: 20–60 s, hook ≤ 3 s, cuts never inside a line, IDs resolve, no double-counted footage | code | blocking risks |
| Zero-context test (model sees **only the clip**), spoiler level, narrative-integrity issues | model, rule fallback | per-candidate |
| Ranking (quality − explicit risk penalties ± editor feedback), slate (MMR), posting plan, cut-point variants | code | `05_final/` |

**Why the split:** models are good at narrative judgement and bad at arithmetic and
provenance. Every timestamp comes from the parser; the model can only *name event IDs*,
which are resolved and validated in code. Hallucinated IDs are rejected and logged.

### Timing model (verified on the data)
Timestamps are episode-relative and continuous across scenes. `CAMERA` blocks tile the
timeline; `ACTION`, dialogue and `SOUND FX` blocks describe the same footage and overlap
them. A segment is an interval on one episode's timeline, so promo runtime = union of
segment intervals — never the sum of event durations, and gaps between segments are
not footage.

---

## Using the app

- **Promos** — recommended slate with posting plan, or full individual ranking.
- **Promo dossier** — storyboard, exact segments, hook/cliff, why it works, scores,
  zero-context checklist, spoiler level, integrity risks, cut-point lab, the screenplay
  evidence in playback order, approve/reject with reasons.
- **Series intelligence** — premise, intensity strip for every episode (click for the
  episode beat map), arcs, reveal registry, characters, relationships.
- **Creative brief** — e.g. "Ana's defiance without spoiling the identity twist";
  interpreted into constraints, then filters and *generates* matching candidates.
- **Quality & failures** — hard-constraint re-check, rejected candidates and why,
  model-proposal grounding log, parse issues, automatic weak-spot warnings.
- **Editor feedback** — the exact rules that turn approvals/rejections into ranking changes.
- Spoiler mode (conservative / balanced / aggressive) and export (MD / CSV / JSON) in the top bar.

## Outputs of a run (`private/runs/<run_id>/`)

```
manifest.json            input hash, engine, prompt set, stage stats, errors, timings
run.log                  processing log (no screenplay text)
01_parsed/               series.json, parse_report.json
02_intelligence/         story_bible.json, beat_map.json
03_raw_model_responses/  every model reply exactly as received (incl. invalid ones)
04_candidates/           candidates_all.json (valid + invalid), rejected.json
05_final/                ranked.json, slate.json, promos.md, promos.csv
06_evaluation/           quality_report.json
```

## Reproducibility
- Prompt sets are frozen folders: `hookforge/prompts/v1` (original submission run) and `v2` (current default).
  Select with `HOOKFORGE_PROMPT_SET`; `HOOKFORGE_PROMPT_DIR` points at a private archive of exact templates.
- Every run's `manifest.json` records input ID, run ID, model and configuration (`reproduce`), a SHA-256 per prompt
  file and a code fingerprint, and `prompts_used/` holds a copy of the templates.
- Model replies are cached by provider, model, prompt set, prompt text and (from v2) output schema, so a replay with
  the same prompts makes no model calls. v1 runs keep their original ranking logic so they replay exactly.

## Confidentiality
- `private/` (input pack, runs, caches, raw model outputs, eval sheets) is git-ignored.
- `HOOKFORGE_PUBLIC_DEMO=1` (set in the Dockerfile) makes the server read-only: only the
  bundled fictional sample, no uploads, no stored runs, no model settings (see *Running modes*).
- The private workspace refuses requests from other computers unless `HOOKFORGE_ACCESS_CODE` is set.
- Logs record IDs and counts, not screenplay text.

## Deploy the public demo
`render.yaml` deploys the read-only public demo on Render (free plan) from `Dockerfile`:
Render → New → Blueprint → pick this repo. The image contains only code and the original
sample series; it never holds API keys (`HOOKFORGE_PROVIDER=none`). The same `Dockerfile`
works on any container host (Hugging Face Spaces, Railway, Fly.io).

## Repository map
```
hookforge/ingest/parser.py     zip/txt → typed Series, parse issues
hookforge/timeline.py          snapping, safe cuts, runtime maths
hookforge/intel/beats.py       rule beat scoring
hookforge/intel/story.py       rule story bible, reveal registry, arcs
hookforge/intel/llm_stages.py  prompts' schemas, model stages, merge logic
hookforge/prompts/v1/*.md      versioned prompt templates
hookforge/llm/                 provider-neutral client (retry, repair, cache, raw log) + providers
hookforge/discover/            window scoring, candidate generators, proposal resolution
hookforge/evaluate/            hard validation, spoiler/integrity rules, quality report
hookforge/rank.py              ranking, redundancy, slate (MMR), posting plan
hookforge/cutlab.py            alternative cut points
hookforge/feedback.py          editor feedback → transparent adjustments
hookforge/brief.py             creative-brief search
hookforge/pipeline.py          orchestration, run folder, exports
app/                           FastAPI server + single-page UI
scripts/human_eval.py          blind annotation sheet + Precision@K
docs/                          PRD, evaluation, failure log, AI usage, walkthrough, interview prep
```
