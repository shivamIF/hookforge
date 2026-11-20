"""Editor decisions: a note-only save must never erase an approve/reject (regression for audit item B1)."""
from hookforge.feedback import FeedbackStore
from hookforge.models import PromoCandidate, Segment


def _c(cid):
    return PromoCandidate(candidate_id=cid, mode="single", runtime=30, angle="betrayal",
                          segments=[Segment(episode=1, start=0, end=30, first_event_id="a", last_event_id="b")])


def _latest(store, run, cid):
    return next(e for e in store.load() if e["run_id"] == run and e["candidate_id"] == cid)


def test_note_only_save_keeps_approval(tmp_path):
    st = FeedbackStore(tmp_path / "fb.json")
    st.add(_c("A"), "approve", ["great_hook"], "first note", run_id="r1")
    st.add(_c("A"), "neutral", [], "second note", run_id="r1")
    e = _latest(st, "r1", "A")
    assert e["decision"] == "approve" and e["note"] == "second note"


def test_note_only_save_keeps_rejection(tmp_path):
    st = FeedbackStore(tmp_path / "fb.json")
    st.add(_c("B"), "reject", ["weak_hook"], "", run_id="r1")
    st.add(_c("B"), "neutral", [], "explain later", run_id="r1")
    e = _latest(st, "r1", "B")
    assert e["decision"] == "reject" and e["note"] == "explain later"


def test_note_only_on_new_promo_stays_neutral(tmp_path):
    st = FeedbackStore(tmp_path / "fb.json")
    st.add(_c("C"), "neutral", [], "just a note", run_id="r1")
    e = _latest(st, "r1", "C")
    assert e["decision"] == "neutral" and e["reasons"] == [] and e["note"] == "just a note"


def test_reasons_preserved_unless_changed_and_other_entries_untouched(tmp_path):
    st = FeedbackStore(tmp_path / "fb.json")
    st.add(_c("A"), "reject", ["weak_hook", "spoiler"], "", run_id="r1")
    st.add(_c("A"), "approve", [], "", run_id="r2")            # same promo id, other project
    st.add(_c("D"), "approve", ["great_hook"], "", run_id="r1")  # other promo, same project
    st.add(_c("A"), "neutral", [], "note", run_id="r1")
    assert _latest(st, "r1", "A")["reasons"] == ["weak_hook", "spoiler"]
    st.add(_c("A"), "neutral", ["misleading"], "note 2", run_id="r1")   # explicitly changed reasons
    e = _latest(st, "r1", "A")
    assert e["decision"] == "reject" and e["reasons"] == ["misleading"] and e["note"] == "note 2"
    assert _latest(st, "r2", "A")["decision"] == "approve" and _latest(st, "r1", "D")["reasons"] == ["great_hook"]
    assert len(st.load()) == 3
