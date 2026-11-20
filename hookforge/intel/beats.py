"""Dramatic Beat Map — rule engine.

Scores every source event on four axes (intensity, hook value, cliffhanger value,
scripted-visual value) and tags beat types. It reads all five signal channels:
dialogue text, delivery direction, camera framing, physical action, and sound.

These are transparent lexical/structural heuristics — a baseline and a fallback.
When an LLM is configured, `llm_beats` refines them (see intel/llm_stages.py) and
the merged result keeps both the rule reasons and the model reasons.
"""
from __future__ import annotations

import re
from typing import Dict, List

from ..models import Beat, Episode, Event

W = lambda *ws: [w.lower() for w in ws]  # noqa: E731

LEX: Dict[str, List[str]] = {
    "violence": W("slap", "slaps", "strike", "strikes", "struck", "punch", "hits", "shove", "shoves", "grab", "grabs",
                  "seize", "seizes", "seized", "drag", "drags", "throws", "hurls", "sword", "blade", "dagger", "knife",
                  "pistol", "gun", "riding crop", "whip", "choke", "chokes", "stab", "blood", "bleeding", "wound",
                  "red-hot", "branding iron", "punches", "kicks", "attack", "lunges", "brawl", "slam", "slams", "crushes"),
    "danger": W("fire", "flames", "blaze", "inferno", "explosion", "explodes", "smoke", "gallows", "noose", "execution",
                "chains", "chained", "shackled", "dungeon", "cell", "poison", "arsenic", "gas", "trapped", "locked"),
    "reveal": W("reveal", "reveals", "revealing", "discovers", "realisation", "realization", "recognizes", "recognises",
                "unmask", "unmasks", "true identity", "crest", "signet", "portrait", "document", "letter", "proof",
                "evidence", "secret", "confession", "papers"),
    "shock": W("gasp", "gasps", "stunned", "shocked", "frozen", "freezes", "horrified", "widen", "widens", "jaw drops",
               "pale", "trembling", "stricken", "disbelief", "recoils"),
    "romance": W("kiss", "kisses", "embrace", "embraces", "caress", "holds her", "tender", "intimate", "forehead",
                 "cradles", "lips", "my love", "beloved", "wife", "husband"),
    "entrance": W("bursts", "burst", "storms in", "storms into", "barges", "doors fly", "doors swing", "enters",
                  "appears", "emerges", "arrives", "silhouetted", "doorway", "steps out of the smoke"),
    "grief": W("tears", "sobs", "sobbing", "weeps", "weeping", "cries", "crying", "heartbroken", "devastated", "broken"),
    "humiliation": W("mock", "mocks", "mocking", "laughs", "laughter", "jeer", "jeers", "humiliat", "kneel", "kneels",
                     "on her knees", "mud", "spits", "scrub", "disowned", "worthless", "plain", "low value", "beggar"),
    "rescue": W("rescue", "rescues", "saves", "catches her", "intervenes", "steps between", "shields", "protects",
                "carries her", "frees", "unchains"),
    "power": W("duke", "duchess", "rightful", "heir", "title", "crown", "kneel before", "bow", "salute", "salutes",
               "proclaim", "proclaims", "regalia", "throne", "lord of"),
    "suspense": W("footsteps", "door handle", "creak", "creaks", "silence", "shadow", "watching", "hidden", "hides",
                  "listening", "eavesdrop", "peeks", "behind the door", "approaching"),
}

STAKES = W("die", "dead", "death", "kill", "hang", "hanged", "gallows", "burn", "witch", "witchcraft", "poison", "murder",
           "marry", "married", "marrying", "wedding", "betray", "traitor", "liar", "never", "nothing", "worthless",
           "disown", "inheritance", "prison", "arrest", "thief", "guilty", "sentence", "execute", "blood", "alive",
           "truth", "secret", "son", "mother", "sister", "father", "husband", "wife", "duke", "forever", "everything",
           "destroy", "ruin", "lose", "finished", "fired", "stealing", "stole")
