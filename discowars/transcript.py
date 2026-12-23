"""Transkript laden und daraus Ereignis-Vorschläge ableiten – rein regelbasiert.

Keine KI, keine Netzwerkaufrufe: Aus einem vorhandenen Transkript (faster-whisper
JSON, SRT, VTT oder TXT mit Zeitstempeln) werden mit deutschen Sprachregeln
Vorschläge für die Ereignisse der Punktetabelle erzeugt (``test``, ``punkte``,
``ende``, ``aufloesung``, ``tabelle``). Der Nutzer bestätigt oder korrigiert sie
in der GUI.

Optional kann ein Transkript lokal mit *faster-whisper* erzeugt werden, aber nur
wenn das Paket installiert ist (:func:`transcription_available`).
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "KNOWN_BRANDS",
    "Segment",
    "Suggestion",
    "TranscriptionCancelled",
    "evaluate",
    "load_transcript",
    "parse_transcript_text",
    "suggest_events",
    "transcribe",
    "transcription_available",
]


# ---------------------------------------------------------------------------
# Datentypen
# ---------------------------------------------------------------------------

@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str = ""
    #: optionale Wort-Zeitstempel: Liste von (start, ende, wort)
    words: list[tuple[float, float, str]] = field(default_factory=list, repr=False)


@dataclass
class Suggestion:
    event: Any          # discowars.model.Event
    confidence: float   # 0..1
    reason: str         # deutscher Kurztext


@dataclass
class _FallbackEvent:
    """Ersatz, falls ``model.py`` (noch) nicht importierbar ist – gleiche Felder."""
    t: float
    kind: str
    product: int | None = None
    person: str | None = None
    points: float | None = None
    text: str = ""
    quote: str = ""


def _event_cls():
    try:
        from .model import Event
        return Event
    except ImportError:  # pragma: no cover - nur solange model.py fehlt
        return _FallbackEvent


def _make_event(**kw):
    return _event_cls()(**kw)


# ---------------------------------------------------------------------------
# Laden
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> str:
    from .model import decode_text
    data = path.read_bytes()
    try:
        return decode_text(data)
    except ValueError as exc:
        raise ValueError(f"{path.name}: {exc}") from None


_TS = r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?"


def _ts_to_sec(h, m, s, frac) -> float:
    sec = int(h or 0) * 3600 + int(m) * 60 + int(s)
    if frac:
        sec += int(frac) / (10 ** len(frac))
    return float(sec)


def _parse_ts(text: str) -> float | None:
    m = re.fullmatch(_TS, text.strip())
    return _ts_to_sec(*m.groups()) if m else None


_SPEAKER_RE = re.compile(r"^\s*(?:\[(SPEAKER_\d+|[^\]]{1,24})\]\s*:?|(SPEAKER_\d+)\s*:|<v\s+([^>]+)>)\s*", re.IGNORECASE)


def _split_speaker(text: str) -> tuple[str, str]:
    m = _SPEAKER_RE.match(text)
    if not m:
        return "", text
    spk = next(g for g in m.groups() if g)
    return spk.strip(), text[m.end():]


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)          # VTT/HTML-Tags
    text = re.sub(r"\{\\[^}]*\}", "", text)      # ASS-Reste
    return re.sub(r"\s+", " ", text).strip()


def _from_json(data: Any) -> list[Segment]:
    if isinstance(data, dict):
        data = data.get("segments") or data.get("chunks") or []
    if not isinstance(data, list):
        return []
    segs: list[Segment] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        ts = item.get("timestamp")               # Hugging-Face-Whisper: "timestamp": [start, ende|null]
        if isinstance(ts, (list, tuple)) and len(ts) == 2 and "start" not in item:
            item = {**item, "start": ts[0], "end": ts[0] if ts[1] is None else ts[1]}
        try:
            start = float(item.get("start", item.get("s", 0.0)))
            end = float(item.get("end", item.get("e", start)))
        except (TypeError, ValueError, OverflowError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0:
            continue
        text = str(item.get("text", "") or "")
        words = []
        ws_raw = item.get("words")
        for w in ws_raw if isinstance(ws_raw, list) else []:
            if isinstance(w, (list, tuple)) and len(w) >= 3:   # kompakt: [start, ende, wort]
                w = {"s": w[0], "e": w[1], "w": w[2]}
            if not isinstance(w, dict):
                continue
            wt = w.get("w", w.get("word", w.get("text")))
            ws = w.get("s", w.get("start"))
            we = w.get("e", w.get("end", ws))
            if wt is None or ws is None:
                continue
            try:
                wa, wb = float(ws), float(we if we is not None else ws)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(wa) and math.isfinite(wb):
                words.append((wa, wb, str(wt).strip()))
        speaker = str(item.get("speaker", "") or "")
        if not text and words:
            text = " ".join(w[2] for w in words)
        segs.append(Segment(start, end, _clean(text), speaker, words))
    return segs


def _from_srt_vtt(text: str) -> list[Segment]:
    segs: list[Segment] = []
    arrow = re.compile(rf"^\s*({_TS})\s*-->\s*({_TS})")
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = arrow.match(lines[i])
        if not m:
            i += 1
            continue
        start = _parse_ts(m.group(1)) or 0.0
        end = _parse_ts(m.group(6))
        end = start if end is None else end
        i += 1
        body: list[str] = []
        while i < len(lines) and lines[i].strip() and not arrow.match(lines[i]):
            body.append(lines[i])
            i += 1
        # Eine reine Zahlenzeile (SRT-Index des nächsten Blocks) gehört nicht dazu.
        if body and re.fullmatch(r"\d+", body[-1].strip()) and i < len(lines) and arrow.match(lines[i]):
            body.pop()
        raw = " ".join(b.strip() for b in body)
        speaker, raw = _split_speaker(raw)
        raw = _clean(raw)
        if raw:
            segs.append(Segment(start, end, raw, speaker))
    return segs


_TXT_LINE = re.compile(
    rf"^\s*[\[(]?\s*({_TS})\s*(?:(?:-->|–|-)\s*({_TS})\s*)?[\])]?\s*[-–:|]?\s*(.*)$"
)


def _from_txt(text: str) -> list[Segment]:
    segs: list[Segment] = []
    for line in text.splitlines():
        line = line.strip()          # auch gegen sehr lange Lücken, an denen der Ausdruck sonst ewig rechnet
        if not line:
            continue
        m = _TXT_LINE.match(line)
        if m:
            start = _parse_ts(m.group(1)) or 0.0
            end = _parse_ts(m.group(6)) if m.group(6) else None
            speaker, body = _split_speaker(m.group(11))
            segs.append(Segment(start, end if end is not None else -1.0, _clean(body), speaker))
        elif segs:
            segs[-1].text = _clean(segs[-1].text + " " + line)
    for k, s in enumerate(segs):
        if s.end < 0:
            nxt = segs[k + 1].start if k + 1 < len(segs) else None
            s.end = nxt if nxt is not None and nxt >= s.start else s.start + max(2.0, 0.35 * len(s.text.split()))
    return [s for s in segs if s.text]


def parse_transcript_text(text: str, fmt: str = "") -> list[Segment]:
    """Transkript aus einem String; ``fmt`` = json/srt/vtt/txt oder leer (erraten)."""
    fmt = fmt.lower().lstrip(".")
    stripped = text.lstrip("﻿ \t\r\n")
    if fmt == "json":
        try:
            return _from_json(json.loads(stripped))
        except RecursionError:
            raise ValueError("kein gültiges JSON-Transkript (zu tief verschachtelt)") from None
    if not fmt and stripped[:1] in "[{":
        try:
            return _from_json(json.loads(stripped))
        except (json.JSONDecodeError, RecursionError):
            pass  # z. B. TXT mit "[00:01:23] Text"
    if fmt == "txt":
        return _from_txt(text)
    if fmt in ("srt", "vtt") or (not fmt and "-->" in text):
        return _from_srt_vtt(text)
    return _from_txt(text)


def _srt_ts(t: float) -> str:
    ms = int(round(max(0.0, float(t)) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def to_srt(segments, names: dict | None = None) -> str:
    """Segmente als SRT-Text (Sprecher als „[Name] “ vor dem Text; ``names``: Schlüssel -> Anzeigename)."""
    out = []
    segs = [s for s in segments if str(getattr(s, "text", "")).strip()]
    for i, s in enumerate(segs, start=1):
        end = s.end if s.end and s.end > s.start else s.start + 2.0
        spk = (names or {}).get(s.speaker, s.speaker) if s.speaker else ""
        out.append(f"{i}\n{_srt_ts(s.start)} --> {_srt_ts(end)}\n" + (f"[{spk}] " if spk else "")
                   + " ".join(str(s.text).split()) + "\n")
    return "\n".join(out)


def segments_to_dicts(segments) -> list[dict]:
    return [{"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text,
             "speaker": s.speaker} for s in segments]


def segments_from_dicts(items) -> list[Segment]:
    out = []
    for d in items if isinstance(items, list) else []:
        try:
            a, b = float(d["start"]), float(d.get("end", d["start"]))
            if not (math.isfinite(a) and math.isfinite(b)):
                continue
            out.append(Segment(a, b, str(d.get("text", "")), str(d.get("speaker", "") or "")))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            continue
    return out


def load_transcript(path) -> list[Segment]:
    """Whisper-JSON (Liste oder ``{"segments": [...]}``), SRT, VTT oder TXT laden."""
    p = Path(path)
    text = _read_text(p)
    ext = p.suffix.lower().lstrip(".")
    fmt = ext if ext in ("json", "srt", "vtt", "txt") else ""
    try:
        segs = parse_transcript_text(text, fmt)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{p.name}: kein gültiges JSON-Transkript (Fehler in Zeile {exc.lineno}, "
                         f"Spalte {exc.colno}).") from None
    except RecursionError:
        raise ValueError(f"{p.name}: kein gültiges JSON-Transkript (zu tief verschachtelt).") from None
    segs.sort(key=lambda s: s.start)
    return segs


# ---------------------------------------------------------------------------
# Zahlen und Marken
# ---------------------------------------------------------------------------

_NUM_WORDS = {
    "null": 0, "eins": 1, "zwei": 2, "zwo": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5,
    "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10,
}
# "ein/eine/einer" zählen nur nach "Nummer" als 1 (sonst Artikel).
_ARTICLE_ONE = {"ein", "eine", "einer", "einen", "eines"}
_ORDINALS = {
    "erste": 1, "ersten": 1, "zweite": 2, "zweiten": 2, "dritte": 3, "dritten": 3,
    "vierte": 4, "vierten": 4, "fünfte": 5, "fünften": 5, "sechste": 6, "sechsten": 6,
    "siebte": 7, "siebten": 7, "siebente": 7, "siebenten": 7, "achte": 8, "achten": 8,
    "neunte": 9, "neunten": 9, "zehnte": 10, "zehnten": 10,
}
_UNITS = {
    "euro", "€", "cent", "ct", "jahr", "jahre", "jahren", "liter", "l", "prozent", "%",
    "minute", "minuten", "sekunde", "sekunden", "stunde", "stunden", "mal", "gramm", "g",
    "kilo", "kg", "ml", "stück", "tag", "tage", "tagen", "woche", "wochen", "monat",
    "monate", "monaten", "uhr", "grad", "kalorien", "kcal", "packungen", "flaschen",
    "dosen", "becher", "leute", "personen", "sorten", "produkte",
}


def _norm(tok: str) -> str:
    t = unicodedata.normalize("NFC", tok).lower()
    return t.strip(".,!?;:\"'„“”‚‘’»«()[]…-–")


def _number_value(norm: str, allow_article_one: bool = False) -> float | None:
    """'6' -> 6, '6,5' -> 6.5, 'sechs' -> 6, 'sechseinhalb' -> 6.5."""
    if not norm:
        return None
    if re.fullmatch(r"\d{1,2}", norm):
        return float(int(norm))
    m = re.fullmatch(r"(\d{1,2})[.,](\d)", norm)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 10
    if norm in _NUM_WORDS:
        return float(_NUM_WORDS[norm])
    if allow_article_one and norm in _ARTICLE_ONE:
        return 1.0
    m = re.fullmatch(r"([a-zäöüß]+?)-?einhalb", norm)
    if m and m.group(1) in _NUM_WORDS:
        return _NUM_WORDS[m.group(1)] + 0.5
    if m and m.group(1) == "ein":  # eineinhalb
        return 1.5
    return None


#: bekannte Händler/Marken: Anzeige-Name -> Schreibweisen (klein)
KNOWN_BRANDS: dict[str, tuple[str, ...]] = {
    "Aldi": ("aldi", "aldi süd", "aldi nord"),
    "Lidl": ("lidl",),
    "Kaufland": ("kaufland",),
    "Netto": ("netto",),
    "Penny": ("penny",),
    "Rewe": ("rewe",),
    "Edeka": ("edeka",),
    "Norma": ("norma",),
    "dm": ("dm",),
    "Rossmann": ("rossmann",),
    "Globus": ("globus",),
    "Real": ("real",),
    "Müller": ("müller",),
    "Tegut": ("tegut",),
    "Hit": ("hit",),
    "Marktkauf": ("marktkauf",),
    "Metro": ("metro",),
    "Action": ("action",),
    "Marke": ("marke", "markenprodukt", "markenhersteller", "original", "das original"),
}
_BRAND_LOOKUP = {alias: name for name, aliases in KNOWN_BRANDS.items() for alias in aliases if " " not in alias}


def _levenshtein1(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def _brand_of(norm: str, raw: str) -> tuple[str | None, bool]:
    """(Markenname, unscharf?) für ein Token."""
    if norm in _BRAND_LOOKUP:
        return _BRAND_LOOKUP[norm], False
    # Tippfehler der Spracherkennung ("Nitto" -> Netto): nur großgeschriebene, ≥5 Zeichen
    if len(norm) >= 5 and raw[:1].isupper():
        for alias, name in _BRAND_LOOKUP.items():
            if len(alias) >= 5 and name != "Marke" and _levenshtein1(norm, alias):
                return name, True
    return None, False


# ---------------------------------------------------------------------------
# Token-Strom
# ---------------------------------------------------------------------------

@dataclass
class _Tok:
    raw: str
    norm: str
    t: float
    seg: int
    speaker: str
    end_sentence: bool   # Token endet mit . ? !
    end_clause: bool     # Token endet mit , ; : oder Satzende
    question: bool       # Token endet mit ?


def _tokens(segments: list[Segment]) -> list[_Tok]:
    toks: list[_Tok] = []
    for si, seg in enumerate(segments):
        words = seg.words
        if not words:
            parts = seg.text.split()
            n = max(1, len(parts))
            dur = max(0.0, seg.end - seg.start)
            words = [(seg.start + dur * k / n, seg.start + dur * (k + 1) / n, w) for k, w in enumerate(parts)]
        pieces = [(ws, piece) for ws, _we, w in words for piece in w.split()]
        for pi, (ws, piece) in enumerate(pieces):
            if True:
                raw = piece.strip()
                if not raw:
                    continue
                stripped = raw.rstrip("\"'“”»)")
                es = stripped.endswith((".", "?", "!", "…")) and \
                    (not re.fullmatch(r"\d+\.", stripped) or pi == len(pieces) - 1)
                toks.append(_Tok(
                    raw=raw, norm=_norm(raw), t=float(ws), seg=si, speaker=seg.speaker,
                    end_sentence=es, end_clause=es or stripped.endswith((",", ";", ":", "–")),
                    question=stripped.endswith("?"),
                ))
    return toks


def _sentence_bounds(toks: list[_Tok]) -> list[tuple[int, int]]:
    """Liste (start, ende_exkl) je Satz."""
    out, start = [], 0
    for i, tk in enumerate(toks):
        if tk.end_sentence:
            out.append((start, i + 1))
            start = i + 1
    if start < len(toks):
        out.append((start, len(toks)))
    return out


def _clause_start(toks: list[_Tok], i: int, sent_start: int) -> int:
    j = i
    while j > sent_start and not toks[j - 1].end_clause:
        j -= 1
    return j


# ---------------------------------------------------------------------------
# Regeln
# ---------------------------------------------------------------------------

_RATING_ARTICLES = {"eine", "einer", "ne", "'ne", "’ne", "n", "einen"}
_RATING_CUES_BEFORE = {
    "gebe", "geb", "geben", "gib", "gibst", "gibt", "vergebe", "vergeben", "bin", "sind", "bei",
    "gehe", "geh", "gehen", "hab", "habe", "haben", "hätte", "würde", "würd", "sage", "sag",
    "mache", "mach", "kriegt", "bekommt", "verdient", "landet", "lande", "bewertung", "wertung",
    "tendiere", "tendier", "runter", "hoch", "rauf", "glatte", "solide", "starke", "knappe",
}
_RATING_ADJECTIVES = {"klare", "klaren", "glatte", "glatten", "solide", "soliden", "starke", "starken", "knappe",
                      "knappen", "gute", "guten", "schwache", "schwachen", "satte", "satten", "dicke", "runde",
                      "saubere", "sauberen", "verdiente", "volle", "vollen"}
_RATING_CUES_AFTER = {"geben", "gegeben", "punkte", "punkten", "punkt", "runter", "hoch", "rauf",
                      "vergeben", "von", "drauf", "machen"}
_FILLERS = {"dem", "den", "der", "die", "das", "da", "ihm", "ihr", "auch", "wieder", "mal", "tatsächlich",
            "jetzt", "dann", "noch", "hier", "ich", "glatt", "so", "aber", "also", "eher", "trotzdem",
            "gerne", "gern", "schon", "nur", "einfach", "doch"}
_HYPOTHETICAL = {"wahrscheinlich", "vielleicht", "könnte", "eventuell", "falls", "letztes", "beim", "letzten"}
_CORRECTION_RE = re.compile(
    r"\b(muss|müsste|würde)\b.*\b(runter|hoch|rauf|korrigieren|ändern)\b|\bkorrigier|\bdoch (lieber |eher )?(nur |eine)",
    re.IGNORECASE,
)
_TEST_VERBS = re.compile(
    r"\b(fangen|fahren|machen|kommen|gehen|probieren|testen|nehmen|weiter|starten|beginnen|jetzt|als nächstes|dann)\b",
    re.IGNORECASE,
)
_LAST_RE = re.compile(
    r"\b(probier\w*|kommen|fahren|machen|testen|nehmen|gehen|trinken|kosten|starten)\b[^.?!]{0,25}?"
    r"\b(den|das|die|zum|zur)\s+(letzte[nr]?|letzten)\b",
    re.IGNORECASE,
)
_ORDINAL_TEST_RE = re.compile(
    r"\b(probier\w*|kommen|fahren|machen|testen|nehmen|gehen|weiter)\b[^.?!]{0,20}?\b(zum|zur|mit dem|mit der|den|die|das)\s+("
    + "|".join(sorted(_ORDINALS, key=len, reverse=True)) + r")\b(?!\s+(?:und|oder|war|ist|hat))",
    re.IGNORECASE,
)
_ENDE_RE = re.compile(r"\b(auflösung|aufzulösen|auflösen|lösen wir auf|wer was ist|was ist was)\b", re.IGNORECASE)
_TABELLE_RE = re.compile(r"\b(endstand|endergebnis|gesamtwertung|insgesamt|punktestand|tabelle|gesamtpunkte)\b", re.IGNORECASE)
_REVEAL_CUES = {"ist", "war", "kommt", "folgt", "nächste", "nächstes", "danach", "zuletzt", "letzte", "letzten",
                "nummer", "nr", "dann", "heißt", "sind"}
_QUESTION_RE = re.compile(r"\b(bewertung|wertung|punkte|gibst|sagst|deine|du so|bei dir|und du)\b", re.IGNORECASE)


def _person_key(project, speaker: str, speaker_map: dict | None) -> str | None:
    if not speaker:
        return None
    if speaker_map and speaker in speaker_map:
        return speaker_map[speaker] or None
    for p in getattr(project, "persons", None) or []:
        key = getattr(p, "key", None)
        name = getattr(p, "name", None)
        if speaker == key or (name and speaker.strip().lower() == str(name).strip().lower()):
            return key
    return None


def _points_value(v: float):
    return int(v) if float(v).is_integer() else v


def _quote(toks: list[_Tok], a: int, b: int, limit: int = 14) -> str:
    a = max(a, b - limit)
    return " ".join(t.raw for t in toks[a:b]).strip()


def suggest_events(segments: Iterable[Segment], project=None, *, speaker_map: dict | None = None) -> list[Suggestion]:
    """Regelbasierte Ereignis-Vorschläge aus einem Transkript (keine KI).

    ``project`` liefert ``product_count`` und ``persons`` (optional).
    ``speaker_map`` ordnet Sprecherlabels (z. B. ``"SPEAKER_00"``) Personen-Schlüsseln zu.
    """
    segs = sorted(segments, key=lambda s: s.start)
    product_count = int(getattr(project, "product_count", 7) or 7)
    persons = [getattr(p, "key", None) for p in (getattr(project, "persons", None) or [])] or ["A", "B"]
    toks = _tokens(segs)
    sentences = _sentence_bounds(toks)

    out: list[Suggestion] = []
    current: int | None = None          # aktuelles Produkt
    ratings: dict[int, list[Suggestion]] = {}
    phase = "test"                       # test -> ende -> tabelle
    revealed: set[str] = set()
    next_reveal = 1
    last_rating_end_t: float | None = None

    def add(ev_kw, conf, reason):
        reason = re.sub(r"[.,;:!?]+“", "“", reason)
        s = Suggestion(_make_event(**ev_kw), round(max(0.0, min(1.0, conf)), 2), reason)
        out.append(s)
        return s

    def start_product(n: int, t: float, conf: float, reason: str, quote: str):
        nonlocal current
        if current == n:
            return
        current = n
        add({"t": round(t, 2), "kind": "test", "product": n, "quote": quote}, conf, reason)

    for a, b in sentences:
        sent = toks[a:b]
        if not sent:
            continue
        text = " ".join(t.raw for t in sent)
        norms = [t.norm for t in sent]
        t0 = sent[0].t

        # ---------- Phase Verkostung ----------
        if phase == "test":
            # Auflösung angekündigt?
            if _ENDE_RE.search(text):
                phase = "ende"
                add({"t": round(t0, 2), "kind": "ende", "quote": _quote(toks, a, b)}, 0.85, f"„{_ENDE_RE.search(text).group(0)}“")
                continue

            # Produktwechsel: "Nummer N" / "Nr. N"
            handled_test = False
            for k, nm in enumerate(norms):
                if nm not in ("nummer", "nr", "no", "produkt") or k + 1 >= len(norms):
                    continue
                val = _number_value(norms[k + 1], allow_article_one=True)
                if val is None or not float(val).is_integer() or not (1 <= val <= product_count):
                    continue
                n = int(val)
                prev = norms[k - 1] if k else ""
                # Vergleich/Rückbezug ("wie Nummer 2", "als Nummer 3") ist kein Wechsel
                if prev in ("wie", "als", "zu") and k > 1 and norms[k - 2] in ("ähnlich", "besser", "schlechter", "gleich"):
                    continue
                if prev in ("wie", "als", "von", "bei", "gegen", "und", "oder"):
                    continue
                expected = 1 if current is None else current + 1
                short = len(sent) <= 4
                if n == expected:
                    conf = 0.9 if (short or _TEST_VERBS.search(text)) else 0.75
                elif current is not None and n == current:
                    continue
                else:
                    conf = 0.45 if (short or _TEST_VERBS.search(text)) else 0.3
                start_product(n, t0, conf, f"„{sent[k].raw} {sent[k + 1].raw}“", _quote(toks, a, b))
                handled_test = True
                break
            if not handled_test:
                m = _LAST_RE.search(text)
                if m and current != product_count:
                    start_product(product_count, t0, 0.8, f"„{m.group(2)} {m.group(3)}“", _quote(toks, a, b))
                    handled_test = True
                else:
                    m = _ORDINAL_TEST_RE.search(text)
                    if m:
                        n = _ORDINALS[m.group(3).lower()]
                        expected = 1 if current is None else current + 1
                        if n == expected and n <= product_count:
                            start_product(n, t0, 0.65, f"„{m.group(2)} {m.group(3)}“", _quote(toks, a, b))
                            handled_test = True

            # Wertungen
            for k, tk in enumerate(sent):
                i = a + k
                single = len(sent) <= 3 and (k == len(sent) - 1 or norms[k + 1] in ("punkte", "punkt"))
                val = _number_value(tk.norm)
                if val is None:
                    continue
                # "sechs einhalb" / "sechs komma fünf"
                nxt = norms[k + 1] if k + 1 < len(norms) else ""
                if float(val).is_integer() and nxt == "einhalb":
                    val += 0.5
                elif float(val).is_integer() and nxt == "komma" and k + 2 < len(norms):
                    frac = _number_value(norms[k + 2])
                    if frac is not None and float(frac).is_integer() and 0 <= frac <= 9:
                        val += frac / 10
                if not (0 <= val <= 10):
                    continue
                # Einheit dahinter (Preis, Jahre ...) -> keine Wertung
                after = [n for n in norms[k + 1:k + 4] if n not in ("einhalb", "komma")]
                if after and (after[0] in _UNITS or (len(after) > 1 and after[0] in ("pro",))):
                    continue
                if k > 0 and norms[k - 1] in ("nummer", "nr", "no", "produkt", "um", "für", "seit", "vor", "in"):
                    continue
                if re.fullmatch(r"\d+[.,]\d{2}", tk.norm):
                    continue

                cs = _clause_start(toks, i, a)
                clause = [t.norm for t in toks[cs:i]]
                clause_after = []
                for t in toks[i + 1:min(b, i + 4)]:
                    clause_after.append(t.norm)
                    if t.end_clause:
                        break
                # "das ist für mich | eine Vier" kann über eine Satzgrenze ohne Punkt laufen – Satz reicht.
                prev_clause = []
                if cs > a:
                    pcs = _clause_start(toks, cs - 1, a)
                    prev_clause = [t.norm for t in toks[pcs:cs]]

                has_article = k > 0 and (norms[k - 1] in _RATING_ARTICLES or (
                    k > 1 and norms[k - 1] in _RATING_ADJECTIVES and norms[k - 2] in _RATING_ARTICLES))
                out_of_ten = clause_after[:2] in (["von", "zehn"], ["von", "10"]) and (
                    i + 2 >= b - 1 or toks[i + 2].end_clause
                    or toks[i + 3].norm in ("punkte", "punkten", "möglichen", "würde", "geben"))
                # Zahlwort direkt nach Verb ("ich gebe dem 7")
                j = k - 1
                while j >= 0 and norms[j] in _FILLERS:
                    j -= 1
                verb_direct = j >= 0 and norms[j] in _RATING_CUES_BEFORE and norms[j] not in ("bei",)
                cue_before = any(c in _RATING_CUES_BEFORE for c in clause) or ("für" in clause and "mich" in clause)
                cue_after = any(c in _RATING_CUES_AFTER for c in clause_after[:2])
                hypo = any(c in _HYPOTHETICAL for c in clause) or "wenn" in clause
                if "von" in clause_after[:1] and not (len(clause_after) > 1 and clause_after[1] in ("zehn", "10")):
                    cue_after = False

                conf = 0.0
                reason = ""
                if single and val.is_integer() and current is not None:
                    prev_t = toks[a - 1] if a > 0 else None
                    asked = prev_t is not None and prev_t.question and (tk.t - prev_t.t) < 6 and \
                        _QUESTION_RE.search(" ".join(t.raw for t in toks[max(0, a - 8):a]))
                    conf = 0.7 if asked else 0.4
                    reason = f"Einwortantwort „{tk.raw}“" + (" nach Frage" if asked else "")
                elif (has_article or verb_direct) and (cue_before or cue_after) and not hypo:
                    conf = 0.85 if has_article else 0.7
                    cue = next((c for c in clause if c in _RATING_CUES_BEFORE), None) or \
                        next((c for c in clause_after if c in _RATING_CUES_AFTER), "")
                    if not cue and "für" in clause:
                        cue = "für mich"
                    reason = f"„{cue} … {sent[k - 1].raw if has_article else ''} {tk.raw}“".replace("  ", " ")
                elif has_article and not hypo and prev_clause and \
                        (any(c in _RATING_CUES_BEFORE for c in prev_clause) or ("für" in prev_clause and "mich" in prev_clause)) \
                        and cs == i - 1:
                    conf = 0.55
                    reason = f"„… {sent[k - 1].raw} {tk.raw}“ (Satzanfang)"
                elif out_of_ten and not hypo:
                    conf = 0.75
                    reason = f"„{tk.raw} von zehn“"
                elif (cue_after and clause_after[:1] and clause_after[0] in ("punkte", "punkt", "punkten")) and not hypo:
                    conf = 0.6
                    reason = f"„{tk.raw} Punkte“"
                if conf <= 0:
                    continue

                window = " ".join(t.raw for t in toks[cs:min(b, i + 4)])
                is_correction = bool(_CORRECTION_RE.search(window))
                if current is None:
                    current = 1
                    add({"t": round(max(0.0, t0 - 1.0), 2), "kind": "test", "product": 1, "quote": ""}, 0.3,
                        "Wertung ohne vorherige Produktansage – Nr. 1 angenommen")
                    conf -= 0.1
                prod_ratings = ratings.get(current, [])
                if (not is_correction and len(prod_ratings) >= len(persons) and current < product_count
                        and not handled_test):
                    # Unangekündigter Produktwechsel (z. B. nach dem Anstoßen)
                    t_switch = _implicit_switch_time(toks, last_rating_end_t, tk.t)
                    start_product(current + 1, t_switch, 0.4,
                                  f"Nr. {current} hat schon {len(prod_ratings)} Wertungen – Wechsel ohne Ansage vermutet", "")
                    prod_ratings = ratings.get(current, [])
                if is_correction:
                    conf = min(conf, 0.75)
                    reason = "Korrektur: " + reason
                # Doppelte Erkennung derselben Aussage vermeiden
                if any(abs(r.event.t - tk.t) < 0.3 and r.event.points == _points_value(val) for r in prod_ratings):
                    continue
                person = _person_key(project, tk.speaker, speaker_map)
                s = add({"t": round(tk.t, 2), "kind": "punkte", "product": current, "person": person,
                             "points": _points_value(val), "quote": _quote(toks, cs, min(b, i + 3))}, conf, reason)
                s._correction = is_correction  # type: ignore[attr-defined]
                ratings.setdefault(current, []).append(s)
                last_rating_end_t = tk.t
            continue

        # ---------- Phase Auflösung ----------
        if phase == "ende":
            if len(revealed) >= product_count or (revealed and _TABELLE_RE.search(text)):
                if _TABELLE_RE.search(text):
                    phase = "tabelle"
                    add({"t": round(t0, 2), "kind": "tabelle", "quote": _quote(toks, a, b)}, 0.6,
                        f"„{_TABELLE_RE.search(text).group(0)}“ nach der Auflösung")
                    continue
                if len(revealed) >= product_count:
                    continue
            for k, tk in enumerate(sent):
                brand, fuzzy = _brand_of(tk.norm, tk.raw)
                if brand is None or brand in revealed:
                    continue
                if brand == "Marke" and tk.raw[:1].islower():
                    continue
                i = a + k
                cs = _clause_start(toks, i, a)
                clause = [t.norm for t in toks[cs:i]]
                if not any(c in _REVEAL_CUES for c in clause[-8:]):
                    continue
                # Produktnummer explizit? ("Nummer eins ist Aldi", "Die drei ... ist Kaufland")
                n = None
                for c_i, c in enumerate(clause):
                    allow = c_i > 0 and clause[c_i - 1] in ("nummer", "nr")
                    v = _number_value(c, allow_article_one=allow)
                    if v is None and c in _ORDINALS:
                        v = _ORDINALS[c]
                    if v is not None and float(v).is_integer() and 1 <= v <= product_count:
                        n = int(v)
                        break
                if n is None and any(c in ("zuletzt", "letzte", "letzten") for c in clause) and \
                        next_reveal >= product_count - 1:
                    n = product_count
                conf = 0.9 if n is not None else 0.75
                if n is None:
                    n = next_reveal
                if fuzzy:
                    conf -= 0.2
                why = f"„{_quote(toks, max(cs, i - 4), i + 1, 6)}“" + (f" (unscharf: {tk.raw} → {brand})" if fuzzy else "")
                add({"t": round(tk.t, 2), "kind": "aufloesung", "product": n, "text": brand,
                         "quote": _quote(toks, cs, i + 1)}, conf, why)
                revealed.add(brand)
                next_reveal = max(next_reveal, n + 1)
            continue

    _guess_persons(out, persons)
    out.sort(key=lambda s: s.event.t)
    return out


def _implicit_switch_time(toks: list[_Tok], last_t: float | None, now_t: float) -> float:
    """Zeitpunkt eines unangekündigten Wechsels: erstes Anstoßen nach der letzten Wertung."""
    lo = last_t if last_t is not None else 0.0
    for tk in toks:
        if lo < tk.t < now_t and re.match(r"(prost|stößchen|anstoßen|stoßen|zum wohl|cheers)", tk.norm):
            return tk.t
    return (lo + now_t) / 2 if last_t is not None else max(0.0, now_t - 5.0)


def _guess_persons(out: list[Suggestion], persons: list[str | None]) -> None:
    """Bei zwei Wertungen für dasselbe Produkt: die zweite gehört vermutlich der anderen Person."""
    if len(persons) != 2:
        return
    by_prod: dict[int, list[Suggestion]] = {}
    for s in out:
        if s.event.kind == "punkte" and not getattr(s, "_correction", False):
            by_prod.setdefault(s.event.product, []).append(s)
    for items in by_prod.values():
        if len(items) != 2:
            continue
        x, y = items
        for known, unknown in ((x, y), (y, x)):
            if known.event.person and not unknown.event.person and known.event.person in persons:
                other = persons[1] if known.event.person == persons[0] else persons[0]
                unknown.event.person = other
                unknown.confidence = round(max(0.05, unknown.confidence - 0.2), 2)
                unknown.reason += " · Person vermutet (andere Person)"
    # Korrekturen: gleiche Person wie die Wertung, die verändert wird
    for s in out:
        if s.event.kind != "punkte" or not getattr(s, "_correction", False) or s.event.person:
            continue
        earlier = [r for r in by_prod.get(s.event.product, []) if r.event.t < s.event.t and r.event.person]
        changed = [r for r in earlier if r.event.points != s.event.points]
        if len(changed) == 1:
            s.event.person = changed[0].event.person
            s.confidence = round(max(0.05, s.confidence - 0.15), 2)
            s.reason += " · Person vermutet (wer vorher anders bewertet hat)"


# ---------------------------------------------------------------------------
# Güte messen
# ---------------------------------------------------------------------------

def evaluate(suggested: Iterable, truth: Iterable, tolerance: float = 4.0) -> dict[str, dict[str, float]]:
    """Vergleicht Vorschläge (Suggestion oder Event) mit geprüften Events.

    Treffer: gleiche Art, |Δt| ≤ ``tolerance``; bei ``punkte`` zusätzlich Produkt
    und Punkte, bei ``test`` Produkt, bei ``aufloesung`` Produkt und Markenname.
    Rückgabe je Art: tp, fp, fn, recall, precision.
    """
    sug = [getattr(s, "event", s) for s in suggested]
    tru = list(truth)

    def same(a, b) -> bool:
        if a.kind != b.kind or abs(a.t - b.t) > tolerance:
            return False
        if a.kind == "punkte":
            return a.product == b.product and a.points is not None and b.points is not None \
                and float(a.points) == float(b.points)
        if a.kind == "test":
            return a.product == b.product
        if a.kind == "aufloesung":
            return a.product == b.product and (a.text or "").strip().lower() == (b.text or "").strip().lower()
        return True

    result: dict[str, dict[str, float]] = {}
    for kind in sorted({e.kind for e in sug} | {e.kind for e in tru}):
        ss = sorted([e for e in sug if e.kind == kind], key=lambda e: e.t)
        tt = sorted([e for e in tru if e.kind == kind], key=lambda e: e.t)
        used: set[int] = set()
        tp = 0
        for e in tt:
            best = None
            for j, s in enumerate(ss):
                if j not in used and same(s, e) and (best is None or abs(s.t - e.t) < abs(ss[best].t - e.t)):
                    best = j
            if best is not None:
                used.add(best)
                tp += 1
        fp, fn = len(ss) - tp, len(tt) - tp
        result[kind] = {
            "tp": tp, "fp": fp, "fn": fn,
            "recall": tp / len(tt) if tt else 1.0,
            "precision": tp / len(ss) if ss else 1.0,
        }
    return result


# ---------------------------------------------------------------------------
# Optionale lokale Transkription (faster-whisper)
# ---------------------------------------------------------------------------

class TranscriptionCancelled(RuntimeError):
    """Transkription wurde vom Nutzer abgebrochen."""


_NOT_AVAILABLE = (
    "Automatische Transkription ist nicht verfügbar: Das Paket „faster-whisper“ ist nicht installiert.\n"
    "Installieren mit:  pip install faster-whisper\n"
    "Alternativ ein vorhandenes Transkript importieren (Whisper-JSON, SRT, VTT oder TXT mit Zeitstempeln)."
)


def transcription_available() -> bool:
    """True, wenn faster-whisper (und numpy) importierbar sind."""
    try:
        import faster_whisper  # noqa: F401
        import numpy  # noqa: F401
    except Exception:  # noqa: BLE001 - kaputte Installation zählt als „nicht verfügbar“
        return False
    return True


def _load_audio_16k(video_path, ffmpeg: str | Path | None = None):
    """Audio per ffmpeg als float32-Array, 16 kHz mono.

    Bewusst nicht über PyAV (faster_whisper.decode_audio), das bei manchen
    Containern/Versionen hängen bleibt oder Speicher leckt.
    """
    import numpy as np

    from . import tools

    exe = str(ffmpeg or tools.require_tool("ffmpeg"))
    cmd = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(video_path),
           "-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    proc = subprocess.run(cmd, capture_output=True, check=False,
                          **tools.subprocess_kwargs())
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", "replace").strip()[-500:]
        raise RuntimeError(f"Audio konnte nicht gelesen werden ({Path(video_path).name}): {err or 'keine Tonspur?'}")
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(video_path, model: str = "small",
               progress: Callable[[int, int, str], None] | None = None,
               cancel: Callable[[], bool] | None = None) -> list[Segment]:
    """Video lokal mit faster-whisper transkribieren (Deutsch, Wort-Zeitstempel).

    ``progress(done, total, text)`` mit Sekunden; ``cancel()`` -> True bricht ab
    (:class:`TranscriptionCancelled`). Ohne faster-whisper: ``RuntimeError``.
    """
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # auch kaputte Installationen (DLL/ctranslate2)
        raise RuntimeError(_NOT_AVAILABLE) from exc

    if progress:
        progress(0, 1, "Audio wird gelesen …")
    audio = _load_audio_16k(video_path)
    duration = len(audio) / 16000.0
    total = max(1, round(duration))
    if cancel and cancel():
        raise TranscriptionCancelled("Transkription abgebrochen.")
    if progress:
        progress(0, total, f"Lade Whisper-Modell „{model}“ …")
    try:
        wm = WhisperModel(model, device="auto", compute_type="int8")
    except Exception:  # noqa: BLE001 - z. B. GPU/CUDA fehlt oder ohne int8
        wm = WhisperModel(model, device="cpu", compute_type="int8")
    seg_iter, _info = wm.transcribe(audio, language="de", word_timestamps=True, vad_filter=True,
                                    beam_size=5, condition_on_previous_text=False)
    segs: list[Segment] = []
    for s in seg_iter:  # Generator: die eigentliche Arbeit passiert hier
        words = [(float(w.start), float(w.end), str(w.word).strip()) for w in (s.words or [])]
        segs.append(Segment(float(s.start), float(s.end), str(s.text).strip(), "", words))
        if progress:
            progress(min(total, int(s.end)), total, f"Transkribiert bis {int(s.end) // 60}:{int(s.end) % 60:02d}")
        if cancel and cancel():
            raise TranscriptionCancelled("Transkription abgebrochen.")
    if progress:
        progress(total, total, "Transkription fertig.")
    return segs
