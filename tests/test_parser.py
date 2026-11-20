"""Parser + timing tests. Use only the bundled original sample and inline fixtures —
never the confidential input pack (CI must run without it)."""
from pathlib import Path

import pytest

from hookforge.ingest.parser import canonical_speaker, fmt_ts, parse_series, parse_ts

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "the_night_nurse"

EP = """EPISODE NUMBER: Episode {n}
EPISODE LOGLINE: Test logline {n}.
CONTINUITY NOTES: none

--- SCRIPT START ---

SCENE 01
Scene heading: INT. ROOM – NIGHT
Scene start: 00:00.00
Scene end: 00:30.00

**CAMERA:**
Start: (00:00.00) | End: (00:10.00)
Close-up on Ana.

**ANA (Furious):**
Start: (00:01.00) | End: (00:03.50)
"You lied to me!"

**ACTION:**
Start: (00:04.00) | End: (00:09.00)
Ana slaps him.

**LADY ANA (O.S.) (Cold):**
Start: (00:10.00) | End: (00:12.00)
"Never again."

**CAMERA:**
Start: (00:10.00) | End: (00:30.00)
Wide shot.

--- SCRIPT END ---
"""


def test_timestamp_conversion():
    assert parse_ts("00:00.00") == 0.0
    assert parse_ts("01:02.50") == 62.5
    assert parse_ts("1:01:02.5") == 3662.5
    assert fmt_ts(62.5) == "01:02.50"


def test_sample_series_parses_cleanly():
    s = parse_series(SAMPLE)
    assert s.title == "The Night Nurse"
    assert [e.number for e in s.episodes] == [1, 2, 3]
    assert not [i for i in s.issues if i.severity == "error"]
    ep2 = s.episode(2)                       # upper-case header variant
    assert ep2.scenes[0].heading.startswith("INT. ROOM 9")
    assert ep2.scenes[0].end == 65.0


def test_event_ids_stable_and_unique():
    a, b = parse_series(SAMPLE), parse_series(SAMPLE)
    ids_a = [e.event_id for ep in a.episodes for e in ep.events]
    assert ids_a == [e.event_id for ep in b.episodes for e in ep.events]
    assert len(ids_a) == len(set(ids_a))
    assert a.input_id == b.input_id


def test_block_fields(tmp_path):
    (tmp_path / "episode-001.txt").write_text(EP.format(n=1))
    s = parse_series(tmp_path)
    evs = s.episodes[0].events
    kinds = [e.kind for e in evs]
    assert kinds.count("camera") == 2 and kinds.count("dialogue") == 2 and kinds.count("action") == 1
    d = [e for e in evs if e.kind == "dialogue"]
    assert d[0].text == "You lied to me!" and d[0].delivery == "Furious" and d[0].speaker == "Ana"
    assert d[1].offscreen and d[1].delivery == "Cold"
    assert d[1].speaker == "Ana"          # 'LADY ANA' collapses because bare 'ANA' is also used as a label


def test_title_not_stripped_without_evidence():
    assert canonical_speaker("LADY IN RED COAT", {"LADY IN RED COAT"}) == "Lady In Red Coat"
    assert canonical_speaker("LADY ASHFORD", {"LADY ASHFORD", "LORD ASHFORD"}) == "Lady Ashford"


def test_defects_are_reported_not_hidden(tmp_path):
    bad = EP.format(n=2).replace("Start: (00:04.00) | End: (00:09.00)", "Start: (00:09.00) | End: (00:04.00)")
    bad = bad.replace("Start: (00:10.00) | End: (00:12.00)\n", "")
    (tmp_path / "episode-002.txt").write_text(bad)
    (tmp_path / "episode-004.txt").write_text(EP.format(n=4))
    (tmp_path / "episode-005.txt").write_text("")
    s = parse_series(tmp_path)
    codes = {i.code for i in s.issues}
    assert {"non_positive_duration", "missing_timestamp", "missing_episode", "empty_file"} <= codes
    assert [e.number for e in s.episodes] == [2, 4]


def test_zip_input(tmp_path):
    import zipfile
    z = tmp_path / "pack.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in SAMPLE.glob("*.txt"):
            zf.write(f, f"The Night Nurse/{f.name}")
        zf.writestr("__MACOSX/._junk.txt", "x")
    s = parse_series(z)
    assert len(s.episodes) == 3 and s.title == "The Night Nurse"
