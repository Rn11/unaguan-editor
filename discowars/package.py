"""Overlay-Paket für VEGAS und Kontrollvideo.

Paket: jede Ebene (Tabelle, "Jetzt im Test", Produktleiste) einzeln, nur dort
gerendert, wo sie sichtbar ist. Animationen werden PNG-Sequenzen, ruhige
Strecken ein einzelnes PNG mit Dauer (Dateiname = Startzeit). Alle PNGs sind
auf 256 Farben (mit Alpha) reduziert. Dazu ``platzierung.csv``,
``Overlays_einfuegen.cs`` (VEGAS-Skript) und ``ANLEITUNG.txt``.
"""
from __future__ import annotations

import errno
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import render as R
from .model import Project, replace_file

MIN_STILL = 20          # so viele gleiche Bilder in Folge -> Standbild statt Sequenz
LAYER_ORDER = ["produktleiste", "jetzt_im_test", "tabelle"]
LAYER_TITLES = {"produktleiste": "Overlay: Produktleiste", "jetzt_im_test": "Overlay: Jetzt im Test",
                "tabelle": "Overlay: Tabelle"}

Progress = Callable[[int, int, str], None]
Cancel = Callable[[], bool]


class Cancelled(Exception):
    """Export wurde über ``cancel()`` abgebrochen (ein vorhandenes Paket/Video bleibt unverändert)."""


def tc(t: float) -> str:
    """Zeit für Dateinamen: 340.75 -> ``05m40_75s``."""
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02d}m{s:05.2f}s".replace(".", "_")


def vegas_script_path() -> Path:
    return Path(__file__).resolve().parent / "Overlays_einfuegen.cs"


def layer_intervals(project: Project, start: float | None = None, end: float | None = None
                    ) -> dict[str, list[tuple[float, float]]]:
    """Zeitbereiche je eingeschalteter Ebene, in denen sie gerendert wird."""
    tl = R.state(project).tl
    out: dict[str, list[tuple[float, float]]] = {}
    if not tl.ev:
        return {ly: [] for ly in R.enabled_layers(project)}
    letzte = tl.last_t
    lay = {
        "tabelle": [(a - 0.4, b + 0.4) for a, b in tl.fenster],
        "jetzt_im_test": [(min(tl.tests), min(tl.ende + 0.45, letzte + 20))] if tl.tests else [],
        "produktleiste": [(tl.first_test, letzte + 20)] if tl.first_test is not None else [],
    }
    for ly in R.enabled_layers(project):
        iv = []
        for a, b in lay[ly]:
            a = max(a, 0.0)      # Ereignisse vor 0:00 (Zeitversatz) nicht rendern
            if start is not None:
                a = max(a, start)
            if end is not None:
                b = min(b, end)
            if b > a:
                iv.append((a, b))
        out[ly] = iv
    return out


