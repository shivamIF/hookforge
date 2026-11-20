"""Evidence layer added in the quality cycle (prompt set v2):

1. explanations   — six-part editorial explanation; every part must cite event IDs that are
                    actually inside the clip (model output is verified, rule fallback is built
                    directly from the clip's own lines).
2. situations     — situation-level similarity (what happens, not which footage), so two
                    promos built on the same dramatic situation in different episodes are seen
                    as duplicates even though they share no frames.
3. spoiler proof  — the spoiler level is checked against the reveal registry with concrete
                    evidence (reveal event IDs inside the clip, reveal keywords on screen,
                    vocabulary that only exists after a reveal) and can only be RAISED by it.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from ..models import Event, PromoCandidate, Series, StoryBible
from ..discover.scoring import RELATION_WORDS

ID_RE = re.compile(r"E\d{3}-S\d{2}-B\d{3}")
STOP = set("""the and that this with from have will your they them their there what when where which while into onto
over under then than were been being just only also very more most such some your yours ours mine hers his her him she he
its it's i'm you're don't can't won't cannot would could should about after before again against because until upon
shot close medium wide frame framing camera angle tracking push insert extreme profile two-shot full foreground background
looking looks look turns turning stands standing towards toward behind front across down back through still slowly
face eyes hand hands head voice""".split())
FIELDS = ("opening", "context", "escalation", "ending", "first_time_viewer", "main_weakness")


# ------------------------------------------------------------------ helpers

def clip_events(c: PromoCandidate, tls) -> List[Tuple[float, Event]]:
    out, acc = [], 0.0
    for s in c.segments:
        for ev in tls[s.episode].events_in(s.start, s.end):
            out.append((round(acc + max(0.0, ev.start - s.start), 1), ev))
        acc += s.end - s.start
    return out


def _q(ev: Event, n: int = 80) -> str:
    t = ev.text if len(ev.text) <= n else ev.text[: n - 1].rsplit(" ", 1)[0] + "…"
    return f'{ev.speaker}: "{t}"' if ev.kind == "dialogue" else t


# ------------------------------------------------------------------ 1. explanations

def rule_explanation(c: PromoCandidate, tls, beats) -> None:
    """Evidence-built explanation for candidates the model did not judge."""
    evs = clip_events(c, tls)
    if not evs:
        return
    by_id = {e.event_id: (t, e) for t, e in evs}
    ids: List[str] = []
    ex: Dict[str, str] = {}
    if c.hook_event_id in by_id:
        t, h = by_id[c.hook_event_id]
        ex["opening"] = f"At {t:.1f}s: {_q(h)} [{h.event_id}] — {', '.join(beats[h.event_id].reasons[:2]) or 'strongest early beat'}."
        ids.append(h.event_id)
    ctx = next(((t, e) for t, e in evs if e.kind == "dialogue" and RELATION_WORDS.search(e.text)), None)
    if ctx:
        ex["context"] = f"At {ctx[0]:.1f}s: {_q(ctx[1])} [{ctx[1].event_id}] names a relationship or role."
        ids.append(ctx[1].event_id)
    else:
        ex["context"] = "None inside the clip: no line states how the characters are related."
    mid = [x for x in evs if x[1].event_id not in (c.hook_event_id, c.cliff_event_id)]
    peaks = sorted(mid, key=lambda x: -beats[x[1].event_id].intensity)[:2]
    if peaks:
        peaks.sort(key=lambda x: (x[0], x[1].index))
        ex["escalation"] = "; ".join(f"{t:.1f}s {_q(e, 60)} [{e.event_id}]" for t, e in peaks)
        ids += [e.event_id for _, e in peaks]
    if c.cliff_event_id in by_id:
        t, ce = by_id[c.cliff_event_id]
        ex["ending"] = f"Cuts at {c.runtime:.1f}s on {_q(ce)} [{ce.event_id}] before any response or payoff."
        ids.append(ce.event_id)
    miss = c.zero_context.missing
    ex["first_time_viewer"] = ("Rule check: lead and conflict visible inside the clip." if not miss
                               else "Rule check: " + miss[0])
    weakest = min(("hook", "cliffhanger", "clarity", "emotion"), key=lambda k: getattr(c.scores, k))
    risks = [r.message for r in c.risks if r.severity in ("high", "medium") and r.code != "judge_notes"]
    ex["main_weakness"] = risks[0] if risks else f"Weakest dimension is {weakest} ({getattr(c.scores, weakest):.2f})."
    c.explanation, c.explanation_ids = ex, list(dict.fromkeys(ids))


def verify_explanation(c: PromoCandidate, ex, tls) -> List[str]:
    """Keep the model's explanation only with IDs that really are in the clip. Returns problems."""
    inside = {e.event_id for _, e in clip_events(c, tls)}
    d = {f: getattr(ex, f).strip() for f in FIELDS}
    cited = set(ID_RE.findall(" ".join(d.values()))) | set(ex.evidence_ids)
    outside = sorted(i for i in cited if i not in inside)
    problems = []
    if outside:
        problems.append(f"explanation cited {len(outside)} event id(s) not in this clip: {', '.join(outside[:4])}")
    uncited = [f for f in ("opening", "escalation", "ending") if not (set(ID_RE.findall(d[f])) & inside)]
    if uncited:
        problems.append("no in-clip evidence id for: " + ", ".join(uncited))
    for i in outside:                       # never display an unverifiable reference as if it were evidence
        for f in FIELDS:
            d[f] = d[f].replace(i, f"{i}(not in clip)")
    c.explanation = d
    c.explanation_ids = sorted(cited & inside)
    return problems


