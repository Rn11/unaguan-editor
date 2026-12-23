"""Parser für frei formatierte CS2-Timestamp-Notizen.

Format (so wie die Notizen geschrieben werden)::

    *cs2_004:   [vorher cs2_005_full vod]   <- Videoname, optional Notiz, * = schon in Vegas
    0:00        3:20~       viel schnibbeln <- Start, Ende, Kommentar (~ = ungefähr)
    [23:45      24:02]                      <- [ ] = nur vielleicht brauchbar
    5:01:50~    5:02:42~                    <- h:mm:ss bei langen VODs
    17:18       17:45       vllt erst ab 17:32
    nix lol                                 <- Zeile ohne Zeit = Notiz

Der Parser verschluckt nie still Fehler: Alles Auffällige landet als
:class:`Issue` in ``NotesDoc.issues``, wo möglich mit einem Korrekturvorschlag
(:class:`Fix`), den die App auf Wunsch in die Notizdatei zurückschreibt.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Iterable, NamedTuple

from .fsutil import replace_retry

# Zeit: m:ss, mm:ss, h:mm:ss (auch mit . statt :), optional ~ dahinter
TIME_RE = re.compile(r"(?<![\d:.])(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?(?![\d])\s*(~)?")
# Zeile beginnt mit etwas Zeitähnlichem, das TIME_RE nicht erkennt (z.B. "12;30", "12,30", "1230")
UNREADABLE_TIME_RE = re.compile(r"^\d{1,2}\s?[;,'´`]\s?\d{2}|^\d{3,6}\s")
# Weitere Zeilenanfänge, die nach (kaputter) Zeit aussehen: "1:5", "1: 05", "12:3a", "100:00", "1:2:3:4"
TIMEISH_RE = re.compile(r"^\d{1,3}\s?[:.;,'´`]\s?\d")
# Lockere Zeit für Korrekturvorschläge: Trenner ; , ' ´ ` und Leerzeichen um den Trenner
LOOSE_TIME_RE = re.compile(r"(?<![\d:.])(\d{1,3})\s?[:.;,'´`]\s?(\d{1,2})(?:\s?[:.;,]\s?(\d{1,2}))?(?![\d:.])")
HEADER_START_RE = re.compile(r"^[a-z]{2,3}\d?[_:]", re.I)
GENERIC_HEADER_RE = re.compile(r"^\s*(\*)?\s*([^\W\d][\w\-.]{2,}):\s*$")
NAME_NUM_RE = re.compile(r"^(.*?)(\d+)(\D*)$")
# Anfang einer Clipzeile: * (markiert), x (aussortiert, direkt vor [ oder Zeit), [ (vielleicht)
PREFIX_RE = re.compile(r"^\s*(\*)?\s*([xX](?=\s*[\[\d]))?\s*(\[)?\s*")

LONG_CLIP_SECONDS = 600
#: Größere Dateien sind sicher keine Notizdatei (z.B. versehentlich ein Video gewählt).
MAX_NOTES_BYTES = 20 * 1024 * 1024


class NotesFileError(OSError):
    """Notizdatei kann nicht sinnvoll gelesen werden. Die Meldung ist deutsch und für Nutzer gedacht."""
FREITEXT = "Freitext"

FEHLER = "Fehler"
WARNUNG = "Warnung"
HINWEIS = "Hinweis"


# --------------------------------------------------------------------------- Zeit


def fmt(sec: float, force_hours: bool = False) -> str:
    sec = int(round(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h or force_hours:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def parse_time_match(m: re.Match) -> tuple[int, bool]:
    a, b, c = m.group(1), m.group(2), m.group(3)
    if c is None:
        sec = int(a) * 60 + int(b)
    else:
        sec = int(a) * 3600 + int(b) * 60 + int(c)
    return sec, bool(m.group(4))


def parse_time_str(s: str) -> int | None:
    """'1:02:03' / '12:30' -> Sekunden, sonst None."""
    m = TIME_RE.fullmatch(s.strip())
    if not m:
        return None
    return parse_time_match(m)[0]


def _digits_span(m: re.Match) -> tuple[int, int]:
    end = m.end(3) if m.group(3) is not None else m.end(2)
    return m.start(1), end


def _valid_time_text(t: str) -> int | None:
    parts = re.split(r"[:.]", t)
    if len(parts) == 2:
        mi, s = parts
        if len(s) != 2 or int(s) >= 60:
            return None
        return int(mi) * 60 + int(s)
    if len(parts) == 3:
        h, mi, s = parts
        if len(mi) != 2 or len(s) != 2 or int(mi) >= 60 or int(s) >= 60:
            return None
        return int(h) * 3600 + int(mi) * 60 + int(s)
    return None


def time_variants(t: str) -> list[tuple[str, int, str]]:
    """Mögliche Tippfehler-Korrekturen einer Zeit.

    Liefert (text, sekunden, art) mit art = 'dreher' (zwei benachbarte Ziffern
    vertauscht) oder 'ziffer' (eine Ziffer falsch).
    """
    out: dict[str, tuple[int, str]] = {}
    chars = list(t)
    digit_pos = [i for i, ch in enumerate(chars) if ch.isdigit()]
    # Dreher (auch über den Doppelpunkt hinweg, z.B. 41:01 -> 14:01)
    for a, b in zip(digit_pos, digit_pos[1:]):
        c = chars[:]
        c[a], c[b] = c[b], c[a]
        s = "".join(c)
        if s != t:
            v = _valid_time_text(s)
            if v is not None:
                out.setdefault(s, (v, "dreher"))
    for i in digit_pos:
        for d in "0123456789":
            if d == chars[i]:
                continue
            c = chars[:]
            c[i] = d
            s = "".join(c)
            v = _valid_time_text(s)
            if v is not None:
                out.setdefault(s, (v, "ziffer"))
    return [(s, v, k) for s, (v, k) in out.items()]


# --------------------------------------------------------------------------- Daten


@dataclass
class Fix:
    """Ersetzt eine komplette Zeile der Notizen (1-basiert)."""

    line: int
    old_text: str
    new_text: str
    description: str


@dataclass
class Issue:
    line: int
    video: str
    severity: str
    kind: str
    message: str
    source: str = ""
    fix: Fix | None = None
    alternatives: list[Fix] = field(default_factory=list)

    def __str__(self) -> str:  # für probleme.txt
        where = f"Zeile {self.line}" + (f" ({self.video})" if self.video else "")
        s = f"{where}: [{self.severity}] {self.message}"
        if self.fix:
            s += f"  -> Vorschlag: {self.fix.description}"
        return s


@dataclass
class Clip:
    nr: int
    start: int
    end: int
    start_appr: bool
    end_appr: bool
    optional: bool
    marked: bool
    comment: str
    line: int
    alt_start: list[int] = field(default_factory=list)
    alt_end: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bad_time: bool = False  # Start/Ende enthält ungültige Minuten/Sekunden (z.B. 12:75)
    rejected: bool = False  # "x" vor der Zeile: beim Sichten aussortiert, wird nie geschnitten
    duplicate_of: int | None = None  # Zeile eines gleichen Clips weiter oben (Start und Ende gleich)

    @property
    def duration(self) -> int:
        return self.end - self.start

    @property
    def valid(self) -> bool:
        """Nur gültige Clips werden geschnitten (doppelte Clips nur einmal)."""
        return self.end > self.start and not self.bad_time and self.duplicate_of is None

    @property
    def warn(self) -> str:
        return "; ".join(self.warnings)


@dataclass
class VideoGroup:
    name: str
    raw: str
    note: str
    star: bool
    line: int
    source: str = ""
    clips: list[Clip] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    duplicate: bool = False

    @property
    def display_name(self) -> str:
        return self.name or "(ohne Videoname)"

    @property
    def max_time(self) -> int:
        return max((max(c.start, c.end) for c in self.clips), default=0)

    @property
    def key(self) -> str:
        return vkey(self.name)


@dataclass
class NotesDoc:
    source: str  # Pfad oder FREITEXT
    lines: list[str]
    groups: list[VideoGroup]
    issues: list[Issue]
    bom: bool = False
    newline: str = "\n"
    trailing_newline: bool = True
    encoding: str = "utf-8"           # Kodierung der Datei, beim Speichern beibehalten
    mtime_ns: int | None = None       # Änderungszeit beim Einlesen (Schutz vor Überschreiben)
    digest: bytes | None = None       # Prüfsumme des eingelesenen Dateiinhalts (dito)

    @property
    def is_file(self) -> bool:
        return self.source != FREITEXT

    def text(self) -> str:
        t = self.newline.join(self.lines)
        return t + (self.newline if self.trailing_newline and self.lines else "")

    @property
    def clip_count(self) -> int:
        return sum(len(g.clips) for g in self.groups)


# --------------------------------------------------------------------------- Namen


def normalize_name(raw: str) -> str:
    """Tippfehler im Videonamen glätten: 'cs2:002' 'cs_012' 'sc2_020' -> cs2_..."""
    n = raw.strip().strip(":").strip()
    return re.sub(r"^(cs2|cs|sc2|sc)[_:]", "cs2_", n, flags=re.I)


def vkey(name: str) -> str:
    """Vergleichsschlüssel für Video-/Gruppennamen."""
    return re.sub(r"[\s_\-]+", "_", normalize_name(name).lower())


def _is_header(line: str) -> tuple[str, str, bool] | None:
    """Erkennt eine Videoüberschrift. Der Name muss mindestens eine Ziffer
    enthalten, damit Notizzeilen wie ``ok: passt`` nicht als Video gelten."""
    h = _is_header_raw(line)
    if h and not re.search(r"\d", h[0]):
        return None
    if h is None:
        # Freie Videonamen wie "aufnahme_abend:" – nur wenn die Zeile allein aus dem
        # Namen besteht und dieser _ oder - enthält (Notizen wie "ok:" bleiben Notizen).
        m = GENERIC_HEADER_RE.match(line)
        if m and re.search(r"[_\-]", m.group(2)):
            return m.group(2), "", bool(m.group(1))
    return h


def _is_header_raw(line: str) -> tuple[str, str, bool] | None:
    s = line.lstrip().lstrip("*").strip()
    if not s or not s[0].isalpha():
        return None
    star = line.lstrip().startswith("*")
    first = re.split(r"\t|\s{2,}", s, maxsplit=1)
    left = first[0].strip()
    if not left.endswith(":"):
        # z.B. "cs2_005_full vod:" ohne Tab dahinter
        m = re.match(r"^(.*?):\s*(.*)$", s)
        if not m or not HEADER_START_RE.match(s):
            return None
        # "cs2:002" -> der erste Doppelpunkt gehört zum Namen
        name, rest = m.group(1), m.group(2)
        if re.fullmatch(r"[a-z]{2,3}\d?", name, re.I):
            m2 = re.match(r"^(\S+?):\s*(.*)$", rest)
            if m2 and HEADER_START_RE.match(s):
                return f"{name}:{m2.group(1)}", m2.group(2), star
        return name, rest, star
    if not HEADER_START_RE.match(left):
        return None
    note = first[1].strip() if len(first) > 1 else ""
    return left[:-1], note, star


# --------------------------------------------------------------------------- Parser


def split_lines(text: str) -> list[str]:
    """Zeilen wie in jedem Editor. ``str.splitlines`` trennt auch an Seitenvorschub, U+2028 u. ä.;
    dann stimmten die Zeilennummern nicht mehr, und beim Speichern würden daraus Zeilenumbrüche."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines[-1]:
        lines.pop()
    return lines


