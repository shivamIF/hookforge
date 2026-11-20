# Submission checklist

| Item | Where | Status |
|---|---|---|
| Solution doc (PDF, ≤ 2 pages) | `private/submission/HookForge_solution.pdf` (rebuild: `scripts/make_solution_pdf.py`) | Done — 2 pages. Quotes script lines: share only via the form. |
| Prototype link | Public repo with run steps (README) + optional public demo from `Dockerfile` (HF Spaces, sample data only) | **You:** push repo (check `git status` shows no `private/`), optionally create the Space |
| Raw outputs (full pack) | `private/submission/hookforge_raw_outputs.zip` — final Gemini run, first Gemini run, rule baseline, unedited | Done — 7 runs incl. improved v2 run, failed attempt and replay proof (see README.txt in the zip). Confidential: upload to a private Drive link for the form, not to GitHub |
| Walkthrough video (≤ 3 min, optional) | Script: `docs/WALKTHROUGH.md` | **You:** record locally; shows Kuku content → unlisted link |
| AI tools + one place they got it wrong | `docs/AI_USAGE.md`, `docs/FAILURE_LOG.md` | Done |
| Human evaluation | `private/eval/sheet_v2.csv` (16 blind clips: original vs improved run) → `python scripts/human_eval.py score private/eval/sheet_v2.csv` | **You:** rate the clips; then rebuild the PDF if you want to quote Precision@K |
| Confidentiality | `private/` git-ignored; public files checked for show names; public demo locked to sample/uploads | Done — re-check before every push |

Before pushing: `git status --short` must not list `private/`, any `.zip`, or `.env`.
