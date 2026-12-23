"""Beschädigte und ungewöhnliche Aufnahmen, volle Platte, GPU-Ausfall, Abbruch, gesperrte Dateien."""
import os
import subprocess
import sys
import threading
import time

import pytest

from cs2clipper.core import compress, cutting as C, matching as M, notes as N, subtitles, tiktok, vegas
from cs2clipper.core.errors import NO_PICTURE
from cs2clipper.gui import backend

from .conftest import FFMPEG, FFPROBE, needs_ffmpeg

WORDS = [subtitles.Word(0.2, 0.6, "hallo")]
SECONDS = 20


def _make(path, *extra, vf="null", size="160x90"):
    """Keyframes nur alle 5 s, zwei Tonspuren, viel Bildinhalt (damit Abschneiden wirklich Bilder kostet)."""
    subprocess.run([str(FFMPEG), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size={size}:rate=20:duration={SECONDS}", "-f", "lavfi", "-i",
                    f"sine=300:duration={SECONDS}:sample_rate=16000", "-f", "lavfi", "-i",
                    f"sine=600:duration={SECONDS}:sample_rate=16000", "-map", "0", "-map", "1", "-map", "2",
                    "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-g", "100", "-keyint_min", "100",
                    "-sc_threshold", "0", "-c:a", "aac", "-b:a", "32k", *extra, str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def src(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("ffmpeg fehlt")
    d = tmp_path_factory.mktemp("kaputt")
    files = {"ok": _make(d / "ok.mkv"),
             "ts": _make(d / "aufnahme.ts"),
             "odd": _make(d / "odd.mkv", "-pix_fmt", "yuv444p", vf="crop=159:89:0:0:exact=1,format=yuv444p")}
    # OBS abgestürzt: MKV ohne Längenangabe (die schreibt erst das saubere Ende), hinten abgeschnitten
    whole = _make(d / "live.mkv", "-live", "1").read_bytes()
    files["crash"] = d / "crash.mkv"
    files["crash"].write_bytes(whole[:len(whole) // 2])
    # unvollständig kopiert: die Längenangabe stimmt nicht mit dem Inhalt überein
    data = files["ok"].read_bytes()
    files["cut_off"] = d / "cut_off.mkv"
    files["cut_off"].write_bytes(data[:len(data) // 2])
    return files


def job_for(path, start, end, out, **kw):
    g = N.parse_text(f"cs2_001:\n0:{start:02d}\t0:{end:02d}\tace\n").groups[0]
    opts = C.CutOptions(output_root=out, buffer=0.0, fast=True, **kw)
    return C.plan_group(g, M.VideoFile(path, backend.probe(path).duration), opts).jobs[0], opts


def frames(path):
    r = subprocess.run([str(FFPROBE), "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return int((r.stdout.replace(",", " ").split() or ["0"])[0])     # .ts nennt den Strom mehrfach


def distinct_frames(path):
    """Verschiedene Bilder: Fehlende Bilder füllt ffmpeg sonst mit Wiederholungen auf."""
    r = subprocess.run([str(FFMPEG), "-loglevel", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"],
                       capture_output=True, text=True)
    return len({ln.rsplit(",", 1)[1] for ln in r.stdout.splitlines() if ln and ln[0] != "#"})


def parts(folder):
    return [p.name for p in folder.rglob("*.teil*")]


# --------------------------------------------------------------------------- beschädigt


@needs_ffmpeg
@pytest.mark.parametrize("name", ["crash", "cut_off"])
@pytest.mark.parametrize("mode", ["auto", "copy", "accurate"])
def test_missing_part_is_an_error_not_an_empty_clip(src, tmp_path, name, mode):
    job, opts = job_for(src[name], 16, 19, tmp_path, mode=mode)
    status, msg = backend.run_job(job, opts)
    assert (status, msg) == ("fehler", NO_PICTURE)
    assert not job.output.exists() and not parts(tmp_path)


@needs_ffmpeg
@pytest.mark.parametrize("name", ["crash", "cut_off"])
def test_exports_report_missing_part(src, tmp_path, name):
    job, _ = job_for(src[name], 16, 19, tmp_path)
    assert backend.compress_job(job, 20) == ("fehler", NO_PICTURE)
    out = tiktok.output_for(job.output, tiktok.QUER)
    r = tiktok.export(job.source, out, WORDS, tiktok.TikTokSettings.default(tiktok.QUER),
                      start=job.start, duration=job.duration)
    assert not r.ok and NO_PICTURE in r.error
    assert not out.exists() and not parts(tmp_path)


@needs_ffmpeg
def test_crashed_recording_without_length_can_be_exported(src, tmp_path):
    assert backend.probe(src["crash"]).duration is None
    job, opts = job_for(src["crash"], 3, 6, tmp_path, mode="accurate")
    assert backend.run_job(job, opts)[0] == "neu"
    assert frames(job.output) == 60
    assert backend.compress_job(job, 20)[0] == "neu"
    assert frames(backend.discord_output(job)) == 60
    assert backend.compress_job(job, 20)[0] == "vorhanden"
    r = tiktok.export(job.source, tmp_path / "u.mp4", WORDS, tiktok.TikTokSettings.default(tiktok.QUER),
                      start=job.start, duration=job.duration)
    assert r.ok, r.error
    assert frames(tmp_path / "u.mp4") == 60


@needs_ffmpeg
def test_shorter_clip_is_mentioned(src, tmp_path):
    g = N.parse_text("cs2_001:\n0:15\t0:27\tace\n").groups[0]
    opts = C.CutOptions(output_root=tmp_path, buffer=0.0, mode="accurate")
    job = C.plan_group(g, M.VideoFile(src["ok"], None), opts).jobs[0]       # Länge vorab unbekannt
    status, msg = backend.run_job(job, opts)
    assert status == "neu" and "nur 5,0 von 12,0 s" in msg


# --------------------------------------------------------------------------- ungewöhnliche Formate


@needs_ffmpeg
def test_odd_picture_size(src, tmp_path):
    job, opts = job_for(src["odd"], 7, 9, tmp_path, mode="accurate")
    assert backend.run_job(job, opts)[0] == "neu"
    info = C.source_info(job.output, FFPROBE)
    assert (info.width, info.height) == (158, 88)
    assert backend.compress_job(job, 20)[0] == "neu"


@needs_ffmpeg
def test_ts_recording_keeps_all_frames(src, tmp_path):
    """In .ts springt ffmpeg mitten zwischen die Keyframes: Bis zum nächsten fehlten alle Bilder."""
    job, opts = job_for(src["ts"], 7, 11, tmp_path / "a", mode="accurate")
    assert backend.run_job(job, opts)[0] == "neu"
    assert distinct_frames(job.output) >= 78

    job, opts = job_for(src["ts"], 7, 11, tmp_path / "k", mode="copy")
    assert backend.run_job(job, opts)[0] == "neu"
    assert frames(job.output) >= 119                    # ab dem Keyframe bei 5 s
    first = float(subprocess.run([str(FFPROBE), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=start_time", "-of", "csv=p=0", str(job.output)],
                                 capture_output=True, text=True).stdout.replace(",", " ").split()[0])
    lead = first - C.source_info(job.output, FFPROBE).format_start      # Ton beginnt kurz vor dem Bild
    assert job.preroll - lead == pytest.approx(2.0, abs=0.12)

    assert backend.compress_job(job, 20)[0] == "neu"
    assert distinct_frames(backend.discord_output(job)) >= 78
    for fmt in (tiktok.QUER, tiktok.HOCH):
        out = tmp_path / f"{fmt}.mp4"
        r = tiktok.export(job.source, out, [], tiktok.TikTokSettings.default(fmt), start=7.0, duration=4.0)
        assert r.ok, r.error
        assert distinct_frames(out) >= 78


def test_rotated_phone_video_swaps_size():
    st = {"width": 1920, "height": 1080, "side_data_list": [{"rotation": -90}]}
    assert C.display_size(st) == (1080, 1920)
    assert C.display_size({**st, "side_data_list": [{"rotation": 180}, {}]}) == (1920, 1080)
    assert C.display_size({"width": 64, "height": 36}) == (64, 36)


@needs_ffmpeg
def test_auto_reencodes_when_copy_is_impossible(src, tmp_path, monkeypatch):
    real = C._run_ffmpeg

    def no_copy(cmd, tmp, *a, **k):
        return (False, "Could not write header") if "copy" in cmd else real(cmd, tmp, *a, **k)

    monkeypatch.setattr(C, "_run_ffmpeg", no_copy)
    job, opts = job_for(src["ok"], 5, 7, tmp_path)
    status, msg = backend.run_job(job, opts)
    assert status == "neu" and "nicht verlustfrei kopieren" in msg
    assert frames(job.output) == 40 and job.preroll == 0
    job, opts = job_for(src["ok"], 5, 7, tmp_path / "copy", mode="copy")     # ausdrücklich „immer kopieren“
    assert backend.run_job(job, opts)[0] == "fehler"


# --------------------------------------------------------------------------- Grafikkarte, voller Speicher


@pytest.fixture
def fake_gpu(monkeypatch):
    """Grafikkarte, die die Probe besteht und danach mit ``err`` scheitert. Zählt die ffmpeg-Aufrufe."""
    calls, state = [], {"err": "OpenEncodeSessionEx failed: out of memory (10)"}
    real, key = C._run_ffmpeg, str(FFMPEG)
    monkeypatch.delenv("CS2CLIPPER_ENCODER", raising=False)
    monkeypatch.setattr(C, "_encoder_cache", {key: "h264_nvenc"})
    monkeypatch.setattr(C, "_gpu_failures", {})

    def run(cmd, tmp, *a, **k):
        enc = cmd[cmd.index("-c:v") + 1]
        calls.append(enc)
        return (False, state["err"]) if enc == "h264_nvenc" else real(cmd, tmp, *a, **k)

    for mod in (C, compress, tiktok):
        monkeypatch.setattr(mod, "_run_ffmpeg", run)
    state["calls"], state["key"] = calls, key
    return state


def _exports(job, opts, tmp_path):
    return {
        "schnitt": lambda: backend.run_job(job, opts)[0],
        "discord": lambda: backend.compress_job(job, 20, overwrite=True)[0],
        "tiktok": lambda: "neu" if tiktok.export(job.source, tmp_path / "t.mp4", [], tiktok.TikTokSettings.default(
            tiktok.QUER), start=job.start, duration=job.duration).ok else "fehler",
    }


@needs_ffmpeg
@pytest.mark.parametrize("kind", ["schnitt", "discord", "tiktok"])
def test_gpu_failure_falls_back_and_is_remembered(src, tmp_path, fake_gpu, kind):
    job, opts = job_for(src["ok"], 7, 9, tmp_path, mode="accurate", overwrite=True)
    run = _exports(job, opts, tmp_path)[kind]
    assert run() == "neu"
    assert fake_gpu["calls"] == ["h264_nvenc", "libx264"]
    assert fake_gpu["key"] not in C._encoder_cache          # einmal ist keinmal: Karte wird neu geprüft
    C._encoder_cache[fake_gpu["key"]] = "h264_nvenc"
    assert run() == "neu"
    assert C._encoder_cache[fake_gpu["key"]] == "libx264"
    assert run() == "neu"
    assert fake_gpu["calls"][4:] == ["libx264"]


@needs_ffmpeg
@pytest.mark.parametrize("kind", ["schnitt", "discord", "tiktok"])
def test_full_disk_is_not_blamed_on_the_gpu(src, tmp_path, fake_gpu, kind):
    fake_gpu["err"] = "av_interleaved_write_frame(): No space left on device"
    job, opts = job_for(src["ok"], 7, 9, tmp_path, mode="accurate", overwrite=True)
    assert _exports(job, opts, tmp_path)[kind]() == "fehler"
    assert fake_gpu["calls"] == ["h264_nvenc"]              # kein zweiter, genauso sinnloser Durchlauf
    assert C._encoder_cache[fake_gpu["key"]] == "h264_nvenc"


@needs_ffmpeg
def test_tiktok_full_disk_message_is_german(src, tmp_path, fake_gpu):
    fake_gpu["err"] = "av_interleaved_write_frame(): No space left on device"
    r = tiktok.export(src["ok"], tmp_path / "t.mp4", [], tiktok.TikTokSettings.default(), start=1.0, duration=1.0)
    assert not r.ok and "Kein Speicherplatz" in r.error


# --------------------------------------------------------------------------- Abbruch und gesperrte Dateien


def _sleeper(tmp):
    code = f"import time; open({str(tmp)!r}, 'wb').write(b'x'); time.sleep(60)"
    return [sys.executable, "-c", code]


def test_cancel_stops_process_and_removes_part(tmp_path):
    tmp, cancel = tmp_path / "a.teil.mp4", threading.Event()

    def stop():
        while not tmp.exists():
            time.sleep(0.02)
        cancel.set()

    threading.Thread(target=stop, daemon=True).start()
    t0 = time.monotonic()
    assert C._run_ffmpeg(_sleeper(tmp), tmp, cancel) == (False, "abgebrochen")
    assert time.monotonic() - t0 < 20 and not tmp.exists()
    # schon vorher abgebrochen: ffmpeg wird gar nicht erst gestartet
    assert C._run_ffmpeg(["gibt-es-nicht"], tmp, cancel) == (False, "abgebrochen")


def test_cancel_stays_cancel_when_part_file_is_locked(tmp_path, monkeypatch):
    """Windows hält die Teildatei nach dem Beenden manchmal noch fest: trotzdem kein Fehler."""
    from cs2clipper.core import fsutil
    monkeypatch.setattr(fsutil.time, "sleep", lambda s: None)
    calls = []

    def locked(self, missing_ok=False):
        calls.append(self)
        raise PermissionError(13, "in Benutzung", str(self))

    monkeypatch.setattr(type(tmp_path), "unlink", locked)
    fsutil.discard(tmp_path / "a.teil.mp4")
    assert len(calls) == 20


@needs_ffmpeg
def test_video_is_kept_when_only_the_srt_is_locked(src, tmp_path):
    out = tmp_path / "t.mp4"
    out.with_suffix(".srt").mkdir()         # lässt sich nicht als Datei schreiben
    r = tiktok.export(src["ok"], out, WORDS, tiktok.TikTokSettings.default(tiktok.QUER), start=1.0, duration=1.0)
    assert r.ok and out.exists() and "ohne SRT-Datei" in r.note


def test_locked_vegas_list_does_not_stop_the_others(tmp_path, monkeypatch):
    jobs = []
    for n in ("cs2_001", "cs2_002"):
        s = tmp_path / f"{n}.mkv"
        s.write_bytes(b"x")
        g = N.parse_text(f"{n}:\n0:01\t0:03\tace\n").groups[0]
        jobs += C.plan_group(g, s, C.CutOptions()).jobs
    old = vegas.write_group_edls(jobs, mode="original")
    assert len(old) == 2
    before = old[0].read_bytes()
    old[1].unlink()
    real = vegas.replace_retry

    def replace(a, b, **k):
        if b == old[0]:
            raise PermissionError(13, "Permission denied", str(a), None, str(b))
        real(a, b)

    monkeypatch.setattr(vegas, "replace_retry", replace)
    with pytest.raises(OSError) as e:
        vegas.write_group_edls(jobs, mode="original")
    assert old[0].name in str(e.value) and "1 andere" in str(e.value)
    assert old[1].exists() and old[0].read_bytes() == before
    assert not parts(tmp_path)


@needs_ffmpeg
def test_unreadable_source_is_not_remembered(src, tmp_path):
    p = tmp_path / "a.mkv"
    p.write_bytes(b"noch nicht fertig")
    os.utime(p, (1_000_000, 1_000_000))
    assert C.source_info(p, FFPROBE).width == 0
    p.write_bytes(src["ok"].read_bytes())
    os.utime(p, (1_000_000, 1_000_000))
    assert C.source_info(p, FFPROBE).width == 160