INTENSE_DELIVERY = W("furious", "screaming", "shouting", "scream", "menacing", "threatening", "cold", "venomous", "shocked",
                     "horrified", "desperate", "sobbing", "gasping", "enraged", "icy", "smug", "mocking", "gloating",
                     "defiant", "outraged", "accusing", "lethal", "dangerous", "commanding", "cruel", "vicious",
                     "pleading", "begging", "terrified", "seething", "thunderous", "roaring", "breaking", "betrayed",
                     "devastated", "stunned", "ominous", "triumphant", "unafraid", "fierce", "trembling", "raw")
THREAT = re.compile(r"\b(or (else|i|you|she|he|they)|if you|unless|you will|you'll|i will make|i'll make|before (sunrise|dawn|morning)|"
                    r"one more (word|step)|or watch|will hang|will burn|will die|touch her)\b", re.I)
ACCUSE = re.compile(r"\b(you (knew|lied|stole|switched|did this|betrayed|let me|swore|killed|poisoned)|how could you|liar|traitor|thief)\b", re.I)
DEFY = re.compile(r"\b(i will never|i'll never|never again|i refuse|i will not|i won't|you will not|you cannot|"
                  r"i am not (afraid|yours)|i don't need|i do not need|watch me|get out)\b", re.I)
REVEAL_LINE = re.compile(r"\b(he is (the|my|alive|not)|she is (the|my|alive|not)|i am (the|your|his|her)|you are (the|my|not)|"
                         r"the (real|true|rightful)|was never|is alive|never died|presumed dead|who you really are|"
                         r"the truth is|it was you|it was him|it was her)\b", re.I)
CAMERA_PUNCH = re.compile(r"(extreme close-up|close-up|push-in|push in|snap zoom|crash zoom|whip pan|insert|dolly zoom|slow motion|low-angle)", re.I)
CLIFF_SFX = re.compile(r"(cliffhanger|sting|swells|ominous|heartbeat|thunder|drone|crescendo|silence falls|abrupt)", re.I)
CUT_BLACK = re.compile(r"cut to black|smash cut|fade to black", re.I)
HARD_SFX = re.compile(r"(explosion|crash|slam|crack|gunshot|scream|shatter|smash|thud|bang|gavel|clang|boom)", re.I)


def _hits(text: str, words: List[str]) -> List[str]:
    t = " " + text.lower() + " "
    return [w for w in words if (" " + w) in t]


