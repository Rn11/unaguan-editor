"""Untertitel als Wörter mit Zeiten: einlesen (whisper.cpp, SRT), gruppieren, speichern.

Für TikTok-Untertitel braucht jedes Wort eine eigene Zeit (das gerade gesprochene Wort
wird hervorgehoben). Whisper liefert das direkt. Eine importierte SRT-Datei hat nur Zeiten
pro Zeile, dort werden die Wörter nach ihrer Länge auf die Zeile verteilt.

Alle Zeiten sind Sekunden relativ zum Clip-Anfang.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .fsutil import replace_retry


@dataclass
class Word:
    start: float
    end: float
    text: str
    look: str = ""      # Farbe dieser Zeile (Schlüssel in tiktok.LOOKS), leer = wie im Stil
    pos: str = ""       # Position dieser Zeile (Schlüssel in tiktok.POSITIONS), leer = wie im Stil

    def to_json(self) -> list:
        return [round(self.start, 3), round(self.end, 3), self.text] + (
            [self.look, self.pos] if self.look or self.pos else [])

    @classmethod
    def from_json(cls, v: list) -> Word:
        return cls(float(v[0]), float(v[1]), str(v[2]), *(str(x) for x in v[3:5]))


@dataclass
class Cue:
    """Eine Einblendung (ein paar Wörter, die gleichzeitig zu sehen sind)."""
    words: list[Word] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.words[0].start if self.words else 0.0

    @property
    def end(self) -> float:
        return self.words[-1].end if self.words else 0.0

    @property
    def look(self) -> str:
        return self.words[0].look if self.words else ""

    @property
    def pos(self) -> str:
        return self.words[0].pos if self.words else ""

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


# Geräusch-Markierungen von Whisper ([Musik], (lacht), *Applaus*, ♪) sind keine Untertitel
_NOISE_RE = re.compile(r"^\s*(\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪.*♪|♪+)\s*$")
_SPECIAL_RE = re.compile(r"\[_[A-Z]+_?\d*\]")  # [_BEG_], [_TT_123] aus whisper.cpp


def _clean(text: str) -> str:
    return _SPECIAL_RE.sub("", text or "")


def words_from_whisper_json(data: dict | str) -> list[Word]:
    """Wörter aus der JSON-Ausgabe von ``whisper-cli -oj -ml 1 -sow`` (ein Segment je Wort).

    Segmente, die nicht mit Leerzeichen beginnen, gehören zum vorigen Wort (z. B. Satzzeichen).
    Zeiten stehen unter ``offsets`` in Millisekunden.
    """
    if isinstance(data, str):
        data = json.loads(data, strict=False)
    words: list[Word] = []
    for seg in data.get("transcription") or []:
        raw = _clean(str(seg.get("text") or ""))
        try:
            t0 = float(seg["offsets"]["from"]) / 1000
            t1 = float(seg["offsets"]["to"]) / 1000
        except (KeyError, TypeError, ValueError):
            continue
        if not raw.strip():
            continue
        if words and not raw[:1].isspace() and t0 - words[-1].end < 0.05:
            words[-1].text += raw.strip()
            words[-1].end = max(words[-1].end, t1)
            continue
        for part in raw.split():
            words.append(Word(t0, max(t1, t0 + 0.05), part))
    return _drop_noise(words)


_CLOSING = {"[": "]", "(": ")", "*": "*", "♪": "♪"}


def _drop_noise(words: list[Word], max_len: int = 6) -> list[Word]:
    """Geräusche entfernen, auch über mehrere Wörter: ``[leise`` ``Musik]``."""
    out: list[Word] = []
    i = 0
    while i < len(words):
        close = _CLOSING.get(words[i].text[:1])
        if close:
            end = next((k for k in range(i, min(i + max_len, len(words)))
                        if words[k].text.rstrip(".,!?")[-1:] == close and (k > i or len(words[k].text) > 1)), None)
            if end is not None:
                i = end + 1
                continue
        if not _NOISE_RE.match(words[i].text):
            out.append(words[i])
        i += 1
    return out


# hh:mm:ss,mmm (SRT), mm:ss.mmm (VTT), auch ohne Millisekunden (kommt bei KI-Antworten vor)
_SUB_TIME = re.compile(r"(?:(\d+):)?(\d+):(\d{2})(?:[,.](\d{1,3}))?")


def _ts(m: re.Match) -> float:
    h, mi, s, ms = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s) + int((ms or "0").ljust(3, "0")) / 1000


def spread_words(text: str, start: float, end: float) -> list[Word]:
    """Wörter einer Zeile nach ihrer Länge (Buchstaben) auf ``start``..``end`` verteilen."""
    parts = text.split()
    if not parts:
        return []
    end = max(end, start + 0.05 * len(parts))
    weights = [len(p) + 2 for p in parts]
    total = sum(weights)
    out, t = [], start
    for p, wgt in zip(parts, weights):
        d = (end - start) * wgt / total
        out.append(Word(t, t + d, p))
        t += d
    out[-1].end = end
    return out


def words_from_srt(text: str) -> list[Word]:
    """SRT oder VTT einlesen. Formatierungen (<i>, {\\an8}) werden entfernt.

    Leerzeilen zwischen den Einblendungen dürfen fehlen (Online-KIs lassen sie gern weg)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    lines = [ln.strip() for ln in text.split("\n")]
    heads = [i for i, ln in enumerate(lines) if "-->" in ln]
    words: list[Word] = []
    for n, i in enumerate(heads):
        times = list(_SUB_TIME.finditer(lines[i]))
        if len(times) < 2:
            continue
        nxt = heads[n + 1] if n + 1 < len(heads) else None
        body = lines[i + 1:nxt]
        if nxt is not None and body and body[-1].isdigit():
            body.pop()          # Nummer der nächsten Einblendung
        while body and not body[0]:
            body.pop(0)
        if "" in body:
            body = body[:body.index("")]
        joined = re.sub(r"<[^>]+>|\{[^}]*\}", "", " ".join(body))
        if not _NOISE_RE.match(joined):
            words += spread_words(joined, _ts(times[0]), _ts(times[1]))
    words.sort(key=lambda w: w.start)
    return words


