"""Rohschnitt an VEGAS Pro übergeben, dort bleibt alles bearbeitbar.

``<Name>_VEGAS/`` enthält:

* ``Folge_einfuegen.cs``: Skript für ``Extras > Skripterstellung > Skript ausführen``. Legt Szenen aus den
  Originalaufnahmen, Zooms als Pan/Crop-Keyframes, Texte, Karten, Schnellvorlauf, Lautstärke und Blenden an.
* ``bilder/``: Texte und Karten als durchsichtige PNG-Bilder.
* ``Nur_Schnitte.txt``: die Schnitte als EDL (siehe :mod:`.vegas`), falls das Skript nicht läuft.

Das Skript ist gegen die dokumentierte Schnittstelle geschrieben, aber noch nicht in einem echten VEGAS gelaufen.
Jede Szene steht darum in einem eigenen ``try``, am Ende meldet es, was nicht ging.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

from . import tiktok, vegas
from .cutting import _run_ffmpeg
from .episode import CARD, CLIP, Episode, Shot
from .episode_render import Renderer, RenderError, _is_image, ass_text
from .errors import CANCELLED, explain_ffmpeg_error
from .fsutil import discard
from .notes import describe_os_error
from .zoom import RAMP

SCRIPT = "Folge_einfuegen.cs"
EDL = "Nur_Schnitte.txt"

_HEAD = r"""// VEGAS Pro Skript, erzeugt vom CS2 Clipper: legt den Rohschnitt ab der Cursorposition auf neue Spuren.
// Benutzung: Extras > Skripterstellung > Skript ausführen... > diese Datei wählen.
// VEGAS 13 und älter: "ScriptPortal.Vegas" in der using-Zeile durch "Sony.Vegas" ersetzen.
using System;
using System.IO;
using System.Collections.Generic;
using System.Windows.Forms;
using ScriptPortal.Vegas;

public class EntryPoint
{
    Vegas app;
    Timecode anfang;
    VideoTrack bild, text;
    List<AudioTrack> ton = new List<AudioTrack>();
    List<string> fehler = new List<string>();
    Dictionary<string, Media> medien = new Dictionary<string, Media>();
    int ok = 0;

    Timecode T(double s) { return Timecode.FromSeconds(s); }

    Media Datei(string pfad)
    {
        if (!medien.ContainsKey(pfad))
        {
            if (!File.Exists(pfad)) throw new Exception("Datei nicht gefunden: " + pfad);
            medien[pfad] = new Media(pfad);
        }
        return medien[pfad];
    }

    // zooms: je fünf Werte (von, bis, Verschiebung x, Verschiebung y, Größe des Ausschnitts), Sekunden ab Szene,
    // Verschiebung als Anteil der Bildgröße
    void Szene(string pfad, double start, double laenge, double ab, double tempo, double dB,
               double ein, double aus, bool grau, double[] zooms)
    {
        try
        {
            Media m = Datei(pfad);
            VideoStream vs = (VideoStream)m.GetVideoStreamByIndex(0);
            VideoEvent ev = bild.AddVideoEvent(anfang + T(start), T(laenge));
            Take take = ev.AddTake(vs);
            ev.PlaybackRate = tempo;
            take.Offset = T(ab);
            ev.ResampleMode = VideoResampleMode.Disable;
            if (ein > 0) ev.FadeIn.Length = T(ein);
            if (aus > 0) ev.FadeOut.Length = T(aus);
            for (int i = 0; i + 4 < zooms.Length; i += 5)
                Zoom(ev, vs, zooms[i], zooms[i + 1], zooms[i + 2], zooms[i + 3], zooms[i + 4]);
            if (grau) Grau(ev);
            TrackEventGroup gruppe = new TrackEventGroup();
            app.Project.TrackEventGroups.Add(gruppe);
            gruppe.Add(ev);
            int k = -1;
            foreach (MediaStream strom in m.Streams)
            {
                if (!(strom is AudioStream)) continue;
                k++;
                while (ton.Count <= k)
                {
                    AudioTrack neu = new AudioTrack(app.Project, app.Project.Tracks.Count, "Folge: Ton " + (ton.Count + 1));
                    app.Project.Tracks.Add(neu);
                    ton.Add(neu);
                }
                AudioEvent a = ton[k].AddAudioEvent(anfang + T(start), T(laenge));
                Take at = a.AddTake(strom);
                a.PlaybackRate = tempo;
                at.Offset = T(ab);
                a.FadeIn.Gain = (float)Math.Pow(10, Math.Min(0, dB) / 20);
                if (ein > 0) a.FadeIn.Length = T(ein);
                if (aus > 0) a.FadeOut.Length = T(aus);
                gruppe.Add(a);
            }
            ok++;
        }
        catch (Exception e) { fehler.Add(Path.GetFileName(pfad) + " bei " + T(start) + ": " + e.Message); }
    }

