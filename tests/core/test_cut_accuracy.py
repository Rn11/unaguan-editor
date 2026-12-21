"""Messtests: Schneidet die App wirklich den richtigen Abschnitt, mit synchronem Ton?

Quellvideos mit eingebrannter Frame-Nummer und Piepsern an bekannten Zeitpunkten
auf mehreren Tonspuren (siehe avmeasure.py). Gemessen wird, welche Quellbilder
im Clip landen und ob jeder Piepser zur richtigen Bildzeit erklingt.
"""
from __future__ import annotations

import pytest

from cs2clipper.core import cutting as C
from cs2clipper.core.matching import VideoFile
from cs2clipper.core.notes import parse_text

from . import avmeasure as av
from .conftest import FFMPEG, FFPROBE, needs_ffmpeg

pytestmark = needs_ffmpeg

# name, Codec, Endung, fps, GOP (Bilder), Tonspuren – wie OBS-Aufnahmen
SOURCES = {
    "h264_mkv_obsauto": ("libx264", ".mkv", 30, 250, 3),   # OBS "Keyframe-Intervall 0" ~ 250 Bilder
    "h264_mp4_gop2s": ("libx264", ".mp4", 30, 60, 2),
    "hevc_mp4_60fps": ("libx265", ".mp4", 60, 240, 2),
    "hevc_mkv_gop2s": ("libx265", ".mkv", 60, 120, 1),
}
CUTS = [(10.0, 15.0), (12.3, 16.9), (0.0, 3.0), (17.0, 20.0)]
SYNC_MS = 5.0


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    d = tmp_path_factory.mktemp("accuracy")
    out = {}
    for name, (vc, ext, fps, gop, tracks) in SOURCES.items():
        p = d / (name + ext)
        av.make_source(FFMPEG, p, seconds=20, fps=fps, gop=gop, vcodec=vc, audio_tracks=tracks)
        out[name] = (p, fps, tracks)
    return out


@pytest.fixture(autouse=True)
def cpu_encoder(monkeypatch):
    # In CI gibt es keine Grafikkarte; die GPU-Erkennung testet test_gpu_fallback.
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "libx264")


def _cut(src, tmp_path, start, end, mode):
    path, fps, tracks = src
    out = tmp_path / f"clip_{mode}_{start}{path.suffix}"
    job = C.CutJob(None, None, path, out, start, end - start, False)
    r = C.run_job(job, FFMPEG, C.CutOptions(mode=mode))
    assert r.ok, r.error
    return r, av.measure(FFMPEG, FFPROBE, job.output, fps)


def _common(m, tracks, fps):
    assert m.audio_tracks == tracks, "Tonspuren verloren"
    assert m.unreadable == 0
    assert all(b > 0 for b in m.beeps), f"Piepser fehlen: {m.beeps}"
    assert max(m.sync_ms) <= SYNC_MS, f"Ton nicht synchron: {m.sync_ms} ms"
    # Ton beginnt mit dem Bild (keine stumme Lücke am Anfang)
    assert m.audio_late_ms <= 1000 / fps + 25, m.audio_cover


@pytest.mark.parametrize("name", list(SOURCES))
@pytest.mark.parametrize("start,end", CUTS)
def test_accurate_is_frame_exact(sources, tmp_path, name, start, end):
    _, fps, tracks = sources[name]
    r, m = _cut(sources[name], tmp_path, start, end, C.MODE_ACCURATE)
    frame = 1 / fps
    assert r.accurate
    assert abs(m.first_src - start) < frame / 2, f"Start {m.first_src} statt {start}"
    assert abs(m.last_src + frame - end) < frame / 2 + 1e-6, f"Ende {m.last_src + frame} statt {end}"
    assert m.frames_missing == 0
    _common(m, tracks, fps)


@pytest.mark.parametrize("name", list(SOURCES))
@pytest.mark.parametrize("start,end", CUTS)
def test_copy_starts_at_reported_keyframe(sources, tmp_path, name, start, end):
    _, fps, tracks = sources[name]
    r, m = _cut(sources[name], tmp_path, start, end, C.MODE_COPY)
    frame = 1 / fps
    assert not r.accurate
    assert r.preroll is not None
    # beginnt genau am Keyframe davor – und die App weiß, wie viel früher
    assert abs((start - m.first_src) - r.preroll) < frame / 2, (m.first_src, r.preroll)
    assert r.preroll <= SOURCES[name][3] / fps + 1e-6
    assert -frame / 2 < m.last_src + frame - end < 0.25, f"Ende {m.last_src + frame} statt {end}"
    _common(m, tracks, fps)


