"""Lokaler Zustand der App (Einstellungen, bekannte Clips, Log).

Liegt unter Windows in ``%APPDATA%\\CS2Clipper``, sonst in ``~/.config/cs2clipper``.
``CS2CLIPPER_STATE_DIR`` überschreibt den Ort (Tests, portable Nutzung).
Alle Funktionen sind robust: kaputte oder fehlende Dateien gelten als leer,
Fehler landen im Log und nie beim Nutzer als Absturz.
"""
from __future__ import annotations

import faulthandler
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .fsutil import replace_retry

log = logging.getLogger("cs2clipper")

SETTINGS_FILE = "settings.json"
LOG_FILE = "cs2clipper.log"
CRASH_FILE = "absturz.log"      # Stapelspuren bei harten Abstürzen (schreibt faulthandler)
MAX_LOG_BYTES = 1_000_000
_settings_lock = threading.RLock()


def state_dir() -> Path:
    env = os.environ.get("CS2CLIPPER_STATE_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "CS2Clipper"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "cs2clipper"


def _load(name: str, tries: int = 6) -> dict[str, Any]:
    """Zustandsdatei lesen. OSError, wenn es sie gibt, sie aber gesperrt/nicht lesbar ist
    (Virenscanner & Co. halten Dateien unter Windows oft kurz offen, darum mehrere Versuche)."""
    p = state_dir() / name
    for i in range(tries):
        try:
            raw = p.read_bytes()
            break
        except FileNotFoundError:
            return {}
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, dict):
            return data
        reason: object = "kein JSON-Objekt"
    except (ValueError, RecursionError) as e:
        reason = e
    log.warning("Zustandsdatei %s ist beschädigt, wird ignoriert: %s", p, reason)
    if raw.strip():         # beim nächsten Speichern wäre der Inhalt sonst endgültig weg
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
    except (OSError, ValueError, TypeError) as e:     # ValueError: Zeichen, die UTF-8 nicht kennt
        log.warning("Zustandsdatei %s nicht schreibbar: %s", d / name, e)
        return False


def get_setting(key: str, default: Any = None) -> Any:
    return read_json(SETTINGS_FILE).get(key, default)


def set_setting(key: str, value: Any) -> bool:
    with _settings_lock:
        try:
            data = _load(SETTINGS_FILE)
        except OSError as e:    # gerade gesperrt: nicht überschreiben, sonst wären alle anderen Einstellungen weg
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
        h = RotatingFileHandler(state_dir() / LOG_FILE, maxBytes=MAX_LOG_BYTES, backupCount=1, encoding="utf-8")
    except OSError:
        return None
    h._cs2clipper = True  # type: ignore[attr-defined]
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    return state_dir() / LOG_FILE


_crash_file = None      # offen halten, faulthandler schreibt beim Absturz direkt hinein


def install_crash_log(notify: Callable[[str], None] | None = None) -> None:
    """Unerwartete Fehler ins Log schreiben statt sie (in der .exe ohne Konsole) zu verschlucken.

    Ein Fehler in einem Klick-Handler beendet die App nicht. ``notify(Kurztext)`` meldet ihn der
    Oberfläche. Derselbe Fehler (gleiche Stelle) steht nur die ersten Male ausführlich im Log,
    sonst würde z. B. ein Fehler beim Zeichnen es fluten. Harte Abstürze landen in ``absturz.log``.
    """
    global _crash_file
    seen: dict[tuple, int] = {}

    def report(kind, value, tb, where: str) -> None:
        last = tb
        while last is not None and last.tb_next is not None:
            last = last.tb_next
        key = (kind, last.tb_frame.f_code if last else None, last.tb_lineno if last else 0)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] <= 3:
            log.error("Unerwarteter Fehler%s", where, exc_info=(kind, value, tb))

    def hook(kind, value, tb) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, tb)
            return
        report(kind, value, tb, "")
        if sys.stderr is not None:
            sys.__excepthook__(kind, value, tb)
        if notify is not None:
            try:
                notify(f"{kind.__name__}: {value}")
            except Exception:  # noqa: BLE001 - die Meldung darf nie selbst zum Fehler werden
                log.exception("Fehlermeldung nicht anzeigbar")

    def thread_hook(args) -> None:
        if args.exc_type is not SystemExit:
            report(args.exc_type, args.exc_value, args.exc_traceback,
                   f" im Hintergrund ({args.thread.name if args.thread else '?'})")

    sys.excepthook = hook
    threading.excepthook = thread_hook
    path = state_dir() / CRASH_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        big = path.exists() and path.stat().st_size > MAX_LOG_BYTES
        f = open(path, "w" if big else "a", encoding="utf-8")
        faulthandler.enable(file=f, all_threads=True)
        _crash_file = f
    except (OSError, RuntimeError, ValueError) as e:
        log.warning("Absturz-Protokoll nicht verfügbar: %s", e)
