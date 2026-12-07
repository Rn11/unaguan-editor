from pathlib import Path

from cs2clipper.gui import backend as b
from tests.gui.conftest import NOTES


def groups():
    return b.parse_text(NOTES).groups


def test_name_match_wins():
    g = groups()
    cands = b.candidates_for(Path("x/cs2_002.mkv"), 12.0, g)
    assert cands[0].group.name == "cs2_002"
    assert "genau" in cands[0].reason


def test_typo_name_normalized_and_matched():
    cands = b.candidates_for(Path("cs2_003.mp4"), 12.0, groups())
    assert cands[0].group.name == "cs2_003"


def test_plausibility_rejects_too_long_times():
    g = [x for x in groups() if x.name == "cs2_lang"]
    cands = b.candidates_for(Path("cs2_lang.mkv"), 12.0, g)
    assert cands and cands[0].score < 50
    assert "Video nur" in cands[0].reason


def test_assign_unknown_has_no_choice_and_groups_used_once():
    vids = [Path("cs2_001.mkv"), Path("cs2_002.mkv"), Path("aufnahme_unbekannt.mkv")]
    infos = {v: b.MediaInfo(v, 12.0) for v in vids}
    res = {a.video.name: a for a in b.assign(vids, infos, groups())}
    assert res["cs2_001.mkv"].chosen.name == "cs2_001"
    assert res["cs2_002.mkv"].chosen.name == "cs2_002"
    assert res["aufnahme_unbekannt.mkv"].chosen is None


def test_plan_skips_starred_unless_enabled(tmp_path):
    vids = [tmp_path / "cs2_001.mkv", tmp_path / "cs2_002.mkv"]
    infos = {v: b.MediaInfo(v, 12.0) for v in vids}
    a = b.assign(vids, infos, groups())
    plan = b.plan_cuts(a, b.CutOptions())
    assert {j.group.name for j in plan.jobs} == {"cs2_002"}
    assert any("Stern" in s for s in plan.skipped)
    assert any("Ende liegt vor dem Start" in s for s in plan.skipped)
    plan2 = b.plan_cuts(a, b.CutOptions(include_starred=True, include_maybe=False))
    assert {j.group.name for j in plan2.jobs} == {"cs2_001", "cs2_002"}
    assert not any(j.clip.optional for j in plan2.jobs)


def test_plan_paths_and_buffers(tmp_path):
    v = tmp_path / "cs2_002.mkv"
    a = b.assign([v], {v: b.MediaInfo(v, 12.0)}, groups())
    jobs = b.plan_cuts(a, b.CutOptions(buffer=1, buffer_approx=3)).jobs
    first = jobs[0]
    assert first.output.parent == tmp_path / "clips" / "cs2_002"
    assert first.start == 1 and first.duration == (4 + 3) - 1
    maybe = [j for j in jobs if j.clip.optional][0]
    assert maybe.output.parent.name == "vielleicht"


def test_probe_and_cut(video_dir, tmp_path):
    v = video_dir / "cs2_002.mkv"
    info = b.probe(v)
    assert 11 < info.duration < 13
    assert len(info.audio_tracks) == 2 and "Discord" in info.audio_tracks[1]
    a = b.assign([v], {v: info}, groups())
    opts = b.CutOptions()
    jobs = b.plan_cuts(a, opts, tmp_path / "out").jobs
    st, msg = b.run_job(jobs[0], opts)
    assert st == "neu", msg
    out = b.probe(jobs[0].output)
    assert len(out.audio_tracks) == 2, "alle Tonspuren müssen erhalten bleiben"
    assert b.run_job(jobs[0], opts)[0] == "vorhanden"


def test_probe_missing_file_reports_error(ffmpeg_ok, tmp_path):
    info = b.probe(tmp_path / "gibtsnicht.mkv")
    assert info.error and info.duration is None