@pytest.mark.parametrize("name", list(SOURCES))
@pytest.mark.parametrize("start,end", CUTS)
def test_auto_never_starts_more_than_max_preroll_early(sources, tmp_path, name, start, end):
    _, fps, tracks = sources[name]
    r, m = _cut(sources[name], tmp_path, start, end, C.MODE_AUTO)
    assert start - m.first_src <= 1.0 + 1 / fps / 2, f"{start - m.first_src:.3f} s zu früh"
    assert m.last_src + 1 / fps - end < 0.25
    if r.accurate:
        assert "Keyframe" in r.note
    _common(m, tracks, fps)


def test_notes_to_clip_with_buffers(sources, tmp_path):
    """Ganze Kette: Notiz -> Plan (Puffer 1 s / ~ 3 s) -> Clip -> gemessene Quellzeiten."""
    path, fps, tracks = sources["h264_mkv_obsauto"]
    doc = parse_text("cs2_001:\n0:10  0:14  normal\n0:12~  0:15  ungefaehr\n0:17 0:25 ueber das ende\n")
    vf = VideoFile(path, 20.0)
    opts = C.CutOptions(accurate=True, output_root=tmp_path)
    plan = C.plan_group(doc.groups[0], vf, opts)
    assert len(plan.jobs) == 3 and not plan.skipped
    expect = [(9.0, 15.0), (9.0, 16.0), (16.0, 20.0)]
    assert "hinter Videoende" in plan.jobs[2].warnings[0]
    for job, (s, e) in zip(plan.jobs, expect):
        r = C.run_job(job, FFMPEG, opts)
        assert r.ok, r.error
        m = av.measure(FFMPEG, FFPROBE, job.output, fps)
        assert abs(m.first_src - s) < 1 / fps / 2
        assert abs(m.last_src + 1 / fps - e) < 1 / fps / 2 + 1e-6
        _common(m, tracks, fps)


def test_gpu_fallback(sources, tmp_path, monkeypatch):
    """Versagt der GPU-Encoder (z.B. keine NVIDIA-Karte), wird mit libx264 wiederholt."""
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "h264_nvenc")
    path, fps, tracks = sources["h264_mp4_gop2s"]
    job = C.CutJob(None, None, path, tmp_path / "gpu.mp4", 5.0, 2.0, True)
    r = C.run_job(job, FFMPEG, C.CutOptions())
    assert r.ok, r.error
    m = av.measure(FFMPEG, FFPROBE, job.output, fps)
    assert abs(m.first_src - 5.0) < 1 / fps / 2


def test_pick_encoder_without_gpu(monkeypatch):
    monkeypatch.delenv("CS2CLIPPER_ENCODER", raising=False)
    C._encoder_cache.clear()
    enc = C.pick_encoder(FFMPEG)
    assert enc in ("libx264",) + C.GPU_ENCODERS


def test_vegas_list_skips_keyframe_preroll(sources, tmp_path):
    """Kopierte Clips beginnen am Keyframe davor; die VEGAS-Liste überspringt diesen Vorlauf,
    damit der Clip in VEGAS genau am gewünschten Start beginnt und nicht hinten abgeschnitten wird."""
    from cs2clipper.core import vegas
    path, fps, _ = sources["h264_mkv_obsauto"]
    job = C.CutJob(None, None, path, tmp_path / "k.mkv", 12.3, 4.0, False)
    r = C.run_job(job, FFMPEG, C.CutOptions(mode=C.MODE_COPY))
    assert r.ok and r.preroll > 1.0
    assert job.preroll == pytest.approx(r.preroll)

    class _Clip:
        line = 1
    job.clip = _Clip()
    ev = vegas.events_from_jobs([job], "clips")[0]
    assert ev.stream_start == pytest.approx(r.preroll)
    m = av.measure(FFMPEG, FFPROBE, job.output, fps)
    assert m.first_src + ev.stream_start == pytest.approx(12.3, abs=1 / fps / 2)


def _cut_opts(src, tmp_path, start, end, opts, tag):
    path, fps, _ = src
    out = tmp_path / f"clip_{tag}_{start}{path.suffix}"
    job = C.CutJob(None, None, path, out, start, end - start, False)
    r = C.run_job(job, FFMPEG, opts)
    assert r.ok, r.error
    return job, r, av.measure(FFMPEG, FFPROBE, job.output, fps)