    void Zoom(VideoEvent ev, VideoStream vs, double von, double bis, double x, double y, double g)
    {
        double r = Math.Min(@RAMP@, (bis - von) / 3);
        double[] zeit = { von, von + r, bis - r, bis };
        for (int i = 0; i < 4; i++)
        {
            VideoMotionKeyframe k = new VideoMotionKeyframe(T(zeit[i]));
            ev.VideoMotion.Keyframes.Add(k);
            k.Type = VideoKeyframeType.Smooth;
            if (i == 1 || i == 2)
            {
                k.ScaleBy(new VideoMotionVertex((float)g, (float)g));
                k.MoveBy(new VideoMotionVertex((float)(x * vs.Width), (float)(y * vs.Height)));
            }
        }
    }

    void Grau(VideoEvent ev)
    {
        foreach (string name in new string[] { "VEGAS Black and White", "Black and White", "Schwarzwei\u00df" })
        {
            PlugInNode p = app.VideoFX.GetChildByName(name);
            if (p != null) { ev.Effects.Add(new Effect(p)); return; }
        }
        fehler.Add("Schwarzwei\u00df-Effekt nicht gefunden (bei " + ev.Start + "), bitte von Hand");
    }

    void Bild(string name, double start, double laenge, double ein, double aus)
    {
        try
        {
            string pfad = Path.Combine(Path.GetDirectoryName(Script.File), Path.Combine("bilder", name));
            VideoStream vs = (VideoStream)Datei(pfad).GetVideoStreamByIndex(0);
            vs.AlphaChannel = VideoAlphaType.Straight;
            VideoEvent ev = text.AddVideoEvent(anfang + T(start), T(laenge));
            ev.AddTake(vs);
            if (ein > 0) ev.FadeIn.Length = T(ein);
            if (aus > 0) ev.FadeOut.Length = T(aus);
            ok++;
        }
        catch (Exception e) { fehler.Add(name + ": " + e.Message); }
    }

    public void FromVegas(Vegas vegas)
    {
        app = vegas;
        anfang = vegas.Transport.CursorPosition;
        text = new VideoTrack(vegas.Project, 0, "Folge: Texte und Karten");
        vegas.Project.Tracks.Add(text);
        bild = new VideoTrack(vegas.Project, 1, "Folge: Bild");
        vegas.Project.Tracks.Add(bild);
"""
_TAIL = r"""
        string msg = ok + " Teile eingef\u00fcgt.";
        if (fehler.Count > 0) msg += "\n\nDas ging nicht:\n" + string.Join("\n", fehler.ToArray());
        MessageBox.Show(msg, "Rohschnitt einf\u00fcgen");
    }
}
"""


def _cs(text: str) -> str:
    """C#-Zeichenkette, nur ASCII: So ist egal, mit welchem Zeichensatz VEGAS die Datei liest."""
    out = []
    for ch in text:
        if ch in "\\\"":
            out.append("\\" + ch)
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        else:
            data = ch.encode("utf-16-be", "surrogatepass")
            out += [f"\\u{data[i]:02x}{data[i + 1]:02x}" for i in range(0, len(data), 2)]
    return '"' + "".join(out) + '"'


