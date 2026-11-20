# How AI was used

> Confidentiality: character names and labels from Kuku's script are replaced with placeholders (Ana, Mara, Owen…) in this public copy. The unredacted version is in the private submission.

## Tools used to build HookForge
| Tool | Used for | How it was checked |
|---|---|---|
| Claude Code (Claude Opus 5.5) | Inspecting the input pack, writing most of the code, tests and UI, drafting docs | Every module run on the real 50-episode pack and the sample series; 20 automated tests; UI checked in a browser; outputs read by hand |
| The runtime model (see below) | Inside the product: episode analysis, aliases, story bible, promo proposals, blinded zero-context test, editorial judge, brief interpretation | Schema validation, ID grounding, hard-constraint re-check, comparison with the rule engine |

## Runtime model
The product is model-agnostic. The submitted full-pack run used Google Gemini via its
free tier (OpenAI-compatible endpoint), as recorded in `manifest.json` of the run. The same
pipeline runs unchanged with Anthropic, OpenAI-compatible hosts or a local model, or with no
model (rule engine).

## What was given to AI vs kept in code
- **Code:** parsing, timestamps, footage maths, snapping cut points, ID resolution, all hard
  constraints, scoring arithmetic, ranking, diversity, exports, logging.
- **Model:** reading the story (who is who, what is revealed when), judging hook/cliff
  strength, stranger comprehension, spoilers, misleading joins, interpreting briefs.
- **Human (editor):** approve/reject, spoiler tolerance, final choice; feedback changes
  ranking through visible rules only.

## Where AI got it wrong
See `FAILURE_LOG.md` (build-time: A1–A6; runtime: section B). Headline example: the AI coding
tool's speaker normaliser turned `LADY IN RED COAT` into "In Red Coat" and would have
merged Lady and Lord Ashford; caught by a census of every speaker label across the 50 files.
