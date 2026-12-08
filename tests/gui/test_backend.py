from pathlib import Path

from cs2clipper.gui import backend as b
from tests.gui.conftest import NOTES


def groups():
    return b.parse_text(NOTES).groups


def infos(paths, dur=12.0):
    return {p: b.MediaInfo(p, dur) for p in paths}


def test_name_match_wins():
    vids = [Path("x/cs2_002.mkv")]
    a = b.assign(vids, infos(vids), groups())[0]
    assert a.chosen.name == "cs2_002"
    assert a.candidates[0].group.name == "cs2_002"


def test_typo_name_normalized_and_matched():
    vids = [Path("cs2_003.mp4")]
    assert b.assign(vids, infos(vids), groups())[0].chosen.name == "cs2_003"


def test_plausibility_rejects_too_long_times():
    g = [x for x in groups() if x.name == "cs2_lang"]
    vids = [Path("cs2_lang.mkv")]
    a = b.assign(vids, infos(vids), g)[0]
    assert a.warnings and "Video ist nur" in a.warnings[0]
    assert not b.candidates_for(a.video_file, g), "zu kurzes Video ist kein Kandidat"


def test_assign_unknown_and_starred():
    vids = [Path("cs2_001.mkv"), Path("cs2_002.mkv"), Path("aufnahme_unbekannt.mkv")]
    res = {a.video.name: a for a in b.assign(vids, infos(vids), groups())}
    assert res["cs2_001.mkv"].chosen.name == "cs2_001"   # Stern-Gruppe wird zugeordnet, Schneiden filtert
    assert res["cs2_002.mkv"].chosen.name == "cs2_002"
    assert res["aufnahme_unbekannt.mkv"].chosen is None


def test_plan_skips_starred_unless_enabled(tmp_path):
    vids = [tmp_path / "cs2_001.mkv", tmp_path / "cs2_002.mkv"]
    a = b.assign(vids, infos(vids), groups())
    plan = b.plan_cuts(a, b.CutOptions())
    assert {j.group.name for j in plan.jobs} == {"cs2_002"}
    assert any("Stern" in s for s in plan.skipped)
    assert any("Clip 3" in s for s in plan.skipped), plan.skipped  # Ende vor Start
    plan2 = b.plan_cuts(a, b.CutOptions(include_starred=True, include_optional=False))
    assert {j.group.name for j in plan2.jobs} == {"cs2_001", "cs2_002"}
    assert not any(j.clip.optional for j in plan2.jobs)


def test_plan_paths_and_buffers(tmp_path):
    v = tmp_path / "cs2_002.mkv"
    a = b.assign([v], infos([v]), groups())
    jobs = b.plan_cuts(a, b.CutOptions(buffer=1, buffer_approx=3)).jobs
    first = jobs[0]
    assert first.output.parent == tmp_path / "clips" / "cs2_002"
    assert first.start == 1 and first.duration == (4 + 3) - 1
    maybe = [j for j in jobs if j.clip.optional][0]
    assert maybe.output.parent == first.output.parent and "_vielleicht" in maybe.output.name


def test_probe_and_cut(video_dir, tmp_path):
    v = video_dir / "cs2_002.mkv"
    info = b.probe(v)
    assert 11 < info.duration < 13 and info.audio_streams == 2
    a = b.assign([v], {v: info}, groups())
    opts = b.CutOptions(output_root=tmp_path / "out")
    jobs = b.plan_cuts(a, opts).jobs
    st, msg = b.run_job(jobs[0], opts)
    assert st == "neu", msg
    assert b.probe(jobs[0].output).audio_streams == 2, "alle Tonspuren müssen erhalten bleiben"
    assert b.run_job(jobs[0], opts)[0] == "vorhanden"
    assert b.plan_cuts(a, opts).existing == 1


def test_probe_missing_file_reports_error(ffmpeg_ok, tmp_path):
    info = b.probe(tmp_path / "gibtsnicht.mkv")
    assert info.error and info.duration is None


def test_ambiguous_marked_when_core_needs_choice():
    g = b.parse_text("cs2_010:\n0:01 0:05 a\n").groups
    vids = [Path("cs2_010 (1).mkv"), Path("cs2_010 (2).mkv")]
    res = b.assign(vids, infos(vids), g)
    assert all(a.chosen is None for a in res)
    assert any(a.ambiguous for a in res)
    assert res[0].candidates and res[0].candidates[0].group.name == "cs2_010"
