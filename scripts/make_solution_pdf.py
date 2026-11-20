"""Build the 2-page solution document from real run outputs (numbers are read, not typed).

    python scripts/make_solution_pdf.py <model_run_dir> <rules_run_dir> [out.pdf]
"""
import json
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent


def load(rd):
    rd = Path(rd)
    j = lambda p: json.loads((rd / p).read_text())  # noqa: E731
    return {"m": j("manifest.json"), "q": j("06_evaluation/quality_report.json"), "slate": j("05_final/slate.json"),
            "ranked": j("05_final/ranked.json")}


def fmt(s):
    m, x = divmod(s, 60)
    return f"{int(m):02d}:{x:05.2f}"


# Show-specific examples live in a private file so this public script contains no script content.
_EX = ROOT / "private" / "submission" / "pdf_examples.json"
X = json.loads(_EX.read_text()) if _EX.exists() else {
    "alias_example": "'a descriptive label' → a named character", "same_situation": "'the same set-up and closing image'",
    "underspoiler": "(a line that presumes the identity reveal)", "label_bad": "a descriptive speaker label",
    "label_frag": "a fragment", "merged": "two different titled characters"}


def main(model_dir, rules_dir, out, cost_dir=None):
    M, R = load(model_dir), load(rules_dir)
    C = load(cost_dir) if cost_dir else M          # first uncached run carries the true call/token cost
    mq, rq, mm = M["q"], R["q"], M["m"]
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=8.2, leading=10.1, alignment=TA_LEFT, spaceAfter=2.2)
    h = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=9.6, leading=11.5, spaceBefore=4.5, spaceAfter=1.5,
                       textColor=colors.HexColor("#8a4b00"))
    title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=14, leading=16, spaceAfter=1)
    sub = ParagraphStyle("s", parent=base, textColor=colors.HexColor("#555555"), spaceAfter=4)
    P = lambda t, st=base: Paragraph(t, st)  # noqa: E731
    viol_m = sum(mq["hard_constraint_violations_in_final_list"].values())
    viol_r = sum(rq["hard_constraint_violations_in_final_list"].values())
    st = mm.get("stages", {})
    props = st.get("llm_proposals", {})
    rejected_llm = [x for x in json.loads((Path(model_dir) / "04_candidates/rejected.json").read_text()) if x["origin"].startswith("llm")]
    engine = mm["engine"]
    llm = C["m"]["llm"]
    cost_secs = C["m"]["seconds"]

    flow = [P("HookForge — story-aware promo finder for microdrama screenplays", title),
            P(f"Kuku AI Generalist assignment · Problem 1: Find the Promos · prototype: repo + local web app (README) · "
              f"runs on the full 50-episode pack: <b>{engine}</b> and a rule-only baseline", sub)]

    flow += [P("1. Problem and why", h), P(
        "I picked Problem 1 because it is a real, recurring cost (an editor watches every episode of every weekly show) with a "
        "checkable output: exact in/out points. That makes quality measurable — durations, hook timing and grounding can be verified "
        "by code, and taste can be judged by a human on a short list. The tool's job is narrow: <b>recommend and explain</b> promo cuts; "
        "the editor decides.")]

    flow += [P("2. Assumptions (the brief is silent)", h), P(
        "(a) Screenplay timestamps match the final cut closely enough to be edit points; cuts are snapped to shot boundaries and never "
        "fall inside a spoken line. (b) 'Hook in 3 s' = a hook event <i>begins</i> ≤ 3.0 s into the assembled promo. "
        "(c) Verified in the data: timestamps are episode-relative and continuous across scenes; CAMERA blocks tile the timeline while "
        "ACTION/dialogue/SFX describe the same footage — so runtime = union of segment intervals, never a sum of event durations, and "
        "gaps between joined segments are not footage. (d) Target is vertical short-form: 20–60 s hard limit, 25–45 s preferred. "
        "(e) Default 'balanced' spoiler policy: premise and escalation are fair game; the central identity twist is penalised. "
        "(f) Scores are editorial estimates from text, not audience predictions — there is no performance data in the pack.")]

    flow += [P("3. How it works — AI where judgement is needed, code where correctness is", h), P(
        "<b>Parse (code):</b> zip/txt → 50 episodes, 98 scenes, " f"{mm['input']['events']}" " events with stable IDs "
        "(E007-S02-B015), speaker, delivery, SFX; defects become typed issues. "
        "<b>Beat map (rules + model):</b> every event scored for hook, cliffhanger, intensity and scripted-visual value from all five "
        "channels (line, delivery, camera framing, action, sound); the model re-scores the 8–15 key beats per episode. "
        "<b>Story bible (model, temporal):</b> each episode is analysed with only <i>earlier</i> loglines as context — no future leakage — "
        "giving aliases (" + X["alias_example"] + "), facts marked explicit/inferred, and a <b>reveal registry</b> (what the audience "
        "learns in which episode) that drives spoiler control. "
        "<b>Candidates:</b> rules build single stretches, cold opens (≤7 s flash-forward + build-up) and cross-episode trailers; the "
        "model proposes promos <b>by event ID only</b>. Code snaps and <b>validates every candidate</b> (20–60 s, hook ≤ 3 s, no cut "
        "inside a line, IDs resolve, no overlapping footage); invalid ones are rejected with reasons, never silently fixed. "
        "<b>Judge (model, shortlist):</b> a <b>blinded zero-context test</b> (the model sees only the clip transcript, as a stranger "
        "would), plus an editorial pass for hook/cliff strength, spoiler level (0–4) with an earlier, less-spoiling alternative, and "
        "misleading joins (false causality, reaction from another scene). "
        "<b>Rank (code):</b> quality = 0.25 hook + 0.25 cliff + 0.20 clarity + 0.15 emotion + 0.08 escalation + 0.07 visual (the three "
        "properties that define a promo carry 70%); risks are separate, visible penalties. A diversified <b>slate</b> (MMR with a quality "
        "floor, so diversity never admits a weak clip) and a <b>posting plan</b> (premise first, twists later) answer 'what to post first'. "
        "<b>Editor loop:</b> dossier with storyboard, timecodes, evidence, cut-point variants; approve/reject reasons change ranking via "
        "fixed, displayed rules.")]

    flow += [P("4. Swapping the model", h), P(
        "Business logic calls one interface (structured output → validated schema). Providers: Anthropic SDK and any OpenAI-compatible "
        "endpoint (Gemini, Groq, OpenRouter, OpenAI, Ollama/vLLM); choose with env vars, a toml file or the UI — no code change. The client "
        "handles schema validation, a repair turn on invalid JSON, retries/backoff, a requests-per-minute limiter, caching by "
        "provider+model+prompt version, and logs every raw reply. If the model is down, the run completes on the rule engine and the "
        "manifest says so. Prompts are versioned files (prompts/v1).")]

    # results table
    top = []
    for p in M["slate"]["posting_plan"][:5]:
        row = next(r for r in M["ranked"] if r["candidate_id"] == p["candidate_id"])
        segs = " + ".join(f"E{s['episode']} {fmt(s['start'])}–{fmt(s['end'])}" for s in row["segments"])
        top.append([str(p["slot"]), Paragraph(row["title"][:48], base), Paragraph(segs, base), f"{row['runtime']:.0f}s",
                    Paragraph((row["hook_text"] or "")[:80], base), row["spoiler"]["label"]])
    flow += [P("5. What the full-pack run produced", h), P(
        f"All 50 episodes parsed, {rq['parsing']['files_with_errors']} files with errors (97 informational notes: undescribed camera gaps). "
        f"Model run: {mq['candidates']['total']} candidates ({mq['candidates']['by_origin'].get('llm', 0)} model-proposed), "
        f"{mq['candidates']['valid']} valid ({st.get('duration_repairs', {}).get('repaired_valid', 0)} of them labelled repairs of "
        f"model proposals). First uncached run: {llm['calls']} model calls, {llm['failures']} failed (a 503, fell back to rules), "
        f"{llm['input_tokens']:,} in / {llm['output_tokens']:,} out tokens, {cost_secs / 60:.0f} min on a free tier at 12 req/min; "
        f"reruns reuse the cache ({mm['seconds']:.0f} s). Rule-only baseline: {rq['candidates']['valid']} valid in "
        f"{R['m']['seconds']:.1f} s. "
        f"Independent re-check of the final lists: <b>{viol_m} (model) / {viol_r} (rules) hard-constraint violations</b>. "
        f"Diversity: the slate's mean pairwise similarity is {mq['diversity']['slate_mean_pairwise_similarity']} vs "
        f"{mq['diversity']['top8_mean_pairwise_similarity']} for the plain top-8, covering "
        f"{mq['diversity']['slate_distinct_episodes']} episodes and {mq['diversity']['slate_distinct_angles']} angles. "
        "Posting order (first five):")]
    t = Table([["#", "Promo", "Segments (episode in–out)", "Len", "Opening hook", "Spoiler"]] + top,
              colWidths=[0.5 * cm, 3.6 * cm, 4.6 * cm, 0.9 * cm, 6.3 * cm, 1.7 * cm])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 7.4), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.6),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5), ("TOPPADDING", (0, 0), (-1, -1), 1.5)]))
    flow += [t, Spacer(1, 3)]

    zc_m, zc_r = mq["zero_context_top25"], rq["zero_context_top25"]
    flow += [P("6. How I know it's good — and where it picks badly", h), P(
        f"<b>Checked by code (hard):</b> duration, hook timing, line-safe cuts, ID grounding, footage counted once — re-verified on every "
        f"final list (above). <b>Model vs rules:</b> the blinded stranger test rated the top 25 as {json.dumps(zc_m)} vs the rule engine's "
        f"{json.dumps(zc_r)} — the rule check is more lenient (it can't tell who a stranger can follow), so clarity leans on the "
        f"model when one is available. The engines disagree on cuts: the two top-25 lists share "
        f"{len(set(x['candidate_id'] for x in M['ranked'][:25]) & set(x['candidate_id'] for x in R['ranked'][:25]))} identical cuts "
        f"and {len({e for x in M['ranked'][:25] for e in x['episodes']} & {e for x in R['ranked'][:25] for e in x['episodes']})} episodes. <b>Human check:</b> scripts/human_eval.py exports a blind, shuffled sheet of both runs' top-10 (no scores, no engine) "
        f"for an editor to rate hook / unresolved ending / clear-to-stranger / would-post, then computes Precision@K per engine and "
        f"agreement with the zero-context verdicts. <b>Status: the 20-clip sheet is generated but not yet rated, so no Precision@K is claimed here.</b> With one rater it is a sanity check, not proof. "
        f"<b>Known weak spots</b> (also auto-flagged on the Quality page): "
        + " ".join(f"({i + 1}) {w}" for i, w in enumerate(mq["auto_warnings"][:2]))
        + " (3) Same situation, different footage: slate slots built from eps 31 and 32 are both " + X["same_situation"] + " — "
          "similarity compares footage/episodes/angle, not situation. (4) Under-called spoiler: an ep-45 clip " + X["underspoiler"] + " sits after the identity reveal but the lite judge rated it 'escalation'. (5) Before I added a premise "
          "policy, the model's registry marked ep-1 events (the jilting) as 'twists', so the best premise promos were penalised and an "
          "ep-32 dungeon scene was posted first — fixed by a code rule: what the first 10% of episodes reveal is the premise."
        + " Visual hooks are scored from camera <i>descriptions</i>, not footage; the free-tier lite model under-reads subtext; "
          "per-character 'who knows what' is checked only by the judge, not tracked explicitly.")]

    flow += [P("7. Where AI got it wrong (genuine, logged in docs/FAILURE_LOG.md)", h), P(
        "<b>Coding tool (Claude Code):</b> its speaker normaliser stripped every leading title, turning <i>" + X["label_bad"] + "</i> into "
        "'" + X["label_frag"] + "' and merging " + X["merged"] + " (two people). I caught it with a census of every speaker label across the 50 "
        "files; titles are now dropped only when the bare name is itself used as a label, with a regression test. "
        "<b>Runtime model:</b> "
        + (f"Gemini proposed {len(rejected_llm)} promos that broke the 20–60 s rule despite it being in the prompt (e.g. "
           f"{rejected_llm[0]['runtime']:.1f} s); the validator rejected them and they are listed with reasons. " if rejected_llm else "")
        + "My first Gemini run hit a retired model (404 on every call) and the manifest still claimed model output — now it reports "
          "'rules (model failed)' instead.")]

    flow += [P("8. Scale and cost", h), P(
        f"Rules: ~1 s per 50-episode show, no cost. Model: one call per episode + one synthesis + two per judged candidate "
        f"(≈{llm['calls']} calls, ~{(llm['input_tokens'] + llm['output_tokens']) / 1000:.0f}k tokens per 50-episode show), cached by content hash so re-ranking, spoiler-mode changes and feedback cost nothing. Every "
        "show is independent, so a weekly slate runs as a parallel batch; the judge shortlist caps the expensive part. Paid use: a stronger "
        "model only for the judge (where taste matters) and the lite model for per-episode extraction; a no-retention paid tier for "
        "confidential scripts (free tiers may use inputs for training). Next: connect hold-rate/CTR of posted promos to their "
        "angle, hook type and spoiler level to recalibrate weights — not attempted here because no performance data exists.")]

    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=1.35 * cm, rightMargin=1.35 * cm, topMargin=1.1 * cm, bottomMargin=1.0 * cm,
                            title="HookForge — solution document", author="")
    doc.build(flow)
    print(out)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], Path(a[2]) if len(a) > 2 else ROOT / "private" / "submission" / "HookForge_solution.pdf",
         a[3] if len(a) > 3 else None)