def group_words(words: list[Word], max_words: int = 3, max_chars: int = 20,
                max_gap: float = 0.7) -> list[Cue]:
    """Wörter zu kurzen Einblendungen zusammenfassen (TikTok-typisch 1–4 Wörter).

    Neue Einblendung bei: Wortzahl erreicht, zu viele Zeichen, Sprechpause, Satzende andere Farbe oder andere Position.
    """
    max_words = max(1, int(max_words))
    cues: list[Cue] = []
    cur: list[Word] = []
    for w in words:
        if cur:
            chars = sum(len(x.text) + 1 for x in cur) + len(w.text)
            gap = w.start - cur[-1].end
            sentence_end = cur[-1].text[-1:] in ".!?…"
            if len(cur) >= max_words or (chars > max_chars and len(cur) >= 1) or gap > max_gap \
                    or sentence_end or (w.look, w.pos) != (cur[-1].look, cur[-1].pos):
                cues.append(Cue(cur))
                cur = []
        cur.append(w)
    if cur:
        cues.append(Cue(cur))
    return cues


def retext_cue(cue: Cue, new_text: str) -> Cue:
    """Text einer Einblendung ändern. Bleibt die Wortzahl gleich, behalten die Wörter ihre
    Zeiten, sonst werden die neuen Wörter auf die Zeit der Einblendung verteilt."""
    parts = new_text.split()
    if len(parts) == len(cue.words):
        return Cue([Word(w.start, w.end, p, cue.look, cue.pos) for w, p in zip(cue.words, parts)])
    return restyle_cue(Cue(spread_words(new_text, cue.start, cue.end)), cue.look, cue.pos)


def restyle_cue(cue: Cue, look: str | None = None, pos: str | None = None) -> Cue:
    """Farbe und/oder Position einer Zeile setzen (``None`` = unverändert, leer = wie im Stil)."""
    return Cue([Word(w.start, w.end, w.text, w.look if look is None else look, w.pos if pos is None else pos)
                for w in cue.words])


def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    out = []
    for i, c in enumerate([c for c in cues if c.words], 1):
        out.append(f"{i}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}\n")
    return "\n".join(out)