@pytest.mark.parametrize("name", list(SOURCES))
@pytest.mark.parametrize("start,end", CUTS)
def test_next_keyframe_starts_later_never_earlier(sources, tmp_path, name, start, end):
    """Einstellung „ab dem nächsten Keyframe“: nie zu früh, verlustfrei kopiert, und die App weiß,
    wie viel später der Clip beginnt."""
    _, fps, tracks = sources[name]
    frame = 1 / fps
    opts = C.CutOptions(keyframe_fallback=C.FALLBACK_NEXT_KEYFRAME)
    _, r, m = _cut_opts(sources[name], tmp_path, start, end, opts, "next")
    assert m.last_src + frame - end < 0.25
    _common(m, tracks, fps)
    if r.accurate:   # kein Keyframe mehr im Clip -> framegenau
        assert abs(m.first_src - start) < frame / 2
        assert "nächsten Keyframe" in r.note
        return
    assert r.preroll is not None
    if r.preroll >= 0:   # Keyframe höchstens 1 s davor: wie auto
        assert start - m.first_src <= 1.0 + frame / 2
        return
    late = -r.preroll
    assert late < end - start
    assert abs(m.first_src - (start + late)) < frame / 2, (m.first_src, late)
    assert m.first_src >= start - frame / 2, "beginnt zu früh"
    # an genau diesem Bild liegt in der Quelle ein Keyframe (GOP-Raster)
    gop = SOURCES[name][3]
    assert round(m.first_src * fps) % gop == 0
    assert "später" in r.note


def test_next_keyframe_is_used_when_keyframe_far_before(sources, tmp_path):
    """OBS-auto-Quelle (Keyframes bei 0, 8.33, 16.67 s): Start 10 s liegt 1.67 s hinter dem Keyframe,
    der Clip wird ab 16.67 s verlustfrei kopiert."""
    path, fps, tracks = sources["h264_mkv_obsauto"]
    opts = C.CutOptions(keyframe_fallback=C.FALLBACK_NEXT_KEYFRAME)
    job, r, m = _cut_opts(sources["h264_mkv_obsauto"], tmp_path, 10.0, 19.5, opts, "far")
    assert not r.accurate and r.preroll == pytest.approx(-(2 * 250 / fps - 10.0), abs=1 / fps)
    assert m.first_src == pytest.approx(2 * 250 / fps, abs=1 / fps / 2)
    assert job.preroll == pytest.approx(r.preroll)

    from cs2clipper.core import vegas

    class _Clip:
        line = 1
    job.clip = _Clip()
    ev = vegas.events_from_jobs([job], "clips")[0]
    assert ev.stream_start == 0
    assert ev.length == pytest.approx(9.5 + r.preroll)
    # VEGAS-Liste aus neu geplanten Jobs (preroll unbekannt): wird an der Datei gemessen
    planned = C.CutJob(job.group, job.clip, path, job.output, 10.0, 9.5, False)
    assert C._measure_offset(planned, FFPROBE) == pytest.approx(r.preroll, abs=1e-3)


def test_clip_offset_measures_copy_and_accurate(sources, tmp_path):
    path, fps, _ = sources["h264_mkv_obsauto"]
    job, r, _ = _cut_opts(sources["h264_mkv_obsauto"], tmp_path, 12.3, 16.3, C.CutOptions(mode=C.MODE_COPY), "o1")
    planned = C.CutJob(None, None, path, job.output, 12.3, 4.0, False)
    assert C._measure_offset(planned, FFPROBE) == pytest.approx(r.preroll, abs=1e-3)
    job, r, _ = _cut_opts(sources["h264_mkv_obsauto"], tmp_path, 12.3, 16.3, C.CutOptions(mode=C.MODE_ACCURATE), "o2")
    planned = C.CutJob(None, None, path, job.output, 12.3, 4.0, False)
    assert C._measure_offset(planned, FFPROBE) == 0.0


def test_fast_encoding_is_frame_exact_too(sources, tmp_path):
    _, fps, tracks = sources["h264_mp4_gop2s"]
    _, r, m = _cut_opts(sources["h264_mp4_gop2s"], tmp_path, 12.3, 16.9,
                        C.CutOptions(mode=C.MODE_ACCURATE, fast=True), "fast")
    assert r.accurate
    assert abs(m.first_src - 12.3) < 1 / fps / 2
    _common(m, tracks, fps)