# ------------------------------------------------------------------ 2. situation similarity

def situation_vectors(cands: Sequence[PromoCandidate], tls, bible: StoryBible) -> Dict[str, Dict[str, float]]:
    """TF-IDF over what HAPPENS in each clip (actions, objects, places, dialogue), with character
    names removed — so sharing a character does not make two promos 'the same'."""
    names = set()
    for ch in bible.characters:
        for n in [ch.name] + list(ch.aliases):
            names |= {w.lower().strip("'s") for w in re.findall(r"[A-Za-z']+", n)}
    for ep in tls.values():
        for e in ep.events:
            if e.speaker:
                names |= {w.lower() for w in e.speaker.split()}
    docs = {}
    for c in cands:
        words = []
        for _, e in clip_events(c, tls):
            for w in re.findall(r"[a-z][a-z\-']{3,}", e.text.lower()):
                w = w.strip("'")
                if w.endswith("'s"):
                    w = w[:-2]
                if w not in STOP and w not in names:
                    words.append(w[:-1] if w.endswith("s") and len(w) > 5 else w)
        s = c.situation.get("summary", "")
        words += [w for w in re.findall(r"[a-z]{4,}", s.lower()) if w not in STOP] * 2
        docs[c.candidate_id] = Counter(words)
    n = max(1, len(docs))
    df = Counter(w for d in docs.values() for w in d)
    vecs = {}
    for cid, d in docs.items():
        v = {w: (1 + math.log(tf)) * math.log((n + 1) / (df[w] + 0.5)) for w, tf in d.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs[cid] = {w: x / norm for w, x in v.items()}
    return vecs


def cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


# Calibration (measured on the original full-pack run, top 40, cross-episode pairs): the known
# duplicate pair (same captor/weapon/close-up situation, eps 31 vs 32) scores raw cosine 0.22,
# the median pair 0.03. Raw cosine is rescaled so 0.22 -> 1.0 ("same situation").
COS_SAME = 0.22


def situation_similarity(a: PromoCandidate, b: PromoCandidate, vecs: Dict[str, Dict[str, float]]) -> Tuple[float, str]:
    raw = cosine(vecs.get(a.candidate_id, {}), vecs.get(b.candidate_id, {}))
    cos = min(1.0, raw / COS_SAME)
    tags, why = 0.0, []
    sa, sb = a.situation, b.situation
    if sa and sb:
        same = [k for k in ("conflict_type", "emotional_situation", "outcome") if sa.get(k) and sa.get(k) == sb.get(k) and sa.get(k) != "other"]
        pa, pb = sa.get("physical_action", "none").lower(), sb.get("physical_action", "none").lower()
        act = pa != "none" and pb != "none" and (pa == pb or bool(set(pa.split()) & set(pb.split()) - STOP))
        tags = (len(same) + (1.5 if act else 0)) / 4.5
        why = same + (["physical action"] if act else [])
        score = 0.55 * cos + 0.45 * tags
    else:
        score = cos
    if cos >= 0.5:
        why.append(f"shared actions/objects/lines (text {raw:.2f})")
    return round(min(1.0, score), 3), ", ".join(why)


# ------------------------------------------------------------------ 3. spoiler evidence

def _reveal_terms(r, bible: StoryBible) -> set:
    terms = set()
    for k in r.keywords:
        terms |= {w for w in re.findall(r"[a-z][a-z\-']{3,}", k.lower()) if w not in STOP}
    terms |= {w.lower() for w in re.findall(r"\b[A-Z][a-z]{3,}\b", r.description) if w.lower() not in STOP}
    return terms


TITLE_TERMS = {"duke", "duchess", "dowager", "lord", "lady", "king", "queen", "prince", "princess", "earl", "count", "baron",
               "sir", "madam", "father", "mother", "sister", "brother", "husband", "wife", "son", "daughter", "heir"}


def qualifies(r) -> bool:
    """Reveals that can make a promo a spoiler (policy, not model taste): twists and
    series-defining reveals of any kind, plus MAJOR identity/relationship reveals beyond the
    curiosity stage. The lite model marked 70/89 reveals 'major', so 'major' alone is not enough."""
    if r.level in ("twist", "series_defining"):
        return True
    return r.major and r.reveal_type in ("identity", "relationship") and r.level not in ("premise", "curiosity")


def _script_stats(series: Series):
    eps_with: Dict[str, set] = {}
    cap: Counter = Counter()
    tot: Counter = Counter()
    for ep in series.episodes:
        for e in ep.events:
            for m in re.finditer(r"[A-Za-z][A-Za-z\-']{3,}", e.text):
                w = m.group(0).lower()
                eps_with.setdefault(w, set()).add(ep.number)
                tot[w] += 1
                cap[w] += m.group(0)[0].isupper() and m.start() > 0 and e.text[m.start() - 1] == " "
    return eps_with, cap, tot


def _character_terms(series: Series, bible: StoryBible) -> set:
    names = set()
    for ch in bible.characters:
        for n in [ch.name] + list(ch.aliases):
            names |= {w.lower() for w in re.findall(r"[A-Za-z]{3,}", n)}
    for ep in series.episodes:
        for e in ep.events:
            if e.speaker:
                names |= {w.lower() for w in e.speaker.split()}
    return names - TITLE_TERMS


def reveal_vocabulary(series: Series, bible: StoryBible, premise_eps: int) -> Dict:
    """What only exists in the script after a major reveal:
      single terms that first appear at the reveal ('rightful'), and
      PAIRS of reveal terms that never share a scene before it (a character's name + a secret title:
      both words exist earlier, but linking the man to the title IS the identity reveal).
    A clip that uses such a term or pair presupposes the reveal even if it doesn't show it."""
    first: Dict[str, int] = {}
    scene_words: List[Tuple[int, set]] = []
    for ep in series.episodes:
        for sc in ep.scenes:
            ws = set()
            for e in ep.events:
                if e.scene == sc.number:
                    ws |= set(re.findall(r"[a-z][a-z\-']{3,}", e.text.lower()))
            scene_words.append((ep.number, ws))
            for w in ws:
                first.setdefault(w, ep.number)
    singles: Dict[str, Tuple[int, str]] = {}
    pairs: Dict[Tuple[str, str], Tuple[int, str]] = {}
    eps_with, cap, tot = _script_stats(series)
    n_eps = max(1, len(series.episodes))
    chars = _character_terms(series, bible)
    for r in bible.reveals:
        if r.episode <= premise_eps or not qualifies(r):
            continue
        terms = sorted(t for t in _reveal_terms(r, bible) if t in first and (len(eps_with.get(t, ())) <= 0.3 * n_eps or t in chars))
        for w in terms:
            proper = tot[w] and cap[w] / tot[w] >= 0.8 and w not in TITLE_TERMS and w not in chars
            if proper and first[w] >= r.episode - 1 and (w not in singles or singles[w][0] > r.episode):
                singles[w] = (r.episode, r.reveal_id)
        for i, a in enumerate(terms):
            for b in terms[i + 1:]:
                co = min((ep for ep, ws in scene_words if a in ws and b in ws), default=None)
                if co is not None and co >= r.episode - 1 and first[a] < r.episode - 1 and first[b] < r.episode - 1:
                    if (a, b) not in pairs or pairs[(a, b)][0] > r.episode:
                        pairs[(a, b)] = (r.episode, r.reveal_id)
    # keywords that can count as on-screen evidence: rare in the script and not a character name or title
    distinct = {w for w, e in eps_with.items() if len(e) <= 0.3 * n_eps and w not in chars and w not in TITLE_TERMS and w not in STOP}
    return {"singles": singles, "pairs": pairs, "distinct": distinct}


def level_for(r) -> int:
    if r.level == "series_defining" or (r.reveal_type == "identity" and r.level in ("twist", "resolution")):
        return 4
    return 3


def spoiler_evidence(c: PromoCandidate, series: Series, bible: StoryBible, tls, vocab, premise_eps: int) -> None:
    """Raise (never lower) the spoiler level when the registry shows the clip shows or presupposes
    a major identity/relationship reveal or a series-defining twist."""
    if max(c.episodes) <= premise_eps:
        return
    evs = [e for _, e in clip_events(c, tls)]
    ids = {e.event_id for e in evs}
    text = " ".join(e.text.lower() for e in evs)
    words = set(re.findall(r"[a-z][a-z\-']{3,}", text))
    last = max(c.episodes)
    found = []
    by_id = {r.reveal_id: r for r in bible.reveals}
    distinct = vocab.get("distinct", set())
    for r in bible.reveals:
        if r.episode > last or r.episode <= premise_eps or not qualifies(r):
            continue
        lvl = level_for(r)
        direct = ids & set(r.event_ids)
        kws = [k for k in r.keywords if k.lower() in distinct and re.search(r"\b" + re.escape(k.lower()) + r"\b", text)]
        if direct:
            found.append((lvl, f"shows the reveal scene of ep {r.episode} ({r.reveal_type}): {r.description[:110]} "
                               f"[{', '.join(sorted(direct)[:3])}]"))
        elif len(kws) >= 2:
            found.append((lvl, f"puts ep {r.episode} reveal keywords on screen ({', '.join(kws[:3])}): {r.description[:100]}"))
    for w in sorted(words):
        if w in vocab["singles"]:
            ep, rid = vocab["singles"][w]
            r = by_id.get(rid)
            if r and ep <= last:
                lvl = level_for(r)
                found.append((lvl, f"uses '{w}', a term that first appears with the ep {ep} {r.reveal_type} reveal: {r.description[:100]}"))
    for (a, b), (ep, rid) in sorted(vocab["pairs"].items()):
        r = by_id.get(rid)
        if r and ep <= last and a in words and b in words:
            lvl = level_for(r)
            found.append((lvl, f"links '{a}' with '{b}', which the script only does from the ep {ep} {r.reveal_type} reveal: {r.description[:100]}"))
    if not found:
        return
    found.sort(key=lambda x: -x[0])
    c.spoiler.evidence = list(dict.fromkeys(f for _, f in found))[:4]
    top = found[0][0]
    if top > c.spoiler.level:
        if c.spoiler.model_level is None:
            c.spoiler.model_level = c.spoiler.level
        c.spoiler.level = top
        c.spoiler.label = {3: "twist", 4: "series-defining"}[top]
        c.spoiler.note = (f"Raised from {c.spoiler.model_level} by reveal-registry evidence. " + c.spoiler.note).strip()
