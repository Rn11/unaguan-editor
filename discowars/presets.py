"""Vorlagen: den Look einer Sendung (Stil, Personen, Ebenen, Bildformat …) wiederverwenden.

Eine Vorlage ist eine JSON-Datei ``*.vorlage.json`` mit ``"format": "discowars-vorlage"``.
Sie enthält nur Einstellungen – keine Ereignisse und kein Video. ``apply_preset``
überträgt genau diese Felder auf ein Projekt.

Der Benutzer-Vorlagenordner liegt im Zustandsordner der App unter ``vorlagen/``
(siehe ``discowars.gui.util.presets_dir``). Die Datei ``standard.vorlage.json``
darin ist die Standard-Vorlage für Datei › Neu.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from .model import DEFAULT_LAYERS, Person, Project

PRESET_FORMAT = "discowars-vorlage"
PRESET_VERSION = 1
PRESET_SUFFIX = ".vorlage.json"
DEFAULT_PRESET_FILE = "standard" + PRESET_SUFFIX
DEFAULT_PRESET_NAME = "Standard"

#: Projektfelder, die eine Vorlage enthält (Reihenfolge = Reihenfolge in der Datei).
PRESET_FIELDS = ("title", "style", "style_options", "persons", "product_count", "blind_label", "layers",
                 "table_seconds", "fps", "width", "height")


def preset_from_project(project: Project, name: str = "") -> dict:
    """Vorlage (dict) aus den Einstellungen eines Projekts."""
    d = {"format": PRESET_FORMAT, "version": PRESET_VERSION, "name": name or ""}
    d.update({
        "title": project.title,
        "style": project.style,
        "style_options": dict(project.style_options or {}),
        "persons": [{"key": p.key, "name": p.name} for p in project.persons],
        "product_count": int(project.product_count),
        "blind_label": project.blind_label,
        "layers": dict(project.layers or {}),
        "table_seconds": float(project.table_seconds),
        "fps": float(project.fps),
        "width": int(project.width),
        "height": int(project.height),
    })
    return d


def save_preset(project: Project, path, name: str | None = None) -> Path:
    """Speichert die Einstellungen von ``project`` als Vorlage (atomar). Liefert den Pfad."""
    path = Path(path)
    if name is None:
        name = preset_name_from_path(path)
    data = preset_from_project(project, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def preset_name_from_path(path) -> str:
    n = Path(path).name
    if n.lower().endswith(PRESET_SUFFIX):
        n = n[: -len(PRESET_SUFFIX)]
    elif n.lower().endswith(".json"):
        n = n[:-5]
    return DEFAULT_PRESET_NAME if n.lower() == "standard" else n


def _num(d: dict, key: str, typ, lo, hi):
    from .model import checked_number
    if isinstance(d[key], str):      # Vorlagen enthalten echte Zahlen, keinen Text
        raise ValueError(f"„{key}“ muss eine Zahl sein, gefunden: {d[key][:40]!r}")
    return checked_number(d[key], typ, lo, hi, f"„{key}“")


def validate_preset(d) -> dict:
    """Prüft eine eingelesene Vorlage und liefert ein bereinigtes dict. Fehler -> ValueError (deutsch)."""
    if not isinstance(d, dict):
        raise ValueError("Die Datei ist keine DiscoWars-Vorlage.")
    fmt = d.get("format")
    if fmt != PRESET_FORMAT:
        if fmt == "discowars-punkte" or "events" in d:
            raise ValueError("Das ist eine Projektdatei, keine Vorlage. Projekte über Datei › Öffnen laden.")
        raise ValueError("Die Datei ist keine DiscoWars-Vorlage (Kennung „format“ fehlt oder ist falsch).")
    ver = d.get("version")
    if not isinstance(ver, int) or ver < 1:
        raise ValueError("Die Vorlage hat keine gültige Versionsnummer.")
    if ver > PRESET_VERSION:
        raise ValueError(f"Die Vorlage stammt aus einer neueren Programmversion (Version {ver}). "
                         "Bitte den Editor aktualisieren.")
    out: dict = {"name": str(d.get("name") or "")}
    try:
        for k in ("title", "style", "blind_label"):
            if k in d:
                if not isinstance(d[k], str):
                    raise ValueError(f"„{k}“ muss ein Text sein")
                out[k] = d[k]
        if "style_options" in d:
            if not isinstance(d["style_options"], dict):
                raise ValueError("„style_options“ muss eine Zuordnung sein")
            out["style_options"] = dict(d["style_options"])
        if "layers" in d:
            if not isinstance(d["layers"], dict):
                raise ValueError("„layers“ muss eine Zuordnung sein")
            out["layers"] = {str(k): bool(v) for k, v in d["layers"].items()}
        if "persons" in d:
            ps = d["persons"]
            if not isinstance(ps, list) or not ps:
                raise ValueError("„persons“ muss eine nicht-leere Liste sein")
            persons = []
            for i, x in enumerate(ps, start=1):
                if not isinstance(x, dict) or not str(x.get("key") or "").strip():
                    raise ValueError(f"Person Nr. {i} hat keinen Schlüssel")
                key = str(x["key"]).strip()
                persons.append({"key": key, "name": str(x.get("name") or key)})
            keys = [p["key"] for p in persons]
            if len(set(keys)) != len(keys):
                raise ValueError("Personen-Schlüssel sind doppelt vergeben")
            out["persons"] = persons
        if "product_count" in d:
            out["product_count"] = _num(d, "product_count", int, 1, 99)
        if "table_seconds" in d:
            out["table_seconds"] = _num(d, "table_seconds", float, 0.1, 3600)
        if "fps" in d:
            out["fps"] = _num(d, "fps", float, 1, 1000)
        if "width" in d:
            out["width"] = _num(d, "width", int, 16, 16384)
        if "height" in d:
            out["height"] = _num(d, "height", int, 16, 16384)
    except ValueError as exc:
        raise ValueError(f"Die Vorlage ist fehlerhaft: {exc}.") from None
    return out


def load_preset(path) -> dict:
    """Lädt eine Vorlage. Kaputte/fremde Dateien -> ValueError mit deutscher Meldung."""
    from .model import MAX_FILE_BYTES, decode_text
    with open(path, "rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Die Datei ist zu groß für eine Vorlage.")
    try:
        d = json.loads(decode_text(raw, fallback=None))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Die Vorlage ist beschädigt (Fehler in Zeile {exc.lineno}, "
                         f"Spalte {exc.colno}).") from None
    except RecursionError:
        raise ValueError("Die Vorlage ist beschädigt (zu tief verschachtelt).") from None
    except ValueError as exc:
        raise ValueError(f"Die Datei ist keine Vorlage ({str(exc).rstrip('.')}).") from None
    out = validate_preset(d)
    if not out["name"]:
        out["name"] = preset_name_from_path(path)
    return out


def apply_preset(project: Project, preset: dict) -> Project:
    """Überträgt die Vorlagen-Felder auf ``project`` (Ereignisse und Video bleiben unberührt)."""
    p = validate_preset({"format": PRESET_FORMAT, "version": PRESET_VERSION, **preset})
    for k in ("title", "style", "blind_label", "product_count", "table_seconds", "fps", "width", "height"):
        if k in p:
            setattr(project, k, p[k])
    if "style_options" in p:
        project.style_options = dict(p["style_options"])
    if "layers" in p:
        project.layers = {**DEFAULT_LAYERS, **p["layers"]}
    if "persons" in p:
        project.persons = [Person(x["key"], x["name"]) for x in p["persons"]]
    return project


def builtin_default_preset() -> dict:
    """Werkseinstellung (Standardwerte eines leeren Projekts) als Vorlage."""
    return validate_preset(preset_from_project(Project(), DEFAULT_PRESET_NAME))


def _safe_filename(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")
    return s or "Vorlage"


def preset_path_for(directory, name: str) -> Path:
    """Dateipfad für eine Vorlage namens ``name`` im Ordner ``directory``."""
    if name.strip().lower() == DEFAULT_PRESET_NAME.lower():
        return Path(directory) / DEFAULT_PRESET_FILE
    return Path(directory) / (_safe_filename(name.strip()) + PRESET_SUFFIX)


def list_presets(directory) -> list[tuple[str, Path]]:
    """Vorlagen im Ordner als ``[(name, pfad)]``; „Standard“ zuerst, dann alphabetisch."""
    d = Path(directory)
    if not d.is_dir():
        return []
    items: list[tuple[str, Path]] = []
    for f in d.iterdir():
        if f.is_file() and f.name.lower().endswith(PRESET_SUFFIX):
            items.append((preset_name_from_path(f), f))
    items.sort(key=lambda x: (x[1].name.lower() != DEFAULT_PRESET_FILE, x[0].lower()))
    return items


def default_preset(directory) -> dict:
    """Die Standard-Vorlage: ``standard.vorlage.json`` im Ordner, sonst Werkseinstellung.

    Ist die Datei kaputt, wird die Werkseinstellung genutzt (Neu soll nie scheitern).
    """
    f = Path(directory) / DEFAULT_PRESET_FILE
    if f.is_file():
        try:
            return load_preset(f)
        except (OSError, ValueError):
            pass
    return builtin_default_preset()


def new_project(directory=None) -> Project:
    """Neues, leeres Projekt mit der Standard-Vorlage aus ``directory`` (falls vorhanden)."""
    p = Project()
    if directory is not None:
        apply_preset(p, default_preset(directory))
    return p