class _Time(NamedTuple):
    """Eine Zeitangabe in einer Notizzeile."""
    start: int                  # Zeichenbereich in der Zeile (mit ~)
    end: int
    seconds: int
    approx: bool
    span: tuple[int, int]       # nur die Ziffern
    valid: bool                 # Minuten/Sekunden unter 60


class _Line(NamedTuple):
    """Was in einer Notizzeile steht, unabhängig von den Zeilen drumherum."""
    header: tuple[str, str, bool] | None
    prefix_len: int = 0
    marked: bool = False
    rejected: bool = False
    optional: bool = False
    times: tuple[_Time, ...] = ()


# Nach jeder Änderung im Player wird die ganze Datei neu eingelesen, dabei sind fast alle Zeilen gleich.
@lru_cache(maxsize=50_000)
def _read_line(line: str) -> _Line:
    h = _is_header(line)
    if h:
        return _Line(h)
    m = PREFIX_RE.match(line)
    times = []
    for t in TIME_RE.finditer(line):
        span = _digits_span(t)
        times.append(_Time(t.start(), t.end(), *parse_time_match(t), span,
                           _valid_time_text(line[span[0]:span[1]]) is not None))
    return _Line(None, m.end(), bool(m.group(1)), bool(m.group(2)), bool(m.group(3)), tuple(times))


