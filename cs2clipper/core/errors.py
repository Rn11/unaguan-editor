"""Fehlermeldungen von ffmpeg verständlich machen (für Schneiden und alle Exporte)."""
from __future__ import annotations

import re

CANCELLED = "abgebrochen"
TIMEOUT = "zeitlimit"
HUNG = "ffmpeg hat sich aufgehängt (Zeitlimit überschritten) und wurde beendet."
NO_PICTURE = ("Die Aufnahme enthält an dieser Stelle kein Bild. Vermutlich ist sie beschädigt oder endet früher "
              "(z. B. Aufnahme abgebrochen oder Datei nicht vollständig kopiert).")

_NO_SPACE = r"No space left on device|ENOSPC"
_LOCKED = r"Permission denied|Access is denied|EACCES"

#: (Muster in der ffmpeg-Ausgabe, deutsche Erklärung mit Lösungsvorschlag)
FFMPEG_ERRORS = [
    (_NO_SPACE,
     "Kein Speicherplatz mehr frei im Zielordner. Bitte Platz schaffen oder einen anderen Zielordner wählen."),
    (_LOCKED,
     "Keine Schreibrechte oder Datei gesperrt. Ist der Clip in einem anderen Programm geöffnet? "
     "Sonst einen anderen Zielordner wählen."),
    (r"moov atom not found|Invalid data found when processing input|could not find codec parameters|"
     r"End of file|Truncating packet|partial file",
     "Das Video ist beschädigt oder unvollständig (z. B. Aufnahme abgebrochen). "
     "Tipp: in OBS über Datei → Aufnahmen remuxen reparieren."),
    (r"Stream map '0:v:0' matches no streams|matches no streams",
     "Das Video enthält keine Videospur (nur Ton?)."),
    (r"No such file or directory",
     "Datei oder Ordner nicht gefunden – wurde das Video verschoben oder das Laufwerk getrennt?"),
    (r"Could not write header|Invalid argument.*\.(mp4|mkv)|codec not currently supported in container",
     "Dieses Videoformat passt nicht in die Zieldatei. Tipp: „Immer framegenau schneiden“ aktivieren "
     "(kodiert als MP4 neu)."),
]


def known_error(raw: str) -> bool:
    return any(re.search(pat, raw or "", re.I) for pat, _ in FFMPEG_ERRORS)


def retry_useless(raw: str) -> bool:
    """Hilft ein zweiter Versuch mit anderen Einstellungen (CPU statt Grafikkarte …) sicher nicht?"""
    return raw == CANCELLED or re.search(f"{_NO_SPACE}|{_LOCKED}", raw, re.I) is not None


def explain_ffmpeg_error(raw: str) -> str:
    """Englische ffmpeg-Meldung -> deutsche Erklärung (Original gekürzt in Klammern)."""
    raw = (raw or "").strip()
    if raw in (NO_PICTURE, HUNG):
        return raw
    if raw == TIMEOUT:
        return HUNG
    short = raw.splitlines()[-1][:200] if raw else ""
    for pat, text in FFMPEG_ERRORS:
        if re.search(pat, raw, re.I):
            return f"{text} (ffmpeg: {short})"
    return f"ffmpeg-Fehler: {short or 'unbekannt'}"
