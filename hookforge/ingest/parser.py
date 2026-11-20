"""Deterministic screenplay parser.

Reads a .zip, a folder, or individual .txt files in the Kuku screenplay format and
produces a `Series` with stable event IDs and explicit parse issues. No model is
involved here: timestamps must come from the input, never from a model.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple, Union

from ..models import Episode, Event, ParseIssue, Scene, Series

TS = r"(\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?"
RE_TIMING = re.compile(r"^start:\s*\(\s*(?P<s>" + TS + r")\s*\)\s*\|\s*end:\s*\(\s*(?P<e>" + TS + r")\s*\)\s*$", re.I)
RE_LABEL = re.compile(r"^\*\*(?P<label>[^*]+?):\*\*\s*$")
RE_SCENE = re.compile(r"^scene\s+(?P<n>\d+)\s*$", re.I)
RE_HEADER = re.compile(r"^(?P<key>episode number|episode logline|continuity notes|scene heading|scene start|scene end)\s*:\s*(?P<val>.*)$", re.I)
RE_FILE_EP = re.compile(r"episode[-_ ]?0*(\d+)", re.I)
RE_FILE_ID = re.compile(r"Episode\s+(\d{4,})", re.I)

STRUCTURAL = {"camera": "camera", "action": "action", "sound fx": "sfx", "sfx": "sfx", "sound": "sfx"}
TITLES = ("LADY ", "LORD ", "SIR ", "THE ", "DAME ", "MISTER ", "MR. ", "MRS. ", "MISS ")
OFFSCREEN = re.compile(r"\((O\.S\.|V\.O\.|O\.C\.|CONT'D)\)", re.I)


def parse_ts(value: str) -> float:
    """'01:02.50' -> 62.5 ; '1:01:02.5' -> 3662.5 (episode-relative seconds)."""
    parts = value.strip().split(":")
    secs = 0.0
    for p in parts:
        secs = secs * 60 + float(p)
    return round(secs, 3)


def fmt_ts(seconds: float) -> str:
    m, s = divmod(max(seconds, 0.0), 60)
    return f"{int(m):02d}:{s:05.2f}"


def _title(name: str) -> str:
    return " ".join(w.capitalize() if not w.startswith("'") else w for w in name.split())


def canonical_speaker(label: str, known_labels: Optional[set] = None) -> str:
    """Normalise a speaker label. A leading title ('LADY ANA') is dropped only
    when the bare name is itself used as a label somewhere in the series
    ('ANA'); otherwise 'LADY ASHFORD' and 'LORD ASHFORD' would merge, and
    'LADY IN RED COAT' would become 'In Red Coat'."""
    name = OFFSCREEN.sub("", label).strip().upper()
    if known_labels:
        for t in TITLES:
            if name.startswith(t) and name[len(t):] in known_labels:
                name = name[len(t):]
                break
    return _title(name)


def _split_label(label: str) -> Tuple[str, Optional[str], bool]:
    """'MATRIARCH (O.S.) (Firm)' -> ('MATRIARCH', 'Firm', True)."""
    offscreen = bool(OFFSCREEN.search(label))
    clean = OFFSCREEN.sub("", label).strip()
    groups = re.findall(r"\(([^()]*)\)", clean)
    name = re.sub(r"\([^()]*\)", "", clean).strip()
    delivery = ", ".join(g.strip() for g in groups if g.strip()) or None
    return name, delivery, offscreen


# --------------------------------------------------------------------------- input discovery

def read_inputs(source: Union[str, Path, bytes, Iterable[Tuple[str, bytes]]]) -> List[Tuple[str, str]]:
    """Return [(file_name, text)] for every screenplay .txt found."""
    files: List[Tuple[str, bytes]] = []
    if isinstance(source, (bytes, bytearray)):
        files = _from_zip(bytes(source))
    elif isinstance(source, (str, Path)):
        p = Path(source)
        if p.is_dir():
            files = [(str(f.relative_to(p)), f.read_bytes()) for f in sorted(p.rglob("*.txt"))]
        elif p.suffix.lower() == ".zip":
            files = _from_zip(p.read_bytes())
        else:
            files = [(p.name, p.read_bytes())]
    else:
        for name, data in source:
            if name.lower().endswith(".zip"):
                files.extend(_from_zip(data))
            else:
                files.append((name, data))
    out = []
    for name, data in files:
        base = Path(name).name
        if not base.lower().endswith(".txt") or base.startswith(("._", ".")) or "__MACOSX" in name:
            continue
        out.append((name, data.decode("utf-8-sig", errors="replace")))
    return out


def _from_zip(data: bytes) -> List[Tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [(i.filename, zf.read(i)) for i in zf.infolist() if not i.is_dir()]


# --------------------------------------------------------------------------- episode parser

def parse_episode(name: str, text: str, issues: List[ParseIssue]) -> Optional[Episode]:
    lines = text.splitlines()
    ep_no: Optional[int] = None
    m_id = RE_FILE_ID.search(name)
    ep = Episode(number=0, source_file=Path(name).name, source_id=m_id.group(1) if m_id else None)

    def issue(sev, code, msg, ln=0):
        issues.append(ParseIssue(episode=ep_no, file=ep.source_file, line_no=ln, severity=sev, code=code, message=msg))

    scene: Optional[Scene] = None
    pending: Optional[dict] = None   # block being assembled
    events: List[Event] = []

    def flush():
        nonlocal pending
        if pending is None:
            return
        b = pending
        pending = None
        body = " ".join(t.strip() for t in b["text"] if t.strip()).strip()
        if b.get("start") is None:
            issue("error", "missing_timestamp", f"Block '{b['label']}' has no Start/End line; dropped.", b["line"])
            return
        if not body:
            issue("warning", "empty_block", f"Block '{b['label']}' has no text.", b["line"])
        if b["end"] <= b["start"]:
            issue("error", "non_positive_duration", f"Block '{b['label']}' ends ({b['end']}) at/before start ({b['start']}); dropped.", b["line"])
            return
        sc = scene
        if sc is None:
            issue("warning", "event_outside_scene", "Event before first SCENE marker; assigned to scene 1.", b["line"])
        kind = b["kind"]
        if kind == "dialogue" and body.startswith('"') and body.endswith('"') and len(body) >= 2:
            body = body[1:-1]
        if kind == "sfx":
            body = body.strip("[]")
        scene_no = sc.number if sc else 1
        ev = Event(
            event_id="", episode=0, scene=scene_no, index=0, kind=kind, start=b["start"], end=b["end"], text=body,
            speaker_raw=b.get("speaker_raw"), speaker=b.get("speaker"), delivery=b.get("delivery"),
            offscreen=b.get("offscreen", False), line_no=b["line"],
        )
        events.append(ev)
        if sc is not None:
            if ev.start < sc.start - 0.3 or ev.end > sc.end + 0.6:
                issue("warning", "event_outside_scene_bounds",
                      f"Event at line {b['line']} ({ev.start}-{ev.end}) falls outside scene {sc.number} bounds ({sc.start}-{sc.end}).", b["line"])

    in_script = False
    for i, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            if pending is not None and pending.get("start") is not None and pending["text"]:
                flush()
            continue
        if line.startswith("--- SCRIPT START"):
            in_script = True
            continue
        if line.startswith("--- SCRIPT END"):
            flush()
            in_script = False
            continue
        h = RE_HEADER.match(line)
        if h:
            key, val = h.group("key").lower(), h.group("val").strip()
            if key == "episode number":
                m = re.search(r"(\d+)", val)
                ep_no = int(m.group(1)) if m else None
            elif key == "episode logline":
                ep.logline = val
            elif key == "continuity notes":
                ep.continuity = val
            elif key == "scene heading" and scene is not None:
                scene.heading = val
            elif key in ("scene start", "scene end") and scene is not None:
                try:
                    t = parse_ts(val)
                except ValueError:
                    issue("error", "bad_scene_time", f"Unparseable {key}: '{val}'", i)
                    continue
                if key == "scene start":
                    scene.start = t
                else:
                    scene.end = t
            continue
        sm = RE_SCENE.match(line)
        if sm:
            flush()
            scene = Scene(episode=0, number=int(sm.group("n")), heading="", start=-1, end=-1)
            ep.scenes.append(scene)
            continue
        if line.lower().startswith("actions and dialogue"):
            continue
        lm = RE_LABEL.match(line)
        if lm:
            flush()
            label = lm.group("label").strip()
            kind = STRUCTURAL.get(label.lower())
            pending = {"label": label, "kind": kind or "dialogue", "start": None, "end": None, "text": [], "line": i}
            if kind is None:
                name, delivery, off = _split_label(label)
                pending.update(speaker_raw=name, speaker=canonical_speaker(name), delivery=delivery, offscreen=off)
            continue
        tm = RE_TIMING.match(line)
        if tm:
            if pending is None:
                issue("warning", "orphan_timestamp", "Timestamp line without a block label; ignored.", i)
                continue
            if pending.get("start") is not None:
                issue("warning", "duplicate_timestamp", "Second timestamp line in one block; keeping first.", i)
                continue
            pending["start"], pending["end"] = parse_ts(tm.group("s")), parse_ts(tm.group("e"))
            continue
        if line.lower().startswith("start:"):
            issue("error", "bad_timestamp", f"Unrecognised timestamp format: '{line[:60]}'", i)
            continue
        if pending is not None:
            pending["text"].append(line)
        elif in_script:
            issue("info", "stray_text", f"Text outside any block ignored: '{line[:50]}'", i)
    flush()

    if ep_no is None:
        m = RE_FILE_EP.search(Path(name).name)
        ep_no = int(m.group(1)) if m else None
        issue("warning", "missing_episode_number", "EPISODE NUMBER header missing; taken from file name.")
    if ep_no is None:
        issue("error", "unknown_episode", "Cannot determine the episode number; file skipped.")
        return None
    ep.number = ep_no
    for it in issues:
        if it.file == ep.source_file and it.episode is None:
            it.episode = ep_no
    if not ep.logline:
        issue("warning", "missing_logline", "No EPISODE LOGLINE.")
    if not ep.scenes:
        issue("warning", "no_scenes", "No SCENE markers; synthesised one scene spanning all events.")
        ep.scenes.append(Scene(episode=ep_no, number=1, heading="(none)", start=0.0, end=max((e.end for e in events), default=0.0)))

    # scene sanity + continuity
    prev_end = None
    for sc in ep.scenes:
        sc.episode = ep_no
        if sc.start < 0 or sc.end < 0:
            issue("warning", "scene_missing_bounds", f"Scene {sc.number} lacks start/end; inferred from its events.")
            evs = [e for e in events if e.scene == sc.number]
            sc.start = min((e.start for e in evs), default=0.0) if sc.start < 0 else sc.start
            sc.end = max((e.end for e in evs), default=sc.start) if sc.end < 0 else sc.end
        if prev_end is not None and abs(sc.start - prev_end) > 0.05:
            issue("warning", "scene_discontinuity", f"Scene {sc.number} starts at {sc.start} but previous scene ended at {prev_end}.")
        prev_end = sc.end

    events.sort(key=lambda e: (e.start, {"camera": 0, "action": 1, "dialogue": 2, "sfx": 3}[e.kind], e.line_no))
    for idx, ev in enumerate(events):
        ev.episode = ep_no
        ev.index = idx
        ev.event_id = f"E{ep_no:03d}-S{ev.scene:02d}-B{idx:03d}"
    for sc in ep.scenes:
        sc.event_ids = [e.event_id for e in events if e.scene == sc.number]
    ep.events = events
    ep.duration = max([sc.end for sc in ep.scenes] + [e.end for e in events] + [0.0])

    # camera tiling check: shots should be consecutive (gaps = undescribed footage)
    cams = [e for e in events if e.kind == "camera"]
    for a, b in zip(cams, cams[1:]):
        if b.start - a.end > 0.5:
            issue("info", "camera_gap", f"{b.start - a.end:.1f}s with no camera description between {fmt_ts(a.end)} and {fmt_ts(b.start)}.", b.line_no)
        elif a.end - b.start > 0.5:
            issue("info", "camera_overlap", f"Camera shots overlap by {a.end - b.start:.1f}s at {fmt_ts(b.start)}.", b.line_no)
    return ep


def resolve_aliases(series: Series) -> None:
    """Deterministic alias pass: 'Lady Mara' and 'Mara' already collapse via
    title stripping. Extra aliases (e.g. 'Lady In Red Coat' -> 'Mara') can only
    come from story understanding and are applied later from the Story Bible."""
    labels = {e.speaker_raw.upper() for ep in series.episodes for e in ep.events if e.speaker_raw}
    for ep in series.episodes:
        for ev in ep.events:
            if ev.speaker_raw:
                ev.speaker = canonical_speaker(ev.speaker_raw, labels)
            if ev.speaker and ev.speaker in series.speaker_aliases:
                ev.speaker = series.speaker_aliases[ev.speaker]


def parse_series(source, title: Optional[str] = None) -> Series:
    files = read_inputs(source)
    issues: List[ParseIssue] = []
    h = hashlib.sha256()
    for name, text in sorted(files):
        h.update(Path(name).name.encode())
        h.update(text.encode())
    episodes: Dict[int, Episode] = {}
    for name, text in sorted(files):
        if not text.strip():
            issues.append(ParseIssue(file=Path(name).name, severity="error", code="empty_file",
                                     message="File is empty; skipped."))
            continue
        ep = parse_episode(name, text, issues)
        if ep is None:
            continue
        if ep.number in episodes:
            issues.append(ParseIssue(episode=ep.number, file=ep.source_file, severity="error", code="duplicate_episode",
                                     message=f"Episode {ep.number} appears twice; keeping {episodes[ep.number].source_file}."))
            continue
        episodes[ep.number] = ep
    eps = [episodes[k] for k in sorted(episodes)]
    if eps:
        expected = set(range(eps[0].number, eps[-1].number + 1))
        for missing in sorted(expected - set(episodes)):
            issues.append(ParseIssue(episode=missing, file="-", severity="warning", code="missing_episode",
                                     message=f"Episode {missing} is missing from the input."))
    if not files:
        issues.append(ParseIssue(file="-", severity="error", code="no_input", message="No .txt screenplay files found."))
    if title is None and isinstance(source, (str, Path)) and Path(source).is_dir():
        sub = [d for d in Path(source).iterdir() if d.is_dir() and not d.name.startswith((".", "__"))]
        title = sub[0].name if len(sub) == 1 else Path(source).name.replace("_", " ").title()
    if title is None:
        dirs = {Path(n).parent.name for n, _ in files if Path(n).parent.name}
        title = dirs.pop() if len(dirs) == 1 else "Untitled series"
    series = Series(title=title, input_id=h.hexdigest()[:16], episodes=eps, issues=issues)
    resolve_aliases(series)
    return series