def parse_text(text: str, source: str = FREITEXT) -> NotesDoc:
    if text.startswith("﻿"):
        text = text[1:]
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing = text.endswith(("\n", "\r"))
    lines = split_lines(text)
    groups: list[VideoGroup] = []
    issues: list[Issue] = []
    cur: VideoGroup | None = None
    src_label = Path(source).name if source != FREITEXT else FREITEXT

    def issue(ln, video, sev, kind, msg, fix=None, alts=()):
        issues.append(Issue(ln, video, sev, kind, msg, src_label, fix, list(alts)))

    for ln, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        header, prefix_len, marked, rejected, optional, times = _read_line(line)
        if header:
            raw, note, star = header
            name = normalize_name(raw)
            cur = VideoGroup(name=name, raw=raw, note=note, star=star, line=ln, source=source)
            groups.append(cur)
            if name != raw.strip():
                new_line = line.replace(raw, name, 1)
                issue(ln, name, WARNUNG, "name",
                      f"Videoname '{raw}' sieht nach Tippfehler aus, gelesen als '{name}'",
                      Fix(ln, line, new_line, f"'{raw}' → '{name}'"))
            continue

        if len(times) < 2 or times[0].start > prefix_len + 1:
            if cur is not None:
                cur.notes.append(s)
            if times and times[0].start <= prefix_len + 1:
                issue(ln, cur.name if cur else "", HINWEIS, "einzelzeit",
                      f"Nur eine Zeit gefunden, nicht als Clip übernommen: {s}")
            elif UNREADABLE_TIME_RE.match(line[prefix_len:]) or TIMEISH_RE.match(line[prefix_len:]):
                fixes = _suggest_unreadable_fixes(line, ln)
                issue(ln, cur.name if cur else "", WARNUNG, "unlesbare_zeit",
                      f"Zeile beginnt wie eine Zeitangabe, wurde aber nicht erkannt (als Notiz behandelt): {s}",
                      fixes[0] if fixes else None, fixes[1:4])
            continue

        if cur is None:
            cur = VideoGroup(name="", raw="", note="", star=False, line=ln, source=source)
            groups.append(cur)
            issue(ln, "", HINWEIS, "ohne_name",
                  "Clips ohne vorherigen Videonamen – werden einem Video per Plausibilität zugeordnet")

        t0, t1 = times[0], times[1]
        comment = line[t1.end:].strip()
        comment = comment.lstrip("]").strip()
        comment_offset = t1.end

        alt_start: list[int] = []
        alt_end: list[int] = []
        for t in times[2:]:
            before = line[max(comment_offset, t.start - 15):t.start].lower()
            is_end = "bis" in before
            (alt_end if is_end else alt_start).append(t.seconds)

        clip = Clip(nr=len(cur.clips) + 1, start=t0.seconds, end=t1.seconds,
                    start_appr=t0.approx, end_appr=t1.approx,
                    optional=optional, marked=marked, comment=comment, line=ln,
                    alt_start=alt_start, alt_end=alt_end, rejected=rejected)
        clip._times = times  # type: ignore[attr-defined]
        cur.clips.append(clip)

    # ----- Prüfungen mit Kontext (Nachbarclips, Nachbarvideos)
    for g in groups:
        for i, c in enumerate(g.clips):
            prev_c = g.clips[i - 1] if i > 0 else None
            next_c = g.clips[i + 1] if i + 1 < len(g.clips) else None
            line = lines[c.line - 1]
            t0, t1, *others = c._times  # type: ignore[attr-defined]
            s0, s1 = t0.span, t1.span
            for label, time in (("Start", t0), ("Ende", t1)):
                if not time.valid:
                    span = time.span
                    txt = line[span[0]:span[1]]
                    c.bad_time = True
                    msg = f"{label} '{txt}' ist keine gültige Zeit (Minuten/Sekunden über 59)"
                    c.warnings.append(msg)
                    fixes = _suggest_bad_time_fix(line, txt, span, label, c, prev_c)
                    issue(c.line, g.display_name, FEHLER, "ungueltige_zeit", msg + " – Clip wird nicht geschnitten",
                          fixes[0] if fixes else None, fixes[1:4])
            if c.end <= c.start and not c.bad_time:
                msg = f"Ende ({fmt(c.end)}) liegt vor dem Start ({fmt(c.start)})" if c.end < c.start \
                    else f"Start und Ende sind gleich ({fmt(c.start)})"
                c.warnings.append(msg)
                fixes = _suggest_order_fix(line, c, s0, s1, prev_c, next_c)
                issue(c.line, g.display_name, FEHLER, "ende_vor_start", msg + " – Clip wird nicht geschnitten",
                      fixes[0] if fixes else None, fixes[1:4])
            lo, hi = min(c.start, c.end), max(c.start, c.end)
            for other in others:
                t, span = other.seconds, other.span
                if not (lo <= t <= hi):
                    msg = f"Zeit {fmt(t)} im Kommentar liegt außerhalb des Clips ({fmt(c.start)}–{fmt(c.end)})"
                    c.warnings.append(msg)
                    fixes = _suggest_alt_fix(line, c.line, t, span, lo, hi)
                    issue(c.line, g.display_name, WARNUNG, "alt_ausserhalb", msg,
                          fixes[0] if fixes else None, fixes[1:4])
            if c.duration > LONG_CLIP_SECONDS:
                msg = f"Sehr langer Clip ({fmt(c.duration)})"
                c.warnings.append(msg)
                issue(c.line, g.display_name, HINWEIS, "lang", msg)
        _check_duplicates_and_overlaps(g, lines, issue)

    seen: dict[str, int] = {}
    all_keys = {g.key for g in groups if g.name}
    for i, g in enumerate(groups):
        if not g.name:
            continue
        if g.key in seen:
            g.duplicate = True
            prev_g = groups[i - 1] if i > 0 else None
            next_g = groups[i + 1] if i + 1 < len(groups) else None
            ctx = f"steht zwischen {prev_g.display_name if prev_g else '-'} und {next_g.display_name if next_g else '-'}"
            fix = _suggest_duplicate_fix(lines[g.line - 1], g, prev_g, next_g, all_keys)
            issue(g.line, g.name, FEHLER, "doppelt",
                  f"Videoname '{g.name}' kommt doppelt vor (erstmals Zeile {seen[g.key]}), {ctx} – "
                  "wird erst nach Korrektur geschnitten", fix)
        else:
            seen[g.key] = g.line

    for g in groups:
        for c in g.clips:
            if hasattr(c, "_times"):
                del c._times
    if not any(g.clips for g in groups):
        if not any(x.strip() for x in lines):
            issue(1, "", WARNUNG, "leer", "Die Notizen sind leer – keine Clips gefunden")
        else:
            issue(1, "", WARNUNG, "keine_clips",
                  "Keine einzige Zeile mit Start- und Endzeit gefunden – ist das die richtige Notizdatei? "
                  "Erwartet wird z. B. 'cs2_001:' und darunter '12:30  12:55  Kommentar'")
    issues.sort(key=lambda x: x.line)
    return NotesDoc(source=source, lines=lines, groups=groups, issues=issues,
                    newline=newline, trailing_newline=trailing)


