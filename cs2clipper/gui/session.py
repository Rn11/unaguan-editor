"""Letzte Sitzung merken und beim nächsten Start wiederherstellen.

Gespeichert wird in ``session.json`` im Zustandsordner (siehe
``cs2clipper.core.state``): Videos, Notizdateien, Freitext, Zielordner,
Schnitt-Optionen, manuell gewählte Zuordnungen, Fenstergröße und -position,
die zuletzt offene Seite und ob schon eingelesen war.

Die Datei ist bewusst einfaches JSON. Ist sie kaputt oder von einer anderen
Version, startet die App einfach leer.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from cs2clipper.core import state

SESSION_FILE = "session.json"
VERSION = 1


@dataclass
class Session:
    videos: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    free_text: str = ""
    out_dir: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    manual: dict[str, list[str] | None] = field(default_factory=dict)   # Video -> [Quelle, Gruppe(, Nr)] oder None
    geometry: str = ""          # QMainWindow.saveGeometry() als Base64
    tab: int = 0
    parsed: bool = False

    @property
    def empty(self) -> bool:
        return not (self.videos or self.notes or self.free_text.strip())

    def to_json(self) -> dict[str, Any]:
        return {"version": VERSION, "videos": self.videos, "notes": self.notes, "free_text": self.free_text,
                "out_dir": self.out_dir, "options": self.options, "manual": self.manual,
                "geometry": self.geometry, "tab": self.tab, "parsed": self.parsed}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Session | None:
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return None

        def strs(v) -> list[str]:
            return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

        manual = {}
        if isinstance(data.get("manual"), dict):
            for k, v in data["manual"].items():
                if v is None or (isinstance(v, list) and len(v) in (2, 3) and all(isinstance(x, str) for x in v)):
                    manual[str(k)] = v
        tab = data.get("tab")
        return cls(
            videos=strs(data.get("videos")), notes=strs(data.get("notes")),
            free_text=data.get("free_text") if isinstance(data.get("free_text"), str) else "",
            out_dir=data.get("out_dir") if isinstance(data.get("out_dir"), str) else "",
            options=data.get("options") if isinstance(data.get("options"), dict) else {},
            manual=manual,
            geometry=data.get("geometry") if isinstance(data.get("geometry"), str) else "",
            tab=max(0, min(tab, 100)) if isinstance(tab, int) else 0,
            parsed=bool(data.get("parsed")),
        )

    def missing_files(self) -> list[str]:
        """Videos und Notizdateien, die es nicht mehr gibt."""
        return [p for p in self.videos + self.notes if not os.path.exists(p)]

    def without_missing(self) -> Session:
        gone = set(self.missing_files())
        out_dir = self.out_dir if (not self.out_dir or os.path.isdir(self.out_dir)) else ""
        return Session(
            videos=[v for v in self.videos if v not in gone], notes=[n for n in self.notes if n not in gone],
            free_text=self.free_text, out_dir=out_dir, options=dict(self.options),
            manual={k: v for k, v in self.manual.items() if k not in gone},
            geometry=self.geometry, tab=self.tab, parsed=self.parsed)


def load() -> Session | None:
    return Session.from_json(state.read_json(SESSION_FILE))


def save(s: Session) -> bool:
    return state.write_json(SESSION_FILE, s.to_json())


def clear() -> bool:
    return state.write_json(SESSION_FILE, {"version": VERSION})