def score_event(ev: Event, ep: Episode, rel_pos: float, protagonist: str = "") -> Beat:
    text = ev.text or ""
    low = text.lower()
    types: List[str] = []
    reasons: List[str] = []
    intensity = hook = cliff = visual = 0.0

    lex = {k: _hits(text, v) for k, v in LEX.items()}
    if ev.kind in ("camera", "action"):
        if lex["violence"]:
            intensity += 0.45; visual += 0.5; hook += 0.45; types.append("violence")
            reasons.append(f"physical action: {', '.join(lex['violence'][:3])}")
        if lex["danger"]:
            intensity += 0.3; visual += 0.3; hook += 0.25; types.append("threat")
            reasons.append(f"danger image: {', '.join(lex['danger'][:3])}")
        if lex["reveal"]:
            intensity += 0.25; hook += 0.2; cliff += 0.2; types.append("revelation")
            reasons.append(f"reveal object/act: {', '.join(lex['reveal'][:3])}")
        if lex["shock"]:
            intensity += 0.2; cliff += 0.15; hook += 0.1; types.append("shock_reaction")
            reasons.append("shock reaction")
        if lex["entrance"]:
            intensity += 0.25; hook += 0.3; cliff += 0.2; types.append("entrance")
            reasons.append("unexpected entrance")
        if lex["romance"]:
            intensity += 0.2; visual += 0.2; types.append("romance"); reasons.append("romantic contact")
        if lex["rescue"]:
            intensity += 0.3; hook += 0.2; types.append("rescue"); reasons.append("rescue/protection")
        if lex["humiliation"]:
            intensity += 0.25; types.append("humiliation"); reasons.append("humiliation image")
        if lex["power"]:
            intensity += 0.2; types.append("power_reversal"); reasons.append("status/power image")
        if lex["suspense"]:
            cliff += 0.3; intensity += 0.1; types.append("suspense"); reasons.append("suspense cue")
        if lex["grief"]:
            intensity += 0.15; types.append("grief")
        if ev.kind == "camera":
            m = CAMERA_PUNCH.search(text)
            if m:
                visual += 0.25; reasons.append(f"framing: {m.group(1).lower()}")
            if CUT_BLACK.search(text):
                cliff += 0.5; reasons.append("scripted cut to black")
    elif ev.kind == "sfx":
        if HARD_SFX.search(text):
            hook += 0.35; intensity += 0.3; visual += 0.2; reasons.append("hard sound hit")
        if CLIFF_SFX.search(text):
            cliff += 0.55; intensity += 0.15; reasons.append("writer-marked cliffhanger/ominous sound")
    else:  # dialogue
        words = len(text.split())
        excl = text.count("!")
        quest = text.rstrip().endswith("?")
        delivery = (ev.delivery or "").lower()
        d_hits = [w for w in INTENSE_DELIVERY if w in delivery]
        s_hits = _hits(text, STAKES)
        punch = 1.0 if words <= 9 else (0.6 if words <= 16 else 0.3)
        intensity += 0.12 * min(len(s_hits), 3) + 0.12 * min(len(d_hits), 2) + 0.1 * min(excl, 2)
        hook += (0.12 * min(len(s_hits), 3) + 0.1 * min(len(d_hits), 2) + 0.12 * min(excl, 1)) * punch
        if s_hits:
            reasons.append(f"stakes words: {', '.join(s_hits[:3])}")
        if d_hits:
            reasons.append(f"delivery: {ev.delivery}")
        if THREAT.search(text):
            types.append("threat"); intensity += 0.3; hook += 0.3; cliff += 0.4; reasons.append("threat/ultimatum line")
            if re.search(r"\b(or|unless|if you)\b", low):
                types.append("ultimatum")
        if ACCUSE.search(text):
            types.append("accusation"); intensity += 0.25; hook += 0.3; reasons.append("accusation")
        if DEFY.search(text):
            types.append("defiance"); intensity += 0.2; hook += 0.15; cliff += 0.1; reasons.append("defiant line")
        if REVEAL_LINE.search(text):
            types.append("revelation"); intensity += 0.3; hook += 0.3; cliff += 0.35; reasons.append("revelation line")
        if quest:
            cliff += 0.3; reasons.append("ends on a question")
        if lex["romance"]:
            types.append("romance"); intensity += 0.1
        if lex["humiliation"]:
            types.append("humiliation"); intensity += 0.15
        if any(w in low for w in ("marry", "married", "wedding", "husband", "wife")) and ("betray" in low or "him" in low or "her" in low):
            types.append("betrayal") if ("not anymore" in low or "marrying me" in low or "changed my mind" in low) else None
        if any(w in delivery for w in ("mocking", "gloating", "smug", "condescending", "scornful", "cruel")):
            types.append("humiliation")
        if any(w in delivery for w in ("defiant", "unafraid", "dignified", "resolute", "fierce")):
            types.append("defiance")
        if ev.offscreen:
            cliff += 0.15; hook += 0.1; reasons.append("off-screen voice (unseen speaker)")
        if words <= 6 and (excl or quest):
            hook += 0.1
        if "confrontation" not in types and (ACCUSE.search(text) or THREAT.search(text) or d_hits):
            types.append("confrontation")

    # writer intent: last ~12% of an episode is the designed cliffhanger zone
    if rel_pos >= 0.88:
        cliff += 0.15
    # protagonist presence makes a beat legible to a stranger
    if protagonist and protagonist.lower() in low:
        intensity += 0.03

    clamp = lambda x: round(max(0.0, min(1.0, x)), 3)  # noqa: E731
    return Beat(event_id=ev.event_id, episode=ev.episode, intensity=clamp(intensity), hook_value=clamp(hook),
                cliff_value=clamp(cliff), visual_value=clamp(visual), types=sorted(set(t for t in types if t)),
                reasons=reasons, engine="rules")


def beat_map(episodes: List[Episode], protagonist: str = "") -> Dict[str, Beat]:
    out: Dict[str, Beat] = {}
    for ep in episodes:
        for ev in ep.events:
            rel = ev.start / ep.duration if ep.duration else 0
            out[ev.event_id] = score_event(ev, ep, rel, protagonist)
    return out