def _check_duplicates_and_overlaps(g: VideoGroup, lines: list[str], issue) -> None:
    """Gleiche Clips (Start und Ende gleich) und Überlappungen innerhalb eines Videos melden."""
    first: dict[tuple[int, int], Clip] = {}
    prev: Clip | None = None
    for c in g.clips:
        if not c.valid:
            continue
        key = (c.start, c.end)
        if key in first:
            o = first[key]
            c.duplicate_of = o.line
            msg = f"Gleicher Clip wie in Zeile {o.line} ({fmt(c.start)}–{fmt(c.end)}) – wird nur einmal geschnitten"
            c.warnings.append(msg)
            line = lines[c.line - 1]
            issue(c.line, g.display_name, WARNUNG, "doppelter_clip", msg,
                  Fix(c.line, line, "", f"doppelte Zeile {c.line} leeren"))
            continue
        first[key] = c
        if prev is not None and c.start < prev.end and c.end > prev.start:
            msg = (f"Überschneidet sich mit Clip {prev.nr} (Zeile {prev.line}, {fmt(prev.start)}–{fmt(prev.end)}) – "
                   "beide werden geschnitten, prüfen ob gewollt")
            c.warnings.append(msg)
            issue(c.line, g.display_name, HINWEIS, "ueberlappung", msg)
        prev = c


