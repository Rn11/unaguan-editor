"""Update-Prüfung über die GitHub-Releases-API.

``check()`` blockiert (Netz), daher in der GUI nur im Hintergrund-Thread aufrufen.
Fehler (kein Netz, Rate-Limit, kaputte Antwort) geben ``None`` zurück und landen
nur im Log.

Hinweis: ``/releases/latest`` liefert keine Pre-Releases. Alle 0.x-Versionen sind
Pre-Releases, deshalb wird die Liste gelesen und die höchste Version genommen.
"""
from __future__ import annotations

import errno
import http.client
import json
import logging
import re
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass

from cs2clipper import __version__

log = logging.getLogger("cs2clipper")

REPO = "Rn11/unaguan-editor"
API_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
SETTING_KEY = "update_check"


@dataclass
class UpdateInfo:
    version: str
    url: str            # Setup.exe, sonst Release-Seite
    page: str           # Release-Seite
    notes: str = ""
    setup: "Asset | None" = None     # Installer (für Setup-Installationen)
    zip: "Asset | None" = None       # ZIP (für die portable Variante)
    sums_url: str = ""               # SHA256SUMS.txt, falls vorhanden (Ersatz für fehlende digest-Felder)


@dataclass
class Asset:
    name: str
    url: str
    sha256: str = ""    # aus dem "digest"-Feld der GitHub-API, sonst leer
    size: int = 0


def _asset(a: dict) -> Asset | None:
    url = str(a.get("browser_download_url") or "")
    if not url:
        return None
    digest = str(a.get("digest") or "")
    sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        sha = ""
    try:
        size = int(a.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return Asset(str(a.get("name", "")), url, sha, size)


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+)*)\s*", text or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def newest(releases: list, current: str = __version__) -> UpdateInfo | None:
    """Höchstes veröffentlichtes Release, falls neuer als ``current``."""
    best = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        tag = str(r.get("tag_name") or "")
        v = parse_version(tag)
        if v is None or not is_newer(tag, current):
            continue
        if best is None or is_newer(tag, best[0]):
            best = (tag, r)
    if best is None:
        return None
    tag, r = best
    page = str(r.get("html_url") or RELEASES_PAGE)
    setup = zipa = None
    sums = ""
    for a in r.get("assets") or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name", "")).lower()
        asset = _asset(a)
        if asset is None:
            continue
        if setup is None and name.endswith(".exe") and "setup" in name:
            setup = asset
        elif zipa is None and name.endswith(".zip"):
            zipa = asset
        elif name == "sha256sums.txt":
            sums = asset.url
    return UpdateInfo(version=tag.lstrip("vV"), url=setup.url if setup else page, page=page,
                      notes=str(r.get("body") or ""), setup=setup, zip=zipa, sums_url=sums)


def fetch_releases(timeout: float = 6.0) -> list:
    req = urllib.request.Request(API_URL, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"CS2Clipper/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (feste https-URL)
        return json.loads(resp.read(20_000_000).decode("utf-8"))


def explain_error(e: BaseException) -> str:
    """Netz- und Dateifehler in einem verständlichen deutschen Satz."""
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (403, 429):
            return "GitHub lässt gerade keine weiteren Anfragen zu. Bitte in einer Stunde noch einmal versuchen."
        if e.code >= 500:
            return "GitHub ist gerade gestört. Bitte später noch einmal versuchen."
        return f"GitHub antwortet mit Fehler {e.code}."
    reason = getattr(e, "reason", None)
    if isinstance(e, urllib.error.URLError) and isinstance(reason, BaseException):
        e = reason
    if isinstance(e, ssl.SSLError):
        return ("Sichere Verbindung zu GitHub nicht möglich. Bitte Datum und Uhrzeit des Rechners prüfen, "
                f"auch Virenscanner können stören. ({e})")
    if isinstance(e, socket.gaierror):
        return "Keine Internetverbindung (GitHub ist nicht erreichbar)."
    if isinstance(e, TimeoutError):
        return "GitHub antwortet nicht (Zeitüberschreitung). Bitte die Internetverbindung prüfen."
    if isinstance(e, (ConnectionError, http.client.HTTPException)):
        return "Die Verbindung ist abgerissen. Bitte die Internetverbindung prüfen und noch einmal versuchen."
    if isinstance(e, OSError):
        if e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112):
            return "Der Datenträger ist voll."
        if e.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH) or getattr(e, "winerror", None) in (10051, 10065):
            return "Keine Internetverbindung (GitHub ist nicht erreichbar)."
        if isinstance(e, PermissionError):
            return f"Zugriff verweigert: {e.filename or e}"
    return str(e) or type(e).__name__


def check(current: str = __version__, timeout: float = 6.0, raise_errors: bool = False) -> UpdateInfo | None:
    """Neueres Release oder None. Wirft nur mit ``raise_errors=True`` (Fehler stehen immer im Log)."""
    try:
        info = newest(fetch_releases(timeout), current)
    except Exception as e:  # noqa: BLE001 – Update-Prüfung darf nie stören
        log.info("Update-Prüfung fehlgeschlagen: %s", e)
        if raise_errors:
            raise
        return None
    log.info("Update-Prüfung: %s", f"neue Version {info.version}" if info else "aktuell")
    return info
