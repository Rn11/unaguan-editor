"""Untertitel automatisch erzeugen: Sprache erkennen mit whisper.cpp, lokal auf dem PC.

Nichts wird hochgeladen. Beim ersten Mal lädt die App das Programm (whisper.cpp, ca. 5 MB,
von GitHub) und ein Sprachmodell (von Hugging Face) in den lokalen App-Ordner
(``%LOCALAPPDATA%\\CS2Clipper\\whisper``), danach geht alles offline. Die Prüfsummen der
Modelle sind fest hinterlegt.

whisper.cpp wird mit ``-ml 1 -sow`` aufgerufen: ein Segment je Wort, also Zeiten pro Wort,
die die TikTok-Untertitel für die Wort-Hervorhebung brauchen.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import state
from .subtitles import Word, words_from_whisper_json
from .tools import require_tool, subprocess_kwargs

WHISPER_RELEASES_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=15"
WHISPER_ASSET = "whisper-bin-x64.zip"   # CPU-Build für Windows x64 (aus whisper.cpp release.yml)
MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
ENV_DIR = "CS2CLIPPER_WHISPER_DIR"
ENV_CLI = "CS2CLIPPER_WHISPER_CLI"

#: Hilfe-Text, damit Whisper CS2-Begriffe richtig schreibt
PROMPT = ("Counter-Strike 2, CS2. Clutch, Ace, Headshot, Deagle, AWP, AK, M4, Smoke, Flash, Molotov, "
          "Rush B, Bombe, Defuse, Eco, Force-Buy.")


@dataclass(frozen=True)
class Model:
    key: str
    file: str
    size: int
    sha256: str
    label: str


MODELS = {
    "genau": Model("genau", "ggml-large-v3-turbo-q5_0.bin", 574041195,
                   "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
                   "Genau (empfohlen, 574 MB)"),
    "schnell": Model("schnell", "ggml-small-q5_1.bin", 190085487,
                     "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
                     "Schnell (190 MB, mehr Fehler)"),
    "test": Model("test", "ggml-tiny.bin", 77691713,
                  "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21",
                  "Winzig (nur für Tests)"),
}
DEFAULT_MODEL = "genau"

Progress = Callable[[float, str], None]   # Anteil 0..1, Text


class WhisperError(RuntimeError):
    """Deutsche Fehlermeldung für die Oberfläche."""


class Cancelled(WhisperError):
    pass


def base_dir() -> Path:
    env = os.environ.get(ENV_DIR)
    if env:
        return Path(env)
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "CS2Clipper" / "whisper"
    return state.state_dir() / "whisper"


def _cli_name() -> str:
    return "whisper-cli.exe" if sys.platform == "win32" else "whisper-cli"


def find_cli() -> Path | None:
    env = os.environ.get(ENV_CLI)
    if env and Path(env).is_file():
        return Path(env)
    d = base_dir() / "bin"
    if d.is_dir():
        for p in d.rglob(_cli_name()):
            return p
    w = shutil.which("whisper-cli")
    return Path(w) if w else None


def model_path(key: str = DEFAULT_MODEL) -> Path:
    return base_dir() / "models" / MODELS[key].file


def model_ready(key: str = DEFAULT_MODEL) -> bool:
    p = model_path(key)
    return p.is_file() and p.stat().st_size == MODELS[key].size


def ready(key: str = DEFAULT_MODEL) -> bool:
    return find_cli() is not None and model_ready(key)


def missing_download_mb(key: str = DEFAULT_MODEL) -> int:
    mb = 0 if model_ready(key) else MODELS[key].size // 1_000_000
    return mb + (0 if find_cli() else 5)


def _download(url: str, dest: Path, progress: Progress | None, cancel: threading.Event | None,
              label: str, sha256: str | None = None, size: int | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "CS2Clipper"})
    h = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or size or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled("abgebrochen")
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    frac = done / total if total else 0.0
                    progress(frac, f"{label}: {done / 1e6:.0f} von {total / 1e6:.0f} MB".replace(".", ","))
    except Cancelled:
        part.unlink(missing_ok=True)
        raise
    except (OSError, http.client.HTTPException) as e:
        part.unlink(missing_ok=True)
        raise WhisperError(f"Download fehlgeschlagen ({label}): {e}. Internetverbindung prüfen.") from e
    if sha256 and h.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise WhisperError(f"Download beschädigt ({label}, Prüfsumme falsch). Bitte nochmal versuchen.")
    part.replace(dest)


def whisper_zip() -> tuple[str, str | None, str]:
    """(Download-URL, SHA-256 oder None, Version) des neuesten whisper.cpp-Releases mit Windows-Build.

    Nicht jedes Release enthält fertige Programme, darum die Liste durchsuchen."""
    req = urllib.request.Request(WHISPER_RELEASES_API, headers={"User-Agent": "CS2Clipper",
                                                                "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            releases = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError) as e:
        raise WhisperError(f"whisper.cpp-Versionen konnten nicht abgefragt werden: {e}. "
                           "Internetverbindung prüfen.") from e
    for rel in releases if isinstance(releases, list) else []:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        for a in rel.get("assets") or []:
            if a.get("name") == WHISPER_ASSET and a.get("browser_download_url"):
                digest = str(a.get("digest") or "")
                sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else None
                return a["browser_download_url"], sha, str(rel.get("tag_name") or "")
    raise WhisperError("Kein passendes whisper.cpp für Windows gefunden. Bitte später nochmal versuchen "
                       "oder die Online-KI nutzen.")


def install(key: str = DEFAULT_MODEL, progress: Progress | None = None,
            cancel: threading.Event | None = None) -> None:
    """Lädt fehlendes Programm/Modell herunter."""
    if find_cli() is None:
        if sys.platform != "win32":
            raise WhisperError("whisper-cli nicht gefunden (außerhalb von Windows bitte selbst installieren "
                               f"oder {ENV_CLI} setzen).")
        bin_dir = base_dir() / "bin"
        z = base_dir() / "whisper-bin-x64.zip"
        url, sha, version = whisper_zip()
        _download(url, z, progress, cancel, f"Spracherkennung (whisper.cpp {version})", sha)
        try:
            shutil.rmtree(bin_dir, ignore_errors=True)
            with zipfile.ZipFile(z) as zf:
                zf.extractall(bin_dir)
        except (OSError, zipfile.BadZipFile) as e:
            raise WhisperError(f"whisper.cpp konnte nicht entpackt werden: {e}") from e
        finally:
            z.unlink(missing_ok=True)
        if find_cli() is None:
            raise WhisperError("Im Download von whisper.cpp fehlt whisper-cli.exe.")
    if not model_ready(key):
        m = MODELS[key]
        _download(MODEL_BASE_URL + m.file, model_path(key), progress, cancel, f"Sprachmodell „{m.label}“",
                  m.sha256, m.size)


def extract_audio(src: Path, wav: Path, start: float | None, duration: float | None,
                  ffmpeg: str | Path | None = None, audio_streams: int = 1) -> None:
    """16 kHz Mono-WAV (alle Tonspuren gemischt) für whisper."""
    ff = ffmpeg or require_tool("ffmpeg")
    cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(src)]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    if audio_streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(audio_streams))
        cmd += ["-filter_complex", f"{ins}amix=inputs={audio_streams}:duration=longest:normalize=0[a]",
                "-map", "[a]"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=600, stdin=subprocess.DEVNULL, **subprocess_kwargs())
    except subprocess.TimeoutExpired as e:
        raise WhisperError("Ton konnte nicht gelesen werden (ffmpeg hängt).") from e
    if r.returncode != 0 or not wav.exists():
        msg = (r.stderr or b"").decode("utf-8", "replace").strip()
        if "matches no streams" in msg:
            raise WhisperError("Das Video hat keine Tonspur, es gibt nichts zu erkennen.")
        raise WhisperError(f"Ton konnte nicht gelesen werden: {msg[-300:]}")


def export_audio_mp3(src: Path, mp3: Path, start: float | None, duration: float | None,
                     ffmpeg: str | Path | None = None, audio_streams: int = 1) -> Path:
    """Ton des Clips als kleine MP3 (Mono, 96 kbit/s) zum Hochladen bei einer Online-KI."""
    ff = ffmpeg or require_tool("ffmpeg")
    mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(ff), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(src)]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    if audio_streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(audio_streams))
        cmd += ["-filter_complex", f"{ins}amix=inputs={audio_streams}:duration=longest:normalize=0[a]",
                "-map", "[a]"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += ["-ac", "1", "-c:a", "libmp3lame", "-b:a", "96k", str(mp3)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300, stdin=subprocess.DEVNULL, **subprocess_kwargs())
    except subprocess.TimeoutExpired as e:
        raise WhisperError("Ton konnte nicht gespeichert werden (ffmpeg hängt).") from e
    if r.returncode != 0 or not mp3.exists():
        msg = (r.stderr or b"").decode("utf-8", "replace").strip()
        raise WhisperError(f"Ton konnte nicht gespeichert werden: {msg[-300:]}")
    return mp3


_PROGRESS_RE = re.compile(r"progress\s*=\s*(\d+)%")


def transcribe(src: str | Path, *, start: float | None = None, duration: float | None = None,
               language: str = "de", key: str = DEFAULT_MODEL, audio_streams: int = 1,
               ffmpeg: str | Path | None = None, progress: Progress | None = None,
               cancel: threading.Event | None = None) -> list[Word]:
    """Sprache im Abschnitt erkennen. Wörter mit Zeiten relativ zu ``start``."""
    cli = find_cli()
    if cli is None or not model_ready(key):
        install(key, progress, cancel)
        cli = find_cli()
    assert cli is not None
    tmp = Path(tempfile.mkdtemp(prefix="cs2whisper_"))
    try:
        wav = tmp / "ton.wav"
        if progress:
            progress(0.0, "Ton wird gelesen …")
        extract_audio(Path(src), wav, start, duration, ffmpeg, audio_streams)
        threads = max(1, min(8, (os.cpu_count() or 4)))
        cmd = [str(cli), "-m", str(model_path(key)), "-f", str(wav), "-l", language or "auto",
               "-t", str(threads), "-ml", "1", "-sow", "-oj", "-of", str(tmp / "ergebnis"), "-pp", "-np",
               "--prompt", PROMPT]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                    cwd=str(cli.parent), **subprocess_kwargs())
        except OSError as e:
            raise WhisperError(f"Spracherkennung konnte nicht gestartet werden: {e}") from e
        stop = threading.Event()

        def watch() -> None:
            while not stop.wait(0.25):
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    return
        threading.Thread(target=watch, daemon=True).start()
        tail: list[str] = []
        try:
            assert proc.stderr is not None
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                m = _PROGRESS_RE.search(line)
                if m and progress:
                    progress(int(m.group(1)) / 100, f"Sprache wird erkannt … {m.group(1)} %")
                elif line:
                    tail = (tail + [line])[-8:]
            proc.wait()
        finally:
            stop.set()
        if cancel is not None and cancel.is_set():
            raise Cancelled("abgebrochen")
        out = tmp / "ergebnis.json"
        if proc.returncode != 0 or not out.exists():
            raise WhisperError("Spracherkennung fehlgeschlagen: " + (" | ".join(tail[-3:]) or
                                                                       f"Rückgabewert {proc.returncode}"))
        data = json.loads(out.read_bytes().decode("utf-8", "replace"), strict=False)
        words = words_from_whisper_json(data)
        if duration:
            words = [w for w in words if w.start < duration]
        return words
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