def _replace_span(line: str, span: tuple[int, int], new: str) -> str:
    return line[:span[0]] + new + line[span[1]:]


def _fmt_like(old: str, sec: int) -> str:
    return fmt(sec, force_hours=old.count(":") + old.count(".") == 2)


def _digit_step(old: str, new: str) -> int | None:
    """Unterschied der einen geänderten Ziffer (neu - alt), sonst None."""
    if len(old) != len(new):
        return None
    diff = [(o, n) for o, n in zip(old, new) if o != n]
    if len(diff) != 1 or not (diff[0][0].isdigit() and diff[0][1].isdigit()):
        return None
    return int(diff[0][1]) - int(diff[0][0])


def _suggest_order_fix(line, c: Clip, s0, s1, prev_c, next_c) -> list[Fix]:
    """Vorschläge für 'Ende vor Start' (oder gleich).

    Erfahrung aus der Praxis: Fast immer ist das Ende um eine Ziffer falsch notiert und sollte
    einfach etwas später sein (eine Minute oder 10 Sekunden). Darum stehen Korrekturen am Ende,
    die genau eine Ziffer um 1 erhöhen, ganz vorn. Start und Ende vertauschen schlagen wir nicht
    mehr vor (kommt praktisch nie vor, Nutzer-Feedback 0.9.0).
    """
    lo_ctx = prev_c.start if prev_c and prev_c.valid else None
    hi_ctx = next_c.start if next_c and next_c.valid else None
    cands = []  # (score, dauer, fix)

    def ctx_score(st):
        sc = 0
        if lo_ctx is not None:
            sc += 2 if st >= lo_ctx else -2
        if hi_ctx is not None:
            sc += 2 if st <= hi_ctx else -2
        return sc

    def dur_score(d):
        if d <= 0 or d > LONG_CLIP_SECONDS:
            return None
        return 2 if 3 <= d <= 120 else 1 if d <= 300 else 0

    # Tippfehler im Ende (das Ende soll später sein) – der häufigste Fall
    old_e = line[s1[0]:s1[1]]
    for txt, v, kind in time_variants(old_e):
        ds = dur_score(v - c.start)
        if ds is None:
            continue
        sc = 3 + ds + (1 if kind == "dreher" else 0)
        if kind == "ziffer" and _digit_step(old_e, txt) == 1:
            sc += 2
        if hi_ctx is not None and v > hi_ctx + 60:
            sc -= 1
        cands.append((sc, v - c.start, Fix(c.line, line, _replace_span(line, s1, txt), f"Ende {old_e} → {txt}")))
    # Tippfehler im Start
    old_s = line[s0[0]:s0[1]]
    for txt, v, kind in time_variants(old_s):
        ds = dur_score(c.end - v)
        if ds is None:
            continue
        sc = ds + ctx_score(v) + (2 if kind == "dreher" else 0)
        if kind == "ziffer" and _digit_step(old_s, txt) == -1:
            sc += 1
        cands.append((sc, c.end - v, Fix(c.line, line, _replace_span(line, s0, txt), f"Start {old_s} → {txt}")))
    cands.sort(key=lambda x: (-x[0], x[1]))
    return [f for _, _, f in cands]