# ---------------------------------------------------------------- PNG schreiben
def _quantize(img: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """Auf 256 Farben (mit Alpha) reduzieren, ohne den leeren Rest um ``box`` (belegter Teil) mitzurechnen.

    Ergebnis wie ``img.quantize(256, FASTOCTREE)``: Das Verfahren ordnet Farben nach Häufigkeit. Der Ausschnitt
    behält deshalb so viel leeren Rand, dass „durchsichtig“ wie im ganzen Bild die häufigste Farbe bleibt.
    """
    def reduce(im):
        return im.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    W, H = img.size
    x0, y0, x1, y1 = box
    need = 2 * (x1 - x0) * (y1 - y0) + 1
    # erst nach den Seiten, dann nach oben/unten erweitern
    w = min(W, max(x1 - x0, math.ceil(need / (y1 - y0))))
    h = min(H, max(y1 - y0, math.ceil(need / w)))
    if w * h < need or w * h > 0.8 * W * H:
        return reduce(img)
    left, top = min(x0, W - w), min(y0, H - h)
    part = img.crop((left, top, left + w, top + h))
    # Fast durchsichtige Pixel (Schattenrand) teilen sich die Farbe mit dem leeren Hintergrund. Im ganzen Bild
    # überwiegt der Hintergrund, der Mittelwert ist 0 – im Ausschnitt wäre er es vielleicht nicht.
    if 31 * sum(part.getchannel("A").histogram()[1:32]) >= W * H - w * h:
        return reduce(img)
    q = reduce(part)
    corner = next(((x, y) for x in (0, w - 1) for y in (0, h - 1)
                   if not (x0 <= x + left < x1 and y0 <= y + top < y1)), None)
    if corner is None:          # Rand liegt rundum, Ecken sind dann immer frei – nur zur Sicherheit
        return reduce(img)
    leer = q.getpixel(corner)
    pal = q.getpalette("RGBA")
    pal[4 * leer:4 * leer + 4] = [0, 0, 0, 0]
    out = Image.new("P", img.size, leer)
    out.putpalette(pal, "RGBA")
    out.paste(q, (left, top))
    return out


class _Png:
    """PNG-Daten eines Bildes; wird es mehrfach geschrieben (gleiche Bilder in Folge), nur einmal kodiert."""

    def __init__(self, img: Image.Image):
        self.img: Image.Image | None = img
        self.data = b""
        self.lock = threading.Lock()

    def save(self, path: str):
        with self.lock:
            if self.img is not None:
                img, buf = self.img, io.BytesIO()
                box = img.getbbox()
                if box is not None:
                    img = _quantize(img, box)
                img.save(buf, "PNG", compress_level=6)
                self.data, self.img = buf.getvalue(), None
        Path(path).write_bytes(self.data)


def _save_png(png: _Png, path: str):
    png.save(path)


class _Writer:
    """Schreibt PNGs parallel (Pillow gibt beim Quantisieren/Kodieren den GIL frei)."""

    def __init__(self):
        workers = max(2, min(8, (os.cpu_count() or 2)))
        self.ex = ThreadPoolExecutor(max_workers=workers)
        self.limit = 4 * workers      # wartende Bilder begrenzen: jedes belegt 8 MB (1080p) bis 33 MB (4K)
        self.pending: list[Future] = []
        self.last: tuple[Image.Image | None, _Png | None] = (None, None)

    def submit(self, img, path):
        if self.last[0] is not img:
            self.last = (img, _Png(img))
        self.pending.append(self.ex.submit(_save_png, self.last[1], path))
        while len(self.pending) > self.limit:
            self.pending.pop(0).result()

    def close(self):
        try:
            for f in self.pending:
                f.result()
        finally:
            self.ex.shutdown(wait=True)


# ---------------------------------------------------------------- Paket
def export_package(project: Project, out_dir, progress: Progress | None = None, cancel: Cancel | None = None,
                   *, start: float | None = None, end: float | None = None) -> Path:
    """Schreibt das Overlay-Paket nach ``out_dir`` und gibt den Ordner zurück.

    ``start``/``end`` (Sekunden, optional) begrenzen den Zeitbereich (z. B. für Tests);
    Startzeiten in platzierung.csv bleiben ab Videobeginn gezählt.
    Abbruch über ``cancel()`` -> :class:`Cancelled`.

    Das Paket entsteht in einem Zwischenordner und ersetzt ein vorhandenes erst, wenn es fertig ist. So bleibt
    bei Abbruch oder Fehler das alte Paket heil, und es mischen sich keine alten Bilder unter die neuen
    (VEGAS läse sonst die überzähligen Bilder einer früheren, längeren Sequenz mit).
    """
    out = Path(out_dir)
    new_dir = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    for name in LAYER_ORDER:
        if (out / name).exists() and not (out / name).is_dir():
            raise FileExistsError(errno.EEXIST, "Datei statt Ordner", str(out / name))
    work = out / WORK_DIR
    if work.exists():
        shutil.rmtree(work)              # Rest eines abgestürzten Exports
    work.mkdir()
    done = False
    try:
        _write_package(project, work, progress, cancel, start, end)
        if cancel and cancel():
            raise Cancelled()
        _publish(work, out)
        done = True
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if new_dir and not done:
            try:
                out.rmdir()              # nur, wenn leer
            except OSError:
                pass
    return out


#: Zwischenordner im Zielordner (gleiches Laufwerk, damit das Umbenennen sofort geht)
WORK_DIR = "~dwteil"
OLD_DIR = "~dwalt"
PACKAGE_FILES = ("platzierung.csv", "Overlays_einfuegen.cs", "ANLEITUNG.txt")


def _is_ours(path: Path, layer: str) -> bool:
    """Stammt der Eintrag eines Ebenen-Ordners aus einem Export (und nicht vom Benutzer)?"""
    stem = rf"\d+m\d\d_\d\ds_{layer}"
    if path.is_dir():
        return bool(re.fullmatch(stem, path.name)) and all(
            re.fullmatch(stem + r"_\d{5}\.png", f.name) for f in path.iterdir())
    return bool(re.fullmatch(stem + r"\.png", path.name))


def _publish(work: Path, out: Path) -> None:
    """Fertiges Paket an seinen Platz schieben. Klappt das nicht (Datei in VEGAS geöffnet), bleibt das alte."""
    names = [*LAYER_ORDER, *PACKAGE_FILES]
    old = out / OLD_DIR
    n = 2
    while old.exists():                  # nie überschreiben: könnte ein altes Paket enthalten
        old = out / f"{OLD_DIR}{n}"
        n += 1
    old.mkdir()
    moves: list[tuple[Path, Path]] = []
    try:
        for a, b in [(out / x, old / x) for x in names] + [(work / x, out / x) for x in names]:
            if a.exists():
                replace_file(a, b)
                moves.append((a, b))
    except OSError:
        for a, b in reversed(moves):
            replace_file(b, a)
        old.rmdir()
        raise
    # eigene Dateien des Benutzers in den Ebenen-Ordnern behalten; alles andere ist das alte Paket
    try:
        for ly in LAYER_ORDER:
            for f in (list((old / ly).iterdir()) if (old / ly).is_dir() else []):
                if not _is_ours(f, ly):
                    (out / ly).mkdir(exist_ok=True)
                    if (out / ly / f.name).exists():
                        return           # Namensgleichheit: lieber den alten Ordner stehen lassen
                    replace_file(f, out / ly / f.name)
    except OSError:
        return
    shutil.rmtree(old, ignore_errors=True)


def _write_package(project: Project, out: Path, progress: Progress | None, cancel: Cancel | None,
                   start: float | None, end: float | None) -> None:
    st = R.state(project)
    fps = float(project.fps)
    size = (project.width, project.height)
    ivs = layer_intervals(project, start, end)
    frames = {ly: [(math.ceil(a * fps), int(b * fps)) for a, b in iv] for ly, iv in ivs.items()}
    total = sum(max(0, f1 - f0) for fr in frames.values() for f0, f1 in fr)
    done = 0
    rows: list[list] = []
    writer = _Writer()
    blank = Image.new("RGBA", size, (0, 0, 0, 0))
    blank_h = 0         # laufende Nummer je Bildinhalt: gleiche Nummer wie das Vorbild = gleiches Bild
    last_h = 0

    def report(text):
        if progress:
            progress(done, total, text)

    try:
        for name in LAYER_ORDER:
            if name not in frames:
                continue
            d = out / name
            d.mkdir(exist_ok=True)
            for (f0, f1) in frames[name]:
                s = {"mode": None, "seq": None, "n": 0, "seqf": 0, "rh": None, "rl": 0, "rs": 0, "rimg": None,
                     "pend": [], "made": False}

                def flush(keep=0):
                    while len(s["pend"]) > keep:
                        img_, path_ = s["pend"].pop(0)
                        if not s["made"]:
                            (d / s["seq"]).mkdir(exist_ok=True)
                            s["made"] = True
                        writer.submit(img_, str(path_))

                def close():
                    if s["mode"] == "seq":
                        flush()
                        if s["n"] > 0:
                            base = s["seq"]
                            rows.append([name, f"{s['seqf'] / fps:.4f}", f"{s['n'] / fps:.4f}", "sequenz",
                                         f"{name}/{base}/{base}_00000.png", s["n"]])
                    if s["mode"] == "still" and s["rimg"].getbbox() is not None:
                        fn = f"{tc(s['rs'] / fps)}_{name}.png"
                        writer.submit(s["rimg"], str(d / fn))
                        rows.append([name, f"{s['rs'] / fps:.4f}", f"{s['rl'] / fps:.4f}", "bild", f"{name}/{fn}", 1])
                    s["mode"] = None

                prev_key, prev_img, prev_h, prev_raw = None, None, None, None
                for f in range(f0, f1):
                    if cancel and (f - f0) % 8 == 0 and cancel():
                        raise Cancelled()
                    t = f / fps
                    key = R._key(st, t, name, size)
                    if key == prev_key:
                        img, h = prev_img, prev_h
                    elif key[0] == "leer":
                        img, h, prev_raw = blank, blank_h, None
                    else:
                        img = Image.new("RGBA", size, (0, 0, 0, 0))
                        R._draw_layer(img, st, t, name)
                        box = img.getbbox()
                        raw = (box, img.crop(box).tobytes()) if box else None     # nur der belegte Teil zählt
                        if raw is None:
                            img, h = blank, blank_h
                        elif raw == prev_raw:
                            img, h = prev_img, prev_h
                        else:
                            last_h += 1
                            h = last_h
                        prev_raw = raw
                    prev_key, prev_img, prev_h = key, img, h
                    done += 1
                    if done % 60 == 0:
                        report(f"{LAYER_TITLES[name]} {tc(t)}")
                    if s["mode"] == "still":
                        if h == s["rh"]:
                            s["rl"] += 1
                            continue
                        close()
                    if s["mode"] is None:
                        s.update(mode="seq", seq=f"{tc(f / fps)}_{name}", n=0, seqf=f, made=False, pend=[])
                        s["rh"], s["rl"], s["rs"], s["rimg"] = h, 0, f, img
                    if h == s["rh"]:
                        s["rl"] += 1
                    else:
                        s["rh"], s["rl"], s["rs"], s["rimg"] = h, 1, f, img
                    s["pend"].append((img, d / s["seq"] / f"{s['seq']}_{s['n']:05d}.png"))
                    flush(keep=MIN_STILL)
                    s["n"] += 1
                    if s["rl"] == MIN_STILL:
                        # die letzten MIN_STILL Bilder sind gleich -> nicht als Sequenz schreiben
                        del s["pend"][-MIN_STILL:]
                        s["n"] -= MIN_STILL
                        close()
                        s["mode"] = "still"
                close()
    finally:
        writer.close()

    rows.sort(key=lambda r: (LAYER_ORDER.index(r[0]), float(r[1])))
    with open(out / "platzierung.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# fps={fps:.6f}\nebene;start_s;dauer_s;typ;datei;bilder\n")
        for r in rows:
            f.write(";".join(str(x) for x in r) + "\n")
    shutil.copyfile(vegas_script_path(), out / "Overlays_einfuegen.cs")
    (out / "ANLEITUNG.txt").write_text(anleitung(project), encoding="utf-8")
    report("fertig")
    if progress:
        progress(total, total, "fertig")


def anleitung(project: Project) -> str:
    style = dict(R.list_styles()).get(R.S.resolve(project.style), project.style)
    fps_txt = f"{project.fps:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    head = f"OVERLAY-PAKET FÜR VEGAS PRO ({project.title}, Stil: {style})"
    n = project.product_count
    return f"""{head}
{"=" * len(head)}

Was drin ist
- tabelle/        Punktetabelle, nur dort, wo sie eingeblendet ist
- jetzt_im_test/  Einblendung "Jetzt im Test" oben links
- produktleiste/  Leiste 1-{n} unten, Namen erscheinen bei der Auflösung
- platzierung.csv Liste: Ebene, Startzeit (Sekunden ab Videobeginn), Dauer, Datei
- Overlays_einfuegen.cs  VEGAS-Skript, das alles automatisch einfügt

Alle Bilder sind PNG mit transparentem Hintergrund ({project.width}x{project.height}).
Ruhige Strecken sind ein einzelnes PNG mit Dauer, Animationen sind
PNG-Sequenzen (ein Unterordner pro Animation, {fps_txt} Bilder/s).
Dateinamen beginnen mit der Startzeit, z. B. 05m40_75s_tabelle.png = ab 5:40,75.

Automatisch einfügen (empfohlen)
1. Ganzen Ordner irgendwo lokal ablegen (Struktur nicht verändern).
2. In VEGAS den Cursor genau dorthin setzen, wo das Video bei 0:00 beginnt.
3. Extras > Skripterstellung > Skript ausführen... > Overlays_einfuegen.cs
4. platzierung.csv auswählen. Es entstehen drei neue Spuren ganz oben:
   "Overlay: Tabelle", "Overlay: Jetzt im Test", "Overlay: Produktleiste".
   Jede Ebene lässt sich einzeln stummschalten, verschieben oder löschen.

Von Hand einfügen
- Einzelbild: PNG auf eine Spur über dem Video ziehen, an die Startzeit
  legen und auf die Dauer aus platzierung.csv ziehen.
- Animation: Datei > Importieren > Medien..., erstes PNG im Unterordner
  wählen, Haken "Bildsequenz öffnen" setzen, Bildrate {fps_txt}.
- Falls der Hintergrund schwarz statt transparent ist: Rechtsklick auf
  das Medium > Eigenschaften > Alphakanal: "Direkt (unmaskiert)".
"""


# ---------------------------------------------------------------- Kontrollvideo
def _rate(fps: float) -> str:
    for num, den in ((60000, 1001), (30000, 1001), (24000, 1001)):
        if abs(fps - num / den) < 0.001:
            return f"{num}/{den}"
    return f"{fps:g}"


def explain_ffmpeg_error(stderr: str) -> str:
    """ffmpeg-Fehlerausgabe -> verständliche deutsche Meldung (mit den letzten Zeilen als Detail)."""
    low = stderr.lower()
    detail = "\n".join(stderr.strip().splitlines()[-3:])[-400:]
    if "no space left" in low or "disk full" in low:
        head = "Der Datenträger ist voll. Bitte Platz schaffen oder einen anderen Speicherort wählen."
    elif "permission denied" in low or "access is denied" in low:
        head = ("Keine Berechtigung, die Datei zu schreiben. Bitte einen anderen Ordner wählen oder die Datei "
                "schließen, falls sie gerade in einem Player geöffnet ist.")
    elif "invalid data found" in low or "moov atom not found" in low or "could not find codec" in low:
        head = "Das Video ist beschädigt oder hat ein nicht unterstütztes Format."
    elif "no such file" in low:
        head = "Eine Datei wurde nicht gefunden (Video verschoben oder Laufwerk getrennt?)."
    else:
        head = "Das Kontrollvideo konnte nicht erstellt werden (ffmpeg-Fehler)."
    return head + (f"\n\nDetails:\n{detail}" if detail else "")


def export_preview_video(project: Project, out_path, video=None, start: float = 0.0, end: float | None = None,
                         progress: Progress | None = None, cancel: Cancel | None = None) -> Path:
    """MP4 (H.264) mit Overlay über dem Video (ohne Video: grauer Hintergrund) zur Kontrolle.

    ``video``: Pfad (Standard: ``project.video``, falls vorhanden). ``start``/``end`` in
    Sekunden ab Videobeginn. Abbruch über ``cancel()`` -> :class:`Cancelled`.
    """
    from .tools import probe, require_tool, subprocess_kwargs

    ffmpeg = str(require_tool("ffmpeg"))
    out_path = Path(out_path)
    video = video if video is not None else (project.video or None)
    if video and not Path(video).is_file():
        raise FileNotFoundError(f"Video nicht gefunden: {video}")
    st = R.state(project)
    has_audio = False
    info = None
    if video:
        info = probe(video)
        if info is None or not info.video_codec:
            raise ValueError(f"Das Video „{Path(video).name}“ lässt sich nicht lesen (beschädigt, unvollständig "
                             "oder kein Videoformat). Für ein Kontrollvideo ohne Hintergrund das Video im "
                             "Projekt entfernen.")
        has_audio = info.audio_streams > 0
    if end is None:
        dur = info.duration if info else None
        end = dur if dur else st.tl.last_t + 20
    start = max(0.0, float(start))
    end = float(end)
    if not (math.isfinite(start) and math.isfinite(end)):
        raise ValueError("Start oder Ende ist ungültig")
    if end <= start:
        raise ValueError("Ende muss nach dem Start liegen")
    if info and info.duration:
        if start >= info.duration:
            raise ValueError(f"Der Startzeitpunkt liegt hinter dem Ende des Videos ({tc(info.duration)}).")
        end = min(end, info.duration)
    if video and out_path.exists() and os.path.samefile(video, out_path):
        raise ValueError("Das Kontrollvideo darf nicht das Originalvideo überschreiben. "
                         "Bitte einen anderen Dateinamen wählen.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        with open(out_path, "ab"):      # Schreibrechte/gesperrte Datei früh und verständlich melden
            pass
    # erst fertig schreiben, dann umbenennen: Abbruch/Fehler lassen ein älteres Kontrollvideo stehen
    tmp = out_path.with_name(f"{out_path.stem}.teil{out_path.suffix}")
    if video and tmp.exists() and os.path.samefile(video, tmp):
        raise ValueError("Bitte einen anderen Dateinamen wählen (die Zwischendatei wäre das Originalvideo).")
    with open(tmp, "wb"):
        pass
    fps = float(project.fps)
    rate = _rate(fps)
    W, H = project.width, project.height
    n = max(1, int((end - start) * fps))
    dur = n / fps
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y"]
    if video:
        cmd += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(video)]
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=0x5A6E82:s={W}x{H}:r={rate}:d={dur:.3f}"]
    # H.264 (yuv420p) braucht gerade Kantenlängen
    pad = ",pad=ceil(iw/2)*2:ceil(ih/2)*2" if W % 2 or H % 2 else ""
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", rate, "-i", "-",
            "-filter_complex", f"[0:v]scale={W}:{H},setsar=1[b];[b][1:v]overlay=format=auto:eof_action=pass{pad}[v]",
            "-map", "[v]"]
    if video and has_audio:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-r", rate,
            "-t", f"{dur:.3f}", "-movflags", "+faststart", str(tmp)]
    layers = [ly for ly in R.LAYERS if ly in R.enabled_layers(project)]
    size = (W, H)
    proc = None
    finished = threading.Event()

    def watch():
        # Hängt ffmpeg (z. B. Netzlaufwerk weg), wartet das Schreiben unten endlos: dann hier beenden
        while not finished.wait(0.25):
            if cancel():
                proc.kill()
                return
    try:
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err,
                                    **subprocess_kwargs())
            if cancel:
                threading.Thread(target=watch, daemon=True).start()
            prev_key, prev_bytes = None, None
            try:
                for i in range(n):
                    if cancel and i % 8 == 0 and cancel():
                        raise Cancelled()
                    t = start + i / fps
                    key = tuple(R._key(st, t, ly, size) for ly in layers)
                    if prev_bytes is None or key != prev_key:
                        img = Image.new("RGBA", size, (0, 0, 0, 0))
                        for ly in layers:
                            R._draw_layer(img, st, t, ly)
                        prev_bytes = img.tobytes()
                        prev_key = key
                    proc.stdin.write(prev_bytes)
                    if progress and i % 30 == 0:
                        progress(i, n, f"Kontrollvideo {tc(t)}")
                proc.stdin.close()
            except OSError:
                pass        # ffmpeg liest nicht weiter: fertig oder Fehler, entscheidet der Rückgabewert
            rc = proc.wait()
            if cancel and cancel():
                raise Cancelled()
            if rc != 0:
                err.seek(0)
                raise RuntimeError(explain_ffmpeg_error(err.read().decode("utf-8", "replace").strip()))
        replace_file(tmp, out_path)
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        try:
            tmp.unlink(missing_ok=True)      # halbe Datei nicht liegen lassen
        except OSError:
            pass
        raise
    finally:
        finished.set()
        if proc is not None and proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
    if progress:
        progress(n, n, "fertig")
    return out_path
