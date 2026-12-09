"""Spracherkennung (whisper.cpp): Aufruf und Auswertung mit Attrappe, echt nur in Windows-CI."""
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from cs2clipper.core import whisper

FF = shutil.which("ffmpeg")

FAKE_CLI = r'''#!{python}
import json, sys
a = sys.argv
out = a[a.index("-of") + 1]
assert "-ml" in a and "-sow" in a and "-oj" in a
assert a[a.index("-l") + 1] == "de"
for p in (10, 50, 100):
    print(f"whisper_print_progress_callback: progress = {{p:3d}}%", file=sys.stderr, flush=True)
segs = [{{"offsets": {{"from": 100, "to": 500}}, "text": " Was"}},
        {{"offsets": {{"from": 500, "to": 900}}, "text": " ein"}},
        {{"offsets": {{"from": 900, "to": 1500}}, "text": " Clutch"}},
        {{"offsets": {{"from": 1500, "to": 1520}}, "text": "!"}},
        {{"offsets": {{"from": 9000, "to": 9500}}, "text": " danach"}}]
open(out + ".json", "w", encoding="utf-8").write(json.dumps({{"transcription": segs}}))
'''


@pytest.fixture
def fake_whisper(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Attrappe braucht ein Shebang-Skript")
    cli = tmp_path / "whisper-cli"
    cli.write_text(FAKE_CLI.format(python=sys.executable))
    cli.chmod(0o755)
    monkeypatch.setenv(whisper.ENV_CLI, str(cli))
    monkeypatch.setenv(whisper.ENV_DIR, str(tmp_path / "w"))
    m = whisper.model_path("test")
    m.parent.mkdir(parents=True)
    with open(m, "wb") as f:
        f.truncate(whisper.MODELS["test"].size)   # passende Größe = gilt als vorhanden
    return cli


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    if not FF:
        pytest.skip("ffmpeg fehlt")
    p = tmp_path_factory.mktemp("w") / "a.mkv"
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:d=12",
                    "-f", "lavfi", "-i", "sine=f=300:d=12", "-f", "lavfi", "-i", "sine=f=600:d=12",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", str(p)],
                   check=True)
    return p


def test_transcribe_with_fake_cli(fake_whisper, clip):
    seen = []
    words = whisper.transcribe(clip, start=2, duration=5, audio_streams=2, key="test",
                               progress=lambda f, t: seen.append(f))
    assert [w.text for w in words] == ["Was", "ein", "Clutch!"]   # "danach" liegt hinter dem Clip
    assert words[0].start == pytest.approx(0.1)
    assert 1.0 in seen


def test_ready_and_download_size(fake_whisper):
    assert whisper.ready("test")
    assert whisper.missing_download_mb("test") == 0
    assert whisper.missing_download_mb("schnell") == whisper.MODELS["schnell"].size // 1_000_000


def test_failing_cli_gives_german_error(tmp_path, monkeypatch, clip):
    if sys.platform == "win32":
        pytest.skip("Shebang")
    cli = tmp_path / "whisper-cli"
    cli.write_text(f"#!{sys.executable}\nimport sys\nprint('error: failed to load model', file=sys.stderr)\n"
                   "sys.exit(3)\n")
    cli.chmod(0o755)
    monkeypatch.setenv(whisper.ENV_CLI, str(cli))
    monkeypatch.setenv(whisper.ENV_DIR, str(tmp_path / "w"))
    m = whisper.model_path("test")
    m.parent.mkdir(parents=True)
    with open(m, "wb") as f:
        f.truncate(whisper.MODELS["test"].size)
    with pytest.raises(whisper.WhisperError, match="Spracherkennung fehlgeschlagen.*failed to load model"):
        whisper.transcribe(clip, start=0, duration=3, key="test")


def test_download_checks_hash_and_cancel(tmp_path, monkeypatch):
    src = tmp_path / "quelle.bin"
    src.write_bytes(b"x" * 3_000_000)
    url = src.as_uri()
    with pytest.raises(whisper.WhisperError, match="Prüfsumme"):
        whisper._download(url, tmp_path / "ziel.bin", None, None, "Test", sha256="0" * 64)
    assert not (tmp_path / "ziel.bin").exists() and not list(tmp_path.glob("*.part"))
    ev = threading.Event()
    ev.set()
    with pytest.raises(whisper.Cancelled):
        whisper._download(url, tmp_path / "ziel.bin", None, ev, "Test")
    import hashlib
    whisper._download(url, tmp_path / "ziel.bin", None, None, "Test",
                      sha256=hashlib.sha256(src.read_bytes()).hexdigest())
    assert (tmp_path / "ziel.bin").stat().st_size == 3_000_000


@pytest.mark.skipif(not os.environ.get("CS2CLIPPER_SPEECH_WAV"), reason="nur in Windows-CI mit Sprachaufnahme")
def test_real_whisper_download_and_transcribe(tmp_path, monkeypatch):
    """Lädt echtes whisper.cpp + winziges Modell und erkennt eine TTS-Aufnahme (Englisch)."""
    monkeypatch.setenv(whisper.ENV_DIR, str(tmp_path / "w"))
    monkeypatch.delenv(whisper.ENV_CLI, raising=False)
    wav = Path(os.environ["CS2CLIPPER_SPEECH_WAV"])
    words = whisper.transcribe(wav, language="en", key="test")
    print([(round(w.start, 2), round(w.end, 2), w.text) for w in words])
    text = " ".join(w.text.lower() for w in words)
    assert "counter" in text or "strike" in text or "clutch" in text
    assert len(words) >= 5 and all(b.start >= a.start for a, b in zip(words, words[1:]))
    assert words[-1].end < 30
    cli = whisper.find_cli()
    assert cli is not None and cli.name == "whisper-cli.exe"
    print("whisper sha256 zip check:", json.dumps(str(cli)))


def test_whisper_zip_picks_newest_release_with_windows_build(tmp_path, monkeypatch):
    rels = [{"tag_name": "v9.9.9", "prerelease": False, "assets": []},                 # ohne Programme
            {"tag_name": "v9.9.8", "prerelease": True, "assets": [{"name": "whisper-bin-x64.zip",
                                                                   "browser_download_url": "x"}]},
            {"tag_name": "v9.9.7", "assets": [{"name": "whisper-blas-bin-x64.zip", "browser_download_url": "b"},
                                              {"name": "whisper-bin-x64.zip", "browser_download_url": "https://ok",
                                               "digest": "sha256:" + "a" * 64}]}]
    f = tmp_path / "rels.json"
    f.write_text(json.dumps(rels))
    monkeypatch.setattr(whisper, "WHISPER_RELEASES_API", f.as_uri())
    assert whisper.whisper_zip() == ("https://ok", "a" * 64, "v9.9.7")
    f.write_text("[]")
    with pytest.raises(whisper.WhisperError, match="Online-KI"):
        whisper.whisper_zip()