def _suggest_bad_time_fix(line, txt, span, label, c: Clip, prev_c) -> list[Fix]:
    """Korrekturen für eine Zeit mit Minuten/Sekunden über 59."""
    other = c.end if label == "Start" else c.start
    cands = []
    for new, v, kind in time_variants(txt):
        d = (other - v) if label == "Start" else (v - other)
        sc = 2 if kind == "dreher" else 0
        if 0 < d <= LONG_CLIP_SECONDS:
            sc += 3 if d <= 180 else 1
        elif d <= 0:
            sc -= 3
        if label == "Start" and prev_c is not None and prev_c.valid and v < prev_c.start:
            sc -= 1
        cands.append((sc, Fix(c.line, line, _replace_span(line, span, new), f"{label} {txt} → {new}")))
    cands.sort(key=lambda x: -x[0])
    return [f for _, f in cands]


def _suggest_unreadable_fixes(line: str, ln: int) -> list[Fix]:
    """Korrekturen für Zeilen, deren Zeiten nicht lesbar sind.

    '12;30   13,05' -> '12:30   13:05', '1: 05' -> '1:05', '100:00' -> '1:40:00',
    '1:5' -> '1:05' (Alternative '1:50'). Nur Vorschläge, die danach wirklich zwei
    gültige Zeiten am Zeilenanfang ergeben.
    """
    variants: list[tuple[str, str]] = []  # (neue Zeile, Beschreibung)

    def repl(pad_right: bool):
        def f(m: re.Match) -> str:
            a, b, c = m.group(1), m.group(2), m.group(3)
            if len(b) == 1:
                b = b + "0" if pad_right else "0" + b
            if c is not None and len(c) == 1:
                c = c + "0" if pad_right else "0" + c
            if c is None and int(a) >= 60:  # 100:00 -> 1:40:00
                h, mi = divmod(int(a), 60)
                return f"{h}:{mi:02d}:{b}"
            return f"{int(a)}:{b}" + (f":{c}" if c is not None else "")
        return f

    for pad_right in (False, True):
        new = LOOSE_TIME_RE.sub(repl(pad_right), line)
        if new != line:
            variants.append((new, "Zeiten korrigieren"))
    out: list[Fix] = []
    seen = set()
    for new, _ in variants:
        if new in seen:
            continue
        seen.add(new)
        times = list(TIME_RE.finditer(new))
        pre = PREFIX_RE.match(new).end()
        if len(times) < 2 or times[0].start() > pre + 1:
            continue
        if any(_valid_time_text(new[sp[0]:sp[1]]) is None for sp in (_digits_span(times[0]), _digits_span(times[1]))):
            continue
        a, b = new[slice(*_digits_span(times[0]))], new[slice(*_digits_span(times[1]))]
        out.append(Fix(ln, line, new, f"als {a} – {b} lesen"))
    return out


def _suggest_alt_fix(line, ln, t, span, lo, hi) -> list[Fix]:
    old = line[span[0]:span[1]]
    cands = []
    for txt, v, kind in time_variants(old):
        if lo <= v <= hi:
            cands.append(((0 if kind == "dreher" else 1), Fix(ln, line, _replace_span(line, span, txt), f"{old} → {txt}")))
    cands.sort(key=lambda x: x[0])
    return [f for _, f in cands]


def _suggest_duplicate_fix(line, g: VideoGroup, prev_g, next_g, all_keys) -> Fix | None:
    m = NAME_NUM_RE.match(g.name)
    if not m:
        return None
    pre, num, suf = m.groups()

    def num_of(x):
        if not x or not x.name:
            return None
        mm = NAME_NUM_RE.match(x.name)
        return int(mm.group(2)) if mm else None

    pn, nn = num_of(prev_g), num_of(next_g)
    cands = []
    width = len(num)
    for i in range(width):
        for d in "0123456789":
            if d == num[i]:
                continue
            s = num[:i] + d + num[i + 1:]
            new_name = f"{pre}{s}{suf}"
            if vkey(new_name) in all_keys:
                continue
            v = int(s)
            score = 0
            if pn is not None:
                score += 2 if v > pn else -2
                if v == pn + 1:
                    score += 3
            if nn is not None:
                score += 2 if v < nn else -2
                if v == nn - 1:
                    score += 3
            cands.append((score, new_name))
    if pn is not None:
        new_name = f"{pre}{pn + 1:0{width}d}{suf}"
        if vkey(new_name) not in all_keys:
            cands.append((3 + (3 if nn is not None and pn + 1 == nn - 1 else 0), new_name))
    if not cands:
        return None
    cands.sort(key=lambda x: -x[0])
    score, best = cands[0]
    if score < 4:
        return None
    return Fix(g.line, line, line.replace(g.raw, best, 1), f"'{g.name}' → '{best}'")


