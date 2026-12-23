"""Anmerkungen im Kommentar eines Clips erkennen (nur lesen, die Notizen werden hier nie geändert).

* ``KUERZEN``  – „vllt kürzer“, „viel schnibbeln“, „bisschen trimmen“: Hier ist noch etwas zu tun.
* ``ZEIT``     – „vllt erst ab 17:32“, „nur bis 25:03“: möglicher anderer Start bzw. anderes Ende.
* ``TEIL``     – „part 1“, „Teil 2“: gehört zu einer Reihe. Die Reihenfolge der Clips bleibt immer, wie sie ist.

:func:`find_hints` liefert die Textstellen (zum farbigen Markieren), :func:`cues` die Zeiten, die
wirklich im Clip liegen (für Zeitleiste und Schnitt-Vorschlag).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .notes import TIME_RE, Clip, parse_time_match

KUERZEN, ZEIT, TEIL = "kuerzen", "zeit", "teil"
START, ENDE = "start", "end"


@dataclass(frozen=True)
class Hint:
    kind: str                   # KUERZEN, ZEIT oder TEIL
    start: int                  # Textstelle (Zeichen von/bis)
    end: int
    seconds: int | None = None  # ZEIT: die genannte Zeit
    which: str = ""             # ZEIT: START („ab“) oder ENDE („bis“)
    part: str = ""              # TEIL: die Nummer


MAX_LEN = 500       # weiter hinten steht in echten Notizen nichts mehr, und kaputte Dateien bleiben schnell
_UE = "(?:ü|ue|u\u0308)"
_MAYBE = r"(?:v[ie]*l+[ei]*i?c?h?t|vll|evtl|eventuell|ggf)\.?"
_SOFT = rf"(?:(?:{_MAYBE}|v+i+e+l+|etwas|(?:ein\s+)?bis+chen|noch|nur|eher|lieber|erst)\s+){{0,5}}"
_TRIM_RE = re.compile(
    rf"(?<!\w){_SOFT}(?:(?:ge|ver|ab|ein)?k{_UE}rz(?!lich)\w*|\w*schni(?:b+|p+)[el]\w*"
    r"|(?:weg|raus|rein|ab|zu|be|zurecht|zusammen)?schneiden|(?:raus|weg)?cutten|trimmen|straffen|zu\s+lang)(?!\w)", re.I)
_APPROX = r"(?:(?:ca|circa|etwa|ungef(?:ä|ae)hr|so)\.?\s+|~\s*)?"
_CUE_RE = re.compile(
    rf"(?<!\w){_SOFT}(?:"
    r"(?P<ab>(?:start(?:et)?|beginnt?|anfang)\s+(?:erst\s+)?(?:ab|bei|um)|ab|von|(?<=erst )(?:bei|um)|(?<=erst )(?=\d))"
    r"|(?P<bis>(?:ende|endet|schluss|stop+)\s+(?:ab|bei|um)|bis))"
    rf"\s*{_APPROX}(?P<zeit>{TIME_RE.pattern})", re.I)
_PART_RE = re.compile(
    r"(?<!\w)(?:(?:part|teil|pt\.?)\s*[#.:\-]?\s*(\d{1,2}(?:[+&/]\d{1,2})?)(?!\d|[:.]\d)(?!\w)"
    r"|(\d{1,2})\.\s*(?:part|teil)(?!\w))", re.I)


@lru_cache(maxsize=4096)
def find_hints(text: str) -> tuple[Hint, ...]:
    """Alle Anmerkungen im Text, nach Stelle sortiert und ohne Überschneidungen."""
    text = text[:MAX_LEN]
    found = []
    for m in _CUE_RE.finditer(text):
        t = TIME_RE.match(text, m.start("zeit"))
        if t is not None:
            found.append(Hint(ZEIT, m.start(), m.start("zeit") + len(m["zeit"].rstrip()), parse_time_match(t)[0],
                              START if m["ab"] is not None else ENDE))
    found += [Hint(KUERZEN, m.start(), m.end()) for m in _TRIM_RE.finditer(text)]
    found += [Hint(TEIL, m.start(), m.end(), part=m[1] or m[2]) for m in _PART_RE.finditer(text)]
    out: list[Hint] = []
    for h in sorted(found, key=lambda h: (h.start, h.kind != ZEIT)):
        if not out or h.start >= out[-1].end:
            out.append(h)
    return tuple(out)


def cues(clip: Clip) -> list[tuple[str, int]]:
    """Mögliche andere Grenzen des Clips als (START/ENDE, Sekunde). Nur Zeiten echt innerhalb des Clips:
    Ist der Clip schon so geschnitten wie angemerkt, gibt es nichts mehr anzubieten."""
    out = []
    for h in find_hints(clip.comment):
        if h.kind == ZEIT and clip.start < h.seconds < clip.end and (h.which, h.seconds) not in out:
            out.append((h.which, h.seconds))
    return out


def part(comment: str) -> str:
    """Nummer aus „part 1“/„Teil 1“, sonst leer."""
    return next((h.part for h in find_hints(comment) if h.kind == TEIL), "")


def wants_trim(comment: str) -> bool:
    return any(h.kind == KUERZEN for h in find_hints(comment))
