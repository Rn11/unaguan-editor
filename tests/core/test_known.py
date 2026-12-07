from cs2clipper.core import parse_text, state
from cs2clipper.core.known import KNOWN_FILE, KnownClips

OLD = "cs2_001:\n0:01\t0:03\ta\n0:10\t0:20\tb\ncs2_002:\n1:00\t1:10\tc\n"


def groups(text):
    return parse_text(text).groups


def test_first_run_marks_nothing_and_saves():
    k = KnownClips.load()
    assert k.first_run
    g = groups(OLD)
    assert k.new_clips(g) == set()
    assert k.remember(g)
    assert (state.state_dir() / KNOWN_FILE).exists()


def test_new_clip_detected_robust_against_moved_lines():
    KnownClips.load().remember(groups(OLD))
    # Leerzeilen, Kommentar geändert, Reihenfolge der Abschnitte getauscht, Name anders geschrieben
    text = ("cs2-002:\n\n1:00\t1:10\tanderer Kommentar\n1:30\t1:40\tneu1\n\n"
            "cs2_001:\n0:01\t0:03\ta\n0:05\t0:08\tneu2\n0:10\t0:20\tb\n"
            "cs2_003:\n0:01\t0:02\tneu3\n")
    k = KnownClips.load()
    assert not k.first_run
    g = groups(text)
    new = {c.comment for gr in g for c in gr.clips if id(c) in k.new_clips(g)}
    assert new == {"neu1", "neu2", "neu3"}


def test_baseline_stays_during_session_and_mark_all_seen():
    KnownClips.load().remember(groups(OLD))
    k = KnownClips.load()
    g = groups(OLD + "0:30\t0:40\tneu\n")
    assert len(k.new_clips(g)) == 1
    k.remember(g)                      # erneutes Einlesen im selben Lauf
    assert len(k.new_clips(g)) == 1    # bleibt neu bis zum nächsten Start
    assert len(KnownClips.load().new_clips(g)) == 0
    k.mark_all_seen(g)
    assert k.new_clips(g) == set()


def test_corrupt_or_unwritable_state_is_harmless(tmp_path, monkeypatch):
    d = state.state_dir()
    d.mkdir(parents=True)
    (d / KNOWN_FILE).write_text("{kaputt", encoding="utf-8")
    assert KnownClips.load().first_run
    (d / KNOWN_FILE).write_text('{"version": 1, "clips": [1, "cs2_001|1|3"]}', encoding="utf-8")
    k = KnownClips.load()
    assert k.baseline == {"cs2_001|1|3"}
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    monkeypatch.setenv("CS2CLIPPER_STATE_DIR", str(blocker / "sub"))
    assert KnownClips.load().remember(groups(OLD)) is False


def test_settings_roundtrip():
    assert state.get_setting("x", 5) == 5
    assert state.set_setting("x", False)
    assert state.get_setting("x", 5) is False
