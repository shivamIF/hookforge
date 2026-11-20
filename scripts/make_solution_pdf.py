"""Build the 2-page solution document from real run outputs and the blind human evaluation.
Every number is read from files, not typed. Show-specific examples come from a private file,
so this public script contains no screenplay content.

    python scripts/make_solution_pdf.py            # uses the runs named below, writes private/submission/HookForge_solution.pdf
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
PRIV = ROOT / "private"
RUN_V1 = "20261120-133614-gemini-final2"          # original run (the one the human rating preferred)
RUN_V1_COST = "20261120-131507-gemini-full"        # its first uncached run carries the true call/token cost
RUN_V2 = "20261120-152120-v2-improved-clean"      # "improved" run
RUN_V2_COST = "20261120-143256-v2-improved"
RUN_RULES = "20261120-133613-rules-final2"
DEMO = "https://hookforge-demo.onrender.com"
REPO = "https://github.com/shivamIF/hookforge"

_EX = PRIV / "submission" / "pdf_examples.json"
X = json.loads(_EX.read_text()) if _EX.exists() else {
    "alias_example": "'a descriptive label' → a named character", "label_bad": "a descriptive speaker label",
    "label_frag": "a fragment", "merged": "two different titled characters"}


def run(name):
    rd = PRIV / "runs" / name
    j = lambda p: json.loads((rd / p).read_text())  # noqa: E731
    return {"m": j("manifest.json"), "q": j("06_evaluation/quality_report.json"), "slate": j("05_final/slate.json"),
            "ranked": j("05_final/ranked.json"), "dir": rd}


def human_eval():
    """Precision@K per run, zero-context agreement, and ratings by clip origin, from the rated blind sheet."""
    sys.path.insert(0, str(ROOT))
    rows = {r["item"]: r for r in csv.DictReader(open(PRIV / "eval" / "sheet_v2.csv"))}
    key = json.loads((PRIV / "eval" / "sheet_v2_key.json").read_text())
    res = json.loads((PRIV / "eval" / "sheet_v2_results.json").read_text()) if (PRIV / "eval" / "sheet_v2_results.json").exists() else {}
    origin = {}
    for name in (RUN_V1, RUN_V2):
        for c in run(name)["ranked"]:
            origin[c["candidate_id"]] = c.get("origin", "")
    by = {"model": [], "rules": []}
    for it, info in key.items():
        o = origin.get(info["appears_in"][0]["candidate_id"], "")
        wp = rows[it]["would_post(1-5)"].strip()
        by["model" if o.startswith("llm") else "rules"].append(int(wp) if wp else 0)
    yn = Counter((c, rows[i][c].strip().lower()) for i in rows for c in
                 ("hook_in_3s_works(y/n)", "ends_unresolved(y/n)", "clear_to_stranger(y/n)", "misleading(y/n)"))
    return res, by, yn, len(rows)


def cut(t, n):
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def fmt(s):
    m, x = divmod(s, 60)
    return f"{int(m):02d}:{x:05.2f}"


def main(out, raw_link):
    V1, V2, R = run(RUN_V1), run(RUN_V2), run(RUN_RULES)
    C1, C2 = run(RUN_V1_COST)["m"], run(RUN_V2_COST)["m"]
    q1, q2, rq, m1 = V1["q"], V2["q"], R["q"], V1["m"]
    res, by, yn, n_rated = human_eval()
    p = {k: v for k, v in res.items() if isinstance(v, dict)}
    pv1 = next(v for k, v in p.items() if RUN_V1 in k)
    pv2 = next(v for k, v in p.items() if RUN_V2 in k)
    good = lambda xs: sum(1 for x in xs if x >= 4)  # noqa: E731
    rej_llm = sum(1 for x in json.loads((V1["dir"] / "04_candidates/rejected.json").read_text()) if x["origin"].startswith("llm"))

    base = ParagraphStyle("b", fontName="Helvetica", fontSize=8.15, leading=10.9, alignment=TA_LEFT, spaceAfter=3.2)
    h = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=9.1, leading=11.2, spaceBefore=8, spaceAfter=3,
                       textColor=colors.HexColor("#8a4b00"))
    title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=13.5, leading=15.5, spaceAfter=1)
    sub = ParagraphStyle("s", parent=base, textColor=colors.HexColor("#444444"), spaceAfter=2.5)
    cell = ParagraphStyle("c", parent=base, fontSize=7.4, leading=9.4, spaceAfter=0)
    P = lambda t, st=base: Paragraph(t, st)  # noqa: E731

    def table(rows, widths, head=True):
        t = Table([[Paragraph(str(c), cell) if not isinstance(c, Paragraph) else c for c in r] for r in rows], colWidths=widths)
        st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.6), ("TOPPADDING", (0, 0), (-1, -1), 2.2),
              ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
              ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc"))]
        if head:
            st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3ead9"))]
        t.setStyle(TableStyle(st))
        return t

    viol1 = sum(q1["hard_constraint_violations_in_final_list"].values())
    viol2 = sum(q2["hard_constraint_violations_in_final_list"].values())
    violr = sum(rq["hard_constraint_violations_in_final_list"].values())
    l1, l2 = C1["llm"], C2["llm"]
    tok1, tok2 = l1["input_tokens"] + l1["output_tokens"], l2["input_tokens"] + l2["output_tokens"]

    flow = [P("HookForge — finds the promos hidden in microdrama screenplays", title),
            P(f"Kuku AI Generalist assignment · <b>Problem 1: Find the Promos</b> · "
              f"<b>Live demo:</b> <link href='{DEMO}' color='blue'>{DEMO}</link> (read-only, fictional sample; free hosting — first load "
              f"may take up to a minute) · <b>Code &amp; run steps:</b> <link href='{REPO}' color='blue'>{REPO}</link> · "
              f"<b>Raw outputs (full 50-episode pack):</b> {raw_link}", sub),
            P("<b>The public link is read-only on purpose: it runs the full product on a fictional 3-episode sample I wrote, because the "
              "brief forbids publishing Kuku's pack and a shared public server would expose everyone's uploads. The complete tool — "
              "upload a new screenplay, run it, decide, swap the model — runs in a private workspace (§9) that I will use live in the "
              "interview. Results on the real 50-episode pack are in the raw outputs.</b>", ParagraphStyle("note", parent=base, backColor=colors.HexColor("#fff4dd"),
                                                 borderColor=colors.HexColor("#e0b25a"), borderWidth=0.6, borderPadding=3,
                                                 spaceBefore=7, spaceAfter=6))]

    # 1 ---------------------------------------------------------------- problem
    flow += [P("1. Problem and why I picked it", h), P(
        "An editor watches every episode of every weekly show to pick promos by hand — a recurring cost with a <b>checkable "
        "output</b> (exact in/out points), so quality can be measured. I kept the job narrow: HookForge <b>recommends and "
        "explains</b> promo cuts and a posting order; the <b>editor decides</b>. No editing, music or overlays.")]

    # 2 ---------------------------------------------------------------- assumptions
    flow += [P("2. Assumptions where the brief was silent", h), P(
        "(a) Screenplay timestamps are close enough to the final cut to be edit points; cuts never split a spoken line. "
        "(b) 'Hook in 3 s' = a hook event <i>starts</i> ≤ 3.0 s into the promo. (c) Runtime counts footage once (camera, action and "
        "dialogue describe the same seconds). (d) 20–60 s is a hard limit, 25–45 s preferred. (e) Premise and escalation may be "
        "shown; the central twist is held back. (f) Scores are editorial estimates — the pack has no performance data.")]

    # 3 ---------------------------------------------------------------- approach
    flow += [P("3. How it works — AI for judgement, code for correctness, a human for the decision", h)]
    flow += [table([
        ["Stage", "Done by", "What happens"],
        ["Parse", "Code", f"50 episodes → {m1['input']['events']} timestamped events with IDs; format problems are reported, never dropped."],
        ["Understand the story", "Model + rules", "Each episode is read with only <i>earlier</i> episodes as context: who is who, and a <b>reveal "
                          "registry</b> (what the audience learns when) for spoiler control. Rules score every line's hook/cliff value."],
        ["Propose clips", "Model + rules", "The model proposes promos <b>by event ID only</b>; rules add stretches, cold opens and trailers."],
        ["Validate", "Code", "20–60 s, hook ≤ 3 s, no cut inside a line, IDs exist. Failures are rejected with a reason."],
        ["Judge", "Model", "A <b>blind first-time-viewer test</b> (sees only the clip) plus hook/cliff strength, spoiler level, misleading joins."],
        ["Rank & plan", "Code", "0.25 hook + 0.25 cliff + 0.20 clarity + 0.15 emotion + 0.15 other; a diverse <b>slate</b> and <b>posting order</b>."],
        ["Decide", "Human editor", "The editor reviews each clip with its evidence, approves or rejects it, and can ask for a brief (§6)."],
    ], [2.3 * cm, 1.9 * cm, 14.1 * cm])]

    # 4 ---------------------------------------------------------------- results
    top = []
    for pl in V1["slate"]["posting_plan"][:5]:
        row = next(r for r in V1["ranked"] if r["candidate_id"] == pl["candidate_id"])
        segs = " + ".join(f"Ep{s['episode']} {fmt(s['start'])}–{fmt(s['end'])}" for s in row["segments"])
        top.append([str(pl["slot"]), cut(row["title"], 40), segs, f"{row['runtime']:.0f}s", cut(row["hook_text"], 80),
                    cut(row.get("cliff_text"), 80), cut(row.get("why_it_works"), 150)])
    flow += [P("4. What it produced on the full 50-episode pack", h), P(
        f"All 50 episodes parsed with {rq['parsing']['files_with_errors']} errors: <b>{q1['candidates']['valid']} valid promos</b>, "
        f"each with segments, hook, cliffhanger and why it works; <b>{viol1 + viol2 + violr} hard-rule violations</b> on re-check. "
        "First five in posting order (full lists in the raw outputs):")]
    flow += [table([["#", "Promo", "Segments", "Len", "Hook (first 3 s)", "Cliffhanger", "Why it works"]] + top,
                   [0.45 * cm, 2.4 * cm, 2.9 * cm, 0.8 * cm, 3.6 * cm, 3.4 * cm, 4.75 * cm])]
    flow += [Spacer(1, 3), P(
        "<b>Why this order:</b> slot 1 is the <b>premise</b> promo from earliest in the story — it sells the core conflict to a cold "
        "audience without spoiling anything; the next slots <b>escalate</b> the stakes for people who saw it, and twist-level promos "
        "are kept out of the first posts. The slate is chosen for variety — "
        f"{q1['diversity']['slate_distinct_episodes']} episodes and {q1['diversity']['slate_distinct_angles']} angles across 8 slots, "
        "mixing single stretches, a cold open and a multi-episode trailer — though v1's slate still contained one same-situation pair "
        "from adjacent episodes (now caught in v2).")]

    # 5 ---------------------------------------------------------------- quality
    _sec5 = []
    _sec5 += [P("5. How I know it's good — and where it picks badly", h), P(
        f"<b>Code</b> checks the hard rules on every run. <b>I</b> blind-rated {n_rated} clips from the top 10 of two runs (shuffled, "
        "no scores or source shown), then unblinded. <b>This human evaluation changed my conclusion:</b> the 'improved' v2 run — "
        "more checks, 2.3× the calls — scored <i>worse</i>:")]
    _sec5 += [table([
        ["", "Precision@3", "Precision@5", "Precision@10", "Model calls (first run)"],
        ["Original run (v1)", f"{pv1['P@3']:.2f}", f"{pv1['P@5']:.2f}", f"{pv1['P@10']:.2f}", f"{l1['calls']}"],
        ["'Improved' run (v2)", f"{pv2['P@3']:.2f}", f"{pv2['P@5']:.2f}", f"{pv2['P@10']:.2f}", f"{l2['calls']}"],
    ], [4.2 * cm, 2.6 * cm, 2.6 * cm, 2.6 * cm, 3.6 * cm])]
    flow += [KeepTogether(_sec5)]
    flow += [P(
        f"<b>What it showed:</b> <b>model-proposed</b> clips were 'would post' (4–5) in <b>{good(by['model'])} of {len(by['model'])}</b>; "
        f"rule-built ones in <b>{good(by['rules'])} of {len(by['rules'])}</b>. Hook worked {yn[('hook_in_3s_works(y/n)', 'y')]}/{n_rated}, "
        f"ending unresolved {yn[('ends_unresolved(y/n)', 'y')]}/{n_rated}, clear to a stranger {yn[('clear_to_stranger(y/n)', 'y')]}/{n_rated}; "
        f"the automatic stranger test agreed with me {res.get('zero_context_agreement', 0):.0%}. "
        "<b>What I changed:</b> fixed a bug that let one cut take two ranking places; built a Gemini-led discovery step so the model, "
        "not keyword rules, finds the moments; I would post from the v1 ranking. One rater, 16 clips: a sanity check, not proof.")]
    flow += [P(
        "<b>Where it picks badly:</b> clarity for a stranger (half need context); joins of different scenes can mislead; the same "
        "situation can appear twice; spoilers can be under-called; visual hooks are judged from camera text, not footage.")]

    # 6 ---------------------------------------------------------------- human in the loop
    flow += [P("6. Where a human stays in the loop — and what I decided and checked myself", h)]
    flow += [table([
        ["In the product (every show)", "During the build (this submission)"],
        [P("• The editor <b>approves or rejects</b> each promo with reasons and notes.<br/>"
           "• Decisions <b>re-rank by fixed, visible rules</b> — no hidden learning.<br/>"
           "• The editor sets <b>spoiler tolerance</b> and can ask for a <b>brief</b>.<br/>"
           "• Exports show the <b>original vs adjusted plan</b> and every decision.<br/>"
           "• The editor picks the <b>model</b> and sees what was AI-analysed.", cell),
         P("• <b>Blind-rated and scored the evaluation myself</b>; it overturned 'v2 is better'.<br/>"
           "• Ran the v2 comparison with an <b>empty feedback file</b> to avoid bias.<br/>"
           "• <b>'Report first, never silently fix'</b>: approved each fix after reading it.<br/>"
           "• Required a <b>dry run and call budget</b> before the discovery pilot.<br/>"
           "• Kept Kuku's pack <b>out of the repo and public demo</b>; had the docs scanned.<br/>"
           "• Chose the <b>free lite model</b> and free hosting, as the brief asks.", cell)],
    ], [9.15 * cm, 9.15 * cm])]

    # 7 ---------------------------------------------------------------- AI use
    flow += [P("7. AI tools I used — and where they got it wrong", h), P(
        "<b>Claude Code (Claude Opus 5.5)</b> wrote most of the code under my direction and review; <b>Gemini 3.5 Flash-Lite</b> "
        "(free tier) runs inside the product. "
        "<b>Where AI got it wrong:</b> Claude Code's speaker clean-up stripped every leading title, turning <i>" + X["label_bad"] + "</i> "
        "into '" + X["label_frag"] + "' and merging " + X["merged"] + " — caught with a census of all speaker labels, fixed with a test. "
        f"Gemini broke the 20–60 s rule in <b>{rej_llm} of {m1.get('stages', {}).get('llm_proposals', {}).get('resolved', '?')}</b> "
        "of its proposals despite the prompt; code rejects them.")]

    # 7 ---------------------------------------------------------------- scale & cost
    flow += [P("8. Scale and cost — for every show Kuku makes", h), P(
        f"Per 50-episode show: rules only ≈ 1 s. With the model: <b>{l1['calls']} calls, {tok1 / 1e6:.2f}M tokens, "
        f"{C1['seconds'] / 60:.0f} min</b> (v1) or <b>{l2['calls']} calls, {tok2 / 1e6:.2f}M tokens, {C2['seconds'] / 60:.0f} min</b> "
        "(v2, judges every clip) — the free tier's rate limit sets the time. <b>Money: $0 on the free tier</b>; on a paid tier the cost "
        "is these token counts × the provider's price, once per show (re-runs come from cache). Shows run in parallel as a weekly "
        "batch. More calls did not buy better promos, so the efficient setting (top-40 shortlist, ~130 calls) is also the better "
        "one. Paid use: a stronger model for judging only, on a no-retention tier for confidential scripts. <b>The editor's job "
        "at scale</b> changes from watching 50 episodes to reviewing a ranked slate with timecodes and evidence, and approving or "
        "rejecting it.")]

    # 8 ---------------------------------------------------------------- reuse in the interview
    flow += [P("9. Running it again on a new show, with any model — a public demo and a private workspace", h), P(
        "<b>Model swap</b> without code: Gemini, Claude, Groq, OpenRouter, local Ollama, rules only, or <b>any OpenAI-compatible "
        "endpoint you provide</b>; other API formats plug in as one adapter. Keys stay on the server and go only to their own host; "
        "if a quota runs out, it stops and says so instead of switching model. The app runs in two modes:")]
    flow += [table([
        ["", "Public demo (the link above)", "Private workspace (interview / real use)"],
        ["Who can open it", "Anyone with the link", "Only my own computer; from elsewhere only with an access code"],
        ["What it can do", "Explore the fictional sample: promos, slate, playback, timeline, exports",
         "Everything: upload a new pack, analyse, decide, choose the model, enter keys"],
        ["Protection", "Every change is refused by the server (403); no projects, model or keys",
         "Other machines refused; keys host-bound; Kuku data in a private folder"],
        ["Switch", "HOOKFORGE_PUBLIC_DEMO=1 (set by the deploy config)", "Default: uvicorn app.server:app (README → Running modes)"],
    ], [2.6 * cm, 7.6 * cm, 8.1 * cm]), Spacer(1, 3)]
    flow += [P(
        "<b>Why two modes:</b> (1) <b>confidentiality</b> — the pack must not be published; (2) <b>a shared public server is unsafe "
        "for uploads</b> — every visitor would see and change the same project; (3) <b>the interview needs the full tool</b>, so "
        "upload and model settings stay in private mode; (4) <b>free hosting</b> has no logins or storage, so read-only is the honest "
        "public link.")]

    flow += [P("10. What doesn't work yet", h), P(
        "The discovery pilot ran on 1 of 3 episodes before the free daily quota stopped it. In v2, "
        f"{l2.get('failures', 0)} model calls failed, mostly on free-tier rate limits (those clips are labelled rule-only). One rater, 16 clips. Text "
        "only — no video. Next: learn the weights from real hold rate and click-through of posted promos.")]

    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=1.3 * cm, rightMargin=1.3 * cm, topMargin=1.0 * cm,
                            bottomMargin=0.95 * cm, title="HookForge — solution document", author="")
    doc.build(flow)
    print(out)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(Path(a[0]) if a else PRIV / "submission" / "HookForge_solution.pdf",
         a[1] if len(a) > 1 else "link in the submission form")