def decode_notes(data: bytes, name: str = "Datei") -> tuple[str, str, bool]:
    """Bytes einer Notizdatei -> (Text, Kodierung, BOM). Wirft :class:`NotesFileError` bei Binärdaten.

    Erkennt UTF-8 (mit/ohne BOM), UTF-16 (mit BOM und ohne, z.B. Windows-Editor
    'Unicode') und fällt sonst auf Windows-1252 zurück.
    """
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8"), "utf-8", True
        except UnicodeDecodeError:
            return data[3:].decode("utf-8", errors="replace"), "utf-8", True
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), "utf-16", True
        except UnicodeDecodeError:
            pass
    head = data[:4096]
    if len(head) >= 4 and head.count(0) >= len(head) // 4:
        # UTF-16 ohne BOM: jedes zweite Byte 0 (bei ASCII-Text)
        even0, odd0 = head[0::2].count(0), head[1::2].count(0)
        enc = "utf-16-le" if odd0 > even0 else "utf-16-be"
        try:
            text = data.decode(enc)
            if not _looks_binary(text):
                return text, enc, False
        except UnicodeDecodeError:
            pass
    try:
        text, enc = data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text, enc = data.decode("cp1252", errors="replace"), "cp1252"
    if _looks_binary(text):
        raise NotesFileError(f"{name} ist keine Textdatei (enthält Binärdaten, z.B. ein Video oder Bild). "
                             "Bitte die .txt-Datei mit den Timestamps wählen.")
    return text, enc, False


