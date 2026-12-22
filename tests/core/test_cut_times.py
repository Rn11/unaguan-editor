from types import SimpleNamespace as NS

from cs2clipper.core import state
from cs2clipper.core.cut_times import CUT_TIMES_FILE, CutTimes


def clip(start, end):
    return NS(start=start, end=end)


def test_unknown_file_is_adopted_then_change_is_found_after_restart(tmp_path):
    f = tmp_path / "a.mkv"
    assert CutTimes.load().check([(f, clip(2, 4))]) == {}
    c = clip(2, 6)
    assert CutTimes.load().check([(f, c)]) == {id(c): (2, 4)}
    assert CutTimes.load().check([(f, clip(2, 4))]) == {}       # zurückgeändert


def test_overwrite_replaces_and_version_adds(tmp_path):
    f, v2 = tmp_path / "a.mkv", tmp_path / "a_fassung2.mkv"
    t = CutTimes.load()
    t.cut(f, clip(2, 4))
    t.cut(v2, clip(2, 6), f)
    assert t.check([(f, clip(2, 6))]) == t.check([(f, clip(2, 4))]) == {}   # beide Fassungen gibt es
    t.cut(f, clip(2, 7), f)
    c = clip(2, 4)
    assert CutTimes.load().check([(f, c)]) == {id(c): (2, 7)}


def test_broken_state_is_ignored(tmp_path):
    f = tmp_path / "a.mkv"
    for files in ([1], {"x": 3, "y": [[1]], "z": [["a", 2]]}):
        state.write_json(CUT_TIMES_FILE, {"version": 1, "files": files})
        assert CutTimes.load().check([(f, clip(2, 4))]) == {}
    (state.state_dir() / CUT_TIMES_FILE).write_text("{kaputt", encoding="utf-8")
    assert CutTimes.load().files == {}
