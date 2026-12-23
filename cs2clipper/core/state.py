"""Lokaler Zustand der App (Einstellungen, bekannte Clips, Log).

Liegt unter Windows in ``%APPDATA%\\CS2Clipper``, sonst in ``~/.config/cs2clipper``.
``CS2CLIPPER_STATE_DIR`` überschreibt den Ort (Tests, portable Nutzung).
Alle Funktionen sind robust: kaputte oder fehlende Dateien gelten als leer,
Fehler landen im Log und nie beim Nutzer als Absturz.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .fsutil import replace_retry

log = logging.getLogger("cs2clipper")

SETTINGS_FILE = "settings.json"
LOG_FILE = "cs2clipper.log"
_settings_lock = threading.RLock()


def state_dir() -> Path:
    env = os.environ.get("CS2CLIPPER_STATE_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "CS2Clipper"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cs2clipper"


def _load(name: str) -> dict[str, Any]:
    """Wie ``read_json``, wirft aber ``OSError``, wenn die Datei da, aber nicht lesbar ist."""
    p = state_dir() / name
    for i in range(6):
        try:
            raw = p.read_bytes()
            break
        except FileNotFoundError:
            return {}
        except PermissionError:         # Virenscanner o. Ä.: kurz danach geht es wieder
            if i == 5:
                raise
            time.sleep(0.05)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict):
            return data
        reason = "kein JSON-Objekt"
    except ValueError as e:
        reason = str(e)
    log.warning("Zustandsdatei %s beschädigt, wird ignoriert: %s", p, reason)
    if raw.strip():                     # beim nächsten Speichern wäre der Inhalt sonst endgültig weg
        try:
            p.with_name(p.name + ".kaputt").write_bytes(raw)
        except OSError:
            pass
    return {}


def read_json(name: str) -> dict[str, Any]:
    try:
        return _load(name)
    except OSError as e:
        log.warning("Zustandsdatei %s nicht lesbar, wird ignoriert: %s", state_dir() / name, e)
        return {}


def write_json(name: str, data: dict[str, Any]) -> bool:
    """Atomar schreiben (erst temporär, dann ersetzen). False bei Fehler."""
    d = state_dir()
    tmp = d / (name + ".tmp")
    try:
        d.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        replace_retry(tmp, d / name, tries=6)
        return True
    except (OSError, ValueError) as e:      # ValueError: nicht darstellbare Zeichen in Dateinamen
        log.warning("Zustandsdatei %s nicht schreibbar: %s", d / name, e)
        return False


def get_setting(key: str, default: Any = None) -> Any:
    return read_json(SETTINGS_FILE).get(key, default)


def set_setting(key: str, value: Any) -> bool:
    with _settings_lock:
        try:
            data = _load(SETTINGS_FILE)
        except OSError as e:            # gerade nicht lesbar: nicht mit einer fast leeren Datei überschreiben
            log.warning("Einstellung %s nicht gespeichert: %s", key, e)
            return False
        data[key] = value
        return write_json(SETTINGS_FILE, data)


def setup_logging() -> Path | None:
    """Log-Datei im Zustandsordner anlegen (einmalig). Gibt den Pfad zurück oder None."""
    if any(getattr(h, "_cs2clipper", False) for h in log.handlers):
        return state_dir() / LOG_FILE
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        h = logging.FileHandler(state_dir() / LOG_FILE, encoding="utf-8")
    except OSError:
        return None
    h._cs2clipper = True  # type: ignore[attr-defined]
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    return state_dir() / LOG_FILE