def _looks_binary(text: str) -> bool:
    sample = text[:8192]
    if not sample:
        return False
    ctrl = sum(1 for ch in sample if (ord(ch) < 32 and ch not in "\t\r\n\f\v") or ch == "\ufffd")
    return "\x00" in sample or ctrl > max(3, len(sample) // 20)


def parse_file(path: str | Path) -> NotesDoc:
    """Liest eine Notizdatei. Lesefehler kommen als :class:`NotesFileError` (OSError) mit deutscher Meldung."""
    p = Path(path)
    try:
        st = p.stat()
        if p.is_dir():
            raise NotesFileError(f"{p.name} ist ein Ordner, keine Notizdatei")
        if st.st_size > MAX_NOTES_BYTES:
            raise NotesFileError(f"{p.name} ist {st.st_size // (1024 * 1024)} MB groß – das ist sicher keine "
                                 "Notizdatei (vielleicht versehentlich ein Video gewählt?)")
        data = p.read_bytes()
    except NotesFileError:
        raise
    except OSError as e:
        raise NotesFileError(describe_os_error(e, p)) from e
    text, enc, bom = decode_notes(data, p.name)
    doc = parse_text(text, str(p))
    doc.bom = bom
    doc.encoding = enc
    doc.mtime_ns = st.st_mtime_ns
    doc.digest = _digest(data)
    return doc


def _digest(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=16).digest()


def _changed_on_disk(doc: NotesDoc, p: Path) -> bool:
    """Steht in der Datei etwas anderes als beim Einlesen?

    Eine neue Änderungszeit allein zählt nicht: Nextcloud & Co. oder „Speichern“ ohne Änderung
    setzen nur den Zeitstempel neu, dann darf die App weiter schreiben."""
    if doc.mtime_ns is None or p.stat().st_mtime_ns == doc.mtime_ns:
        return False
    return doc.digest is None or _digest(p.read_bytes()) != doc.digest


def reparse(doc: NotesDoc, lines: list[str]) -> NotesDoc:
    """Liest geänderte Zeilen neu ein und behält die Dateieigenschaften
    (BOM, Zeilenende, Kodierung, Änderungszeit für den Schutz vor Überschreiben)."""
    nd = parse_text("".join(ln + "\n" for ln in lines), doc.source)  # auch leere Zeilen am Ende behalten
    for attr in ("bom", "newline", "trailing_newline", "encoding", "mtime_ns", "digest"):
        setattr(nd, attr, getattr(doc, attr))
    return nd


def describe_os_error(e: OSError, path: str | Path | None = None) -> str:
    """Deutsche, verständliche Meldung mit Lösungsvorschlag für Datei-Fehler."""
    import errno
    name = Path(path).name if path else (Path(e.filename).name if getattr(e, "filename", None) else "Datei")
    if isinstance(e, FileNotFoundError):
        return f"{name} wurde nicht gefunden – verschoben, umbenannt oder gelöscht? Bitte neu hinzufügen."
    if isinstance(e, IsADirectoryError):
        return f"{name} ist ein Ordner, keine Datei."
    if isinstance(e, PermissionError):
        return (f"Kein Zugriff auf {name} – die Datei ist schreibgeschützt oder gerade in einem anderen Programm "
                "geöffnet. Bitte das Programm schließen oder einen anderen Ordner wählen.")
    if e.errno == errno.ENOSPC:
        return f"Kein Speicherplatz mehr frei für {name}. Bitte Platz schaffen oder ein anderes Laufwerk wählen."
    if e.errno == errno.ENAMETOOLONG:
        return f"Der Pfad zu {name} ist zu lang. Bitte einen kürzeren Zielordner wählen."
    if e.errno in (errno.EROFS,):
        return f"Das Laufwerk von {name} ist schreibgeschützt. Bitte einen anderen Ordner wählen."
    return f"{name}: {e.strerror or e}"


# --------------------------------------------------------------------------- Ändern


def star_fix(doc: NotesDoc, group: VideoGroup, star: bool) -> Fix | None:
    """Fix, der den Stern (* = schon in Vegas) an einer Videoüberschrift setzt/entfernt."""
    line = doc.lines[group.line - 1]
    has = line.lstrip().startswith("*")
    if has == star:
        return None
    if star:
        indent = line[:len(line) - len(line.lstrip())]
        new = indent + "*" + line.lstrip()
        return Fix(group.line, line, new, f"Stern bei {group.name} setzen")
    idx = line.index("*")
    return Fix(group.line, line, line[:idx] + line[idx + 1:], f"Stern bei {group.name} entfernen")


def apply_fixes(doc: NotesDoc, fixes: Iterable[Fix]) -> tuple[list[str], list[Fix]]:
    """Wendet Fixes auf eine Kopie der Zeilen an. Liefert (neue Zeilen, nicht anwendbare Fixes).

    Ein Fix wird nur angewendet, wenn die Zeile noch genau dem alten Text
    entspricht – so wird nie etwas überschrieben, das sich inzwischen geändert hat.
    Mehrere Fixes für dieselbe Zeile werden nacheinander angewendet, sofern
    sie sich als Textersetzung kombinieren lassen.
    """
    lines = list(doc.lines)
    rejected = []
    for f in fixes:
        idx = f.line - 1
        if not (0 <= idx < len(lines)):
            rejected.append(f)
            continue
        cur = lines[idx]
        if cur == f.old_text:
            lines[idx] = f.new_text
        elif doc.lines[idx] == f.old_text:
            # Zeile wurde schon von einem anderen Fix geändert: Unterschied übertragen
            merged = _merge_line_change(f.old_text, f.new_text, cur)
            if merged is None:
                rejected.append(f)
            else:
                lines[idx] = merged
        else:
            rejected.append(f)
    return lines, rejected


def _merge_line_change(old: str, new: str, cur: str) -> str | None:
    # gemeinsamen Präfix/Suffix bestimmen -> geänderter Ausschnitt
    p = 0
    while p < min(len(old), len(new)) and old[p] == new[p]:
        p += 1
    s = 0
    while s < min(len(old), len(new)) - p and old[len(old) - 1 - s] == new[len(new) - 1 - s]:
        s += 1
    old_mid = old[p:len(old) - s]
    new_mid = new[p:len(new) - s]
    pos = cur.find(old_mid, max(0, p - 2)) if old_mid else -1
    if old_mid and pos >= 0:
        return cur[:pos] + new_mid + cur[pos + len(old_mid):]
    if not old_mid:
        # reine Einfügung (z.B. Stern) an gleicher Position
        return cur[:p] + new_mid + cur[p:]
    return None


def save_lines_with_backup(doc: NotesDoc, lines: list[str], backup: bool = True) -> Path | None:
    """Schreibt die Notizdatei neu und legt vorher eine Sicherungskopie an.

    Die Sicherung heißt ``<Name>.backup-YYYYMMDD-HHMMSS<Endung>`` und liegt
    neben der Datei. Gibt den Pfad der Sicherung zurück (``None`` bei ``backup=False``,
    z. B. wenn in dieser Sitzung schon gesichert wurde).
    """
    if not doc.is_file:
        raise ValueError("Freitext kann nicht gespeichert werden")
    p = Path(doc.source)
    try:
        if _changed_on_disk(doc, p):
            raise NotesFileError(f"{p.name} wurde seit dem Einlesen von einem anderen Programm geändert. "
                                 "Bitte neu einlesen, damit nichts überschrieben wird.")
    except NotesFileError:
        raise
    except OSError as e:
        raise NotesFileError(describe_os_error(e, p)) from e
    backup_path = _make_backup(p) if backup else None
    text = doc.newline.join(lines) + (doc.newline if doc.trailing_newline and lines else "")
    enc = doc.encoding or "utf-8"
    try:
        data = text.encode(enc)  # "utf-16" schreibt selbst eine BOM
    except UnicodeEncodeError:  # z.B. Emoji in einer Windows-1252-Datei -> UTF-8
        enc, data = "utf-8", text.encode("utf-8")
    if doc.bom and enc == "utf-8":
        data = b"\xef\xbb\xbf" + data
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_bytes(data)
        replace_retry(tmp, p)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise NotesFileError(describe_os_error(e, p)) from e
    doc.encoding = enc
    doc.mtime_ns = p.stat().st_mtime_ns
    doc.digest = _digest(data)
    return backup_path


def _make_backup(p: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = p.with_name(f"{p.stem}.backup-{stamp}{p.suffix}")
    n = 1
    while backup.exists():
        backup = p.with_name(f"{p.stem}.backup-{stamp}-{n}{p.suffix}")
        n += 1
    try:
        shutil.copy2(p, backup)
    except OSError as e:
        raise NotesFileError("Sicherungskopie konnte nicht angelegt werden, nichts geändert: "
                             + describe_os_error(e, backup)) from e
    return backup