def save_words(path: Path, words: list[Word], start: float | None = None, duration: float | None = None) -> None:
    """Wörter (mit Zeiten) als JSON speichern, damit Bearbeitungen erhalten bleiben.

    ``start``/``duration`` = Abschnitt der Aufnahme, zu dem sie gehören (:func:`load_clip_words`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"version": 1, "start": start, "duration": duration,
                               "words": [w.to_json() for w in words]}, ensure_ascii=False), encoding="utf-8")
    replace_retry(tmp, path)


def load_words(path: Path) -> list[Word]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [Word.from_json(v) for v in data.get("words") or []]
    except (OSError, ValueError, TypeError, LookupError):
        return []


def load_clip_words(paths: list[Path], start: float, duration: float) -> tuple[list[Word], tuple[float, float] | None]:
    """Gespeicherte Wörter für einen Clip: ``(Wörter, bearbeiteter Bereich)``, Zeiten relativ zu ``start``.

    Von mehreren Dateien (Hoch- und Querformat) gilt die zuletzt geänderte. Wurde der Clip seitdem
    verlängert oder verschoben, wandern die Wörter mit, und der Bereich sagt, welcher Teil schon
    untertitelt ist. ``None`` = nichts gespeichert."""
    stamped = []
    for p in paths:
        try:
            stamped.append((p.stat().st_mtime_ns, p))
        except OSError:
            continue
    for _t, p in sorted(stamped, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            words = [Word.from_json(v) for v in data["words"]]
            old_start, old_dur = data.get("start"), data.get("duration")
            if old_start is None or old_dur is None:        # Datei aus einer älteren Version
                return shift(words, 0.0, duration), (0.0, duration)
            off = float(old_start) - start
            return shift(words, off, duration), (max(0.0, off), min(duration, off + float(old_dur)))
        except (OSError, ValueError, TypeError, LookupError, AttributeError):
            continue
    return [], None


def merge_new(old: list[Word], covered: tuple[float, float], new: list[Word]) -> list[Word]:
    """Neu Erkanntes nur dort übernehmen, wo noch nichts stand. Korrekturen im Bereich bleiben."""
    a, b = covered
    extra = [w for w in new if not a <= (w.start + w.end) / 2 <= b]
    return sorted(old + extra, key=lambda w: w.start)


def words_from_cues(cues: list[Cue]) -> list[Word]:
    return [w for c in cues for w in c.words]


def shift(words: list[Word], offset: float, length: float | None = None) -> list[Word]:
    """Zeiten verschieben (z. B. SRT einer ganzen Aufnahme auf den Clip), Wörter außerhalb weg."""
    out = []
    for w in words:
        s, e = w.start + offset, w.end + offset
        if e <= 0 or (length is not None and s >= length):
            continue
        out.append(Word(max(0.0, s), e if length is None else min(e, length), w.text, w.look, w.pos))
    return out


# --------------------------------------------------------------------------- Online-KI

def ai_prompt(duration: float, language: str = "Deutsch") -> str:
    """Auftrag für Gemini/ChatGPT: Tondatei des Clips als SRT mit kurzen Einblendungen abschreiben."""
    return (
        f"Im Anhang ist die Tonspur eines Gameplay-Clips aus Counter-Strike 2 ({duration:.0f} Sekunden). "
        f"Schreibe alles Gesprochene wortgenau als Untertitel ab (Sprache: {language}).\n\n"
        "Regeln:\n"
        "- Gib NUR eine SRT-Datei aus, in einem ```srt-Codeblock, ohne weiteren Text.\n"
        "- Jede Einblendung hat 1 bis 3 Wörter (wie TikTok-Untertitel), nicht mehr.\n"
        "- Zeiten so genau wie möglich (Millisekunden), gemessen ab dem Anfang der Datei. "
        "Eine Einblendung beginnt, wenn das erste Wort gesprochen wird, und endet mit dem letzten.\n"
        "- Umgangssprache, Gaming-Begriffe und Schimpfwörter genau so schreiben, wie sie gesagt werden. "
        "Typische Begriffe: Clutch, Ace, Headshot, Deagle, AWP, AK, Smoke, Flash, Molotov, Rush B, Eco.\n"
        "- Nichts erfinden. Unverständliches weglassen. Keine Geräusche wie [Lachen] oder [Musik].\n"
        "- Spieleton ohne Sprache bekommt keine Untertitel.\n"
    )


_FENCE_RE = re.compile(r"```[a-zA-Z]*\s*\n(.*?)```", re.DOTALL)


def words_from_ai_answer(text: str) -> list[Word]:
    """SRT aus einer KI-Antwort (mit oder ohne Codeblock, mit Einleitungstext drumherum)."""
    text = text or ""
    blocks = [b for b in _FENCE_RE.findall(text) if "-->" in b]
    return words_from_srt(blocks[0] if blocks else text.replace("```", ""))