def _n(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


def _zoom_values(s: Shot) -> list[float]:
    out: list[float] = []
    free = 0.0
    for z in sorted(s.zooms, key=lambda z: z.start):        # wie zoom.filter_chain: nie überlappend
        a, b = max(free, z.start - s.start), min(s.end, z.start + z.duration) - s.start
        if b - a < 0.2 or z.size >= 0.999:
            continue
        out += [a / s.speed, b / s.speed, z.x + z.size / 2 - 0.5, z.y + z.size / 2 - 0.5, z.size]
        free = b
    return out


def script_text(ep: Episode, pictures: list[tuple[str, float, float, float, float]]) -> str:
    """``pictures``: (Dateiname, Beginn in der Folge, Länge, Einblenden, Ausblenden)."""
    lines = []
    starts = ep.starts()
    for i, s in enumerate(ep.shots):
        if s.kind == CARD:
            continue
        gain = s.gain - (9.0 if s.speed > 1.5 else 0.0)
        zooms = ", ".join(_n(v) for v in _zoom_values(s))
        lines.append(f"        Szene({_cs(str(Path(s.source).absolute()))}, {_n(starts[i])}, {_n(starts[i + 1] - starts[i])}, "
                     f"{_n(s.start)}, {_n(s.speed)}, {_n(gain)}, {_n(s.fade_in)}, {_n(s.fade_out)}, "
                     f"{'true' if s.gray else 'false'}, new double[] {{{zooms}}});")
    for name, start, length, fade_in, fade_out in pictures:
        lines.append(f"        Bild({_cs(name)}, {_n(start)}, {_n(length)}, {_n(fade_in)}, {_n(fade_out)});")
    return _HEAD.replace("@RAMP@", str(RAMP)) + "\n".join(lines) + "\n" + _TAIL


def edl_text(ep: Episode) -> str:
    """Nur die Schnitte, Karten bleiben als Lücke. Zooms und Texte kennt das Format nicht."""
    starts = ep.starts()
    lines = [";".join(f'"{f}"' for f in vegas.FIELDS)]
    eid = 1
    for track, media in ((vegas.TRACK_VIDEO, "VIDEO"), (vegas.TRACK_AUDIO, "AUDIO")):
        for i, s in enumerate(ep.shots):
            if s.kind == CARD or (media == "AUDIO" and _is_image(s)):
                continue
            ev = vegas.VegasEvent(Path(s.source).absolute(), s.start, starts[i + 1] - starts[i])
            row = vegas._row(eid, track, starts[i], ev, media)
            row[vegas.FIELDS.index("PlayRate")] = f"{s.speed:.6f}"
            row[vegas.FIELDS.index("StreamLength")] = vegas._ms(s.end - s.start)
            lines.append("; ".join(row))
            eid += 1
    return "\r\n".join(lines) + "\r\n"


def _picture(r: Renderer, ep: Episode, ass: str, at: float, out: Path, cancel: threading.Event | None) -> None:
    work = r.folder / "bild"
    work.mkdir(parents=True, exist_ok=True)
    (work / "text.ass").write_text(ass, encoding="utf-8")
    fonts = "../" + r._fonts_dir().name
    cmd = [str(r.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"color=c=black@0:s={ep.width}x{ep.height}:r=25,format=rgba", "-vf",
           # erst hier: ffmpeg setzt den Beginn einer Quelle sonst wieder auf 0
           f"setpts=PTS+{at:.3f}/TB,ass=text.ass:fontsdir={fonts}:alpha=1,format=rgba", "-frames:v", "1", "-update", "1", str(out.absolute())]
    ok, err = _run_ffmpeg(cmd, out, cancel, 60, cwd=work)
    if not ok:
        raise RenderError(CANCELLED if err == CANCELLED else explain_ffmpeg_error(err))


def export(ep: Episode, folder: str | Path, r: Renderer, cancel: threading.Event | None = None,
           progress=lambda *_a: None) -> Path:
    """Paket für VEGAS schreiben, liefert den Pfad des Skripts. RenderError mit deutscher Meldung."""
    folder = Path(folder)
    pictures: list[tuple[str, float, float, float, float]] = []
    starts = ep.starts()
    try:
        r.folder.mkdir(parents=True, exist_ok=True)
        (folder / "bilder").mkdir(parents=True, exist_ok=True)
        for old in (folder / "bilder").glob("[0-9][0-9][0-9]_*.png"):       # vom letzten Mal
            discard(old, tries=1)
        for i, s in enumerate(ep.shots):
            # nur Texte, der Pfeil des Schnellvorlaufs läuft über die ganze Szene
            items = [(s.texts[k:k + 1], []) for k in range(len(s.texts)) if s.texts[k].text.strip()]
            items += [([], [w]) for w in _cues(s, r.style)]
            for texts, words in items:
                only = replace(s, texts=texts, words=[x for w in words for x in w], speed=1.0, end=s.end)
                items_ass = ass_text(only, r.style, ep.width, ep.height)
                for a, b in _spans(items_ass):
                    t0, t1 = a / s.speed, b / s.speed
                    name = f"{len(pictures) + 1:03d}_text.png"
                    _picture(r, ep, items_ass, (a + b) / 2, folder / "bilder" / name, cancel)
                    pictures.append((name, starts[i] + t0, t1 - t0, s.fade_in if s.kind == CARD else 0.0,
                                     s.fade_out if s.kind == CARD else 0.0))
            if s.kind == CLIP and s.speed > 1.5:
                name = f"{len(pictures) + 1:03d}_schnellvorlauf.png"
                _picture(r, ep, ass_text(replace(s, texts=[], words=[]), r.style, ep.width, ep.height),
                         s.length / 2, folder / "bilder" / name, cancel)
                pictures.append((name, starts[i], starts[i + 1] - starts[i], 0.0, 0.0))
            progress(i + 1, len(ep.shots), s.label)
        # mit BOM: C#-Compiler lesen die Umlaute in den Kommentaren dann richtig
        (folder / SCRIPT).write_text(script_text(ep, pictures), encoding="utf-8-sig")
        text = edl_text(ep)
        try:
            (folder / EDL).write_bytes(text.encode("cp1252"))
        except UnicodeEncodeError:
            (folder / EDL).write_bytes(text.encode("utf-8-sig"))
        return folder / SCRIPT
    except OSError as e:
        raise RenderError(describe_os_error(e, e.filename or folder)) from e


def _cues(s: Shot, style: tiktok.SubStyle) -> list[list]:
    """Untertitel der Szene, je Einblendung eine Wortliste."""
    inside = [w for w in s.words if w.end > s.start and w.start < s.end]
    return [c.words for c in tiktok.cues_for(inside, style, tiktok.QUER)] if inside else []


def _spans(ass: str) -> list[tuple[float, float]]:
    """(von, bis) jeder Zeile einer ASS-Datei. KOBE hat zwei: „KO“ und „BE“."""
    def sec(t: str) -> float:
        h, m, s = t.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    out = []
    for line in ass.splitlines():
        if line.startswith("Dialogue:"):
            _layer, a, b, *_rest = line.split(",", 3)
            out.append((sec(a), sec(b)))
    return out
