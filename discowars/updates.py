"""Update-Prüfung und Update mit einem Klick für den DiscoWars Overlay-Editor.

Gleicher Ablauf wie beim CS2 Clipper (``cs2clipper/core/updates.py`` + ``selfupdate.py``),
aber eigenständig, weil der Editor ohne das cs2clipper-Paket ausgeliefert wird:

1. ``check()`` liest die GitHub-Releases (nur Tags ``discowars-v…``) und liefert ein neueres
   Release oder ``None`` (blockiert -> in der GUI im Hintergrund-Thread aufrufen).
2. ``install_kind()``: ``"setup"`` (Inno-Setup), ``"portable"`` (ZIP) oder ``"source"``.
3. ``prepare()`` lädt Setup.exe bzw. ZIP per HTTPS von GitHub, prüft SHA-256
   (``digest`` der API, sonst ``SHA256SUMS.txt``), packt die ZIP aus. Ändert noch nichts.
4. ``launch()`` startet ein verstecktes PowerShell-Skript, die App beendet sich; das Skript
   installiert (Setup still mit UAC-Abfrage, da in C:\\Program Files) und startet neu.
   Protokoll: ``update.log`` im Zustandsordner (``%APPDATA%\\DiscoWars``).
5. Beim nächsten Start meldet ``pending_result()``, ob die neue Version läuft.
"""
from __future__ import annotations

import base64
import errno
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

log = logging.getLogger("discowars")


# ------------------------------------------------------------------ Zustand (ohne Qt)
def _state_dir() -> Path:
    """Wie ``gui.util.state_dir`` (Env ``DISCOWARS_STATE_DIR`` überschreibt)."""
    env = os.environ.get("DISCOWARS_STATE_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home()) / "DiscoWars"
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "DiscoWars"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "DiscoWars"
    p.mkdir(parents=True, exist_ok=True)
    return p


SETTINGS_FILE = "einstellungen.json"
_settings_lock = threading.RLock()


def _load_settings() -> dict:
    """Wirft ``OSError``, wenn die Datei da, aber gerade nicht lesbar ist (z. B. Virenscanner)."""
    path = _state_dir() / SETTINGS_FILE
    for i in range(6):
        try:
            raw = path.read_bytes()
            break
        except FileNotFoundError:
            return {}
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.05)
    try:
        d = json.loads(raw.decode("utf-8-sig"))
        if isinstance(d, dict):
            return d
    except ValueError:
        pass
    if raw.strip():
        log.warning("%s ist beschädigt, Kopie liegt daneben (.kaputt)", path)
        try:
            path.with_name(path.name + ".kaputt").write_bytes(raw)
        except OSError:
            pass
    return {}


def get_setting(key: str, default=None):
    try:
        with _settings_lock:
            return _load_settings().get(key, default)
    except OSError as e:
        log.info("Einstellungen nicht lesbar: %s", e)
        return default


def set_setting(key: str, value) -> None:
    try:
        with _settings_lock:
            d = _load_settings()        # nicht lesbar -> OSError -> nichts überschreiben
            if value is None:
                d.pop(key, None)
            else:
                d[key] = value
            path = _state_dir() / SETTINGS_FILE
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            for i in range(6):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if i == 5:
                        raise
                    time.sleep(0.05)
    except (OSError, ValueError) as e:
        log.info("Einstellung %s nicht gespeichert: %s", key, e)


def check_enabled() -> bool:
    if os.environ.get("DISCOWARS_NO_UPDATE_CHECK"):
        return False
    return bool(get_setting(SETTING_KEY, True))


def set_check_enabled(on: bool) -> None:
    set_setting(SETTING_KEY, bool(on))


# ------------------------------------------------------------------ Releases
REPO = "Rn11/unaguan-editor"
API_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
SETTING_KEY = "update_check"
TAG_PREFIX = "discowars-v"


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


def _newest_plain(releases: list, current: str = __version__) -> UpdateInfo | None:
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


def newest(releases: list, current: str = __version__) -> UpdateInfo | None:
    """Höchstes DiscoWars-Release (Tag ``discowars-v<ver>``), falls neuer als ``current``.
    Releases des CS2 Clippers (Tags ``v<ver>``) im selben Repository werden ignoriert."""
    mine = []
    for r in releases if isinstance(releases, list) else []:
        if isinstance(r, dict) and str(r.get("tag_name") or "").lower().startswith(TAG_PREFIX):
            mine.append(dict(r, tag_name=str(r["tag_name"])[len(TAG_PREFIX):]))
    return _newest_plain(mine, current)


def fetch_releases(timeout: float = 6.0) -> list:
    req = urllib.request.Request(API_URL, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"DiscoWars/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (feste https-URL)
        return json.loads(resp.read(10_000_000).decode("utf-8"))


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


# ------------------------------------------------------------------ Update mit einem Klick
EXE_NAME = "DiscoWars.exe"
PENDING_KEY = "pending_update"
UPDATE_LOG = "update.log"
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
CHUNK = 256 * 1024
DOWNLOAD_TRIES = 5          # nach einem Abriss wird an derselben Stelle weitergeladen
STAGING = ".update-neu"     # neue Dateien (ZIP-Variante), liegt im Programmordner
WORK_PREFIX = "discowars-update-"
APP_ID = "{B3D5F0A2-6E41-4B7C-9A2E-8D1C5F7E3A64}"     # wie in packaging/discowars-installer.iss
UNINSTALL_KEYS = tuple(rf"{hive}:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
                       for hive in ("HKLM", "HKCU"))
MUTEX_NAME = "DiscoWarsRunning"                     # AppMutex im Installer

Progress = Callable[[int, int], None]     # (bisher, gesamt; gesamt 0 = unbekannt)


class UpdateError(Exception):
    """Für den Nutzer verständliche Fehlermeldung (deutsch)."""


class Cancelled(UpdateError):
    pass


@dataclass
class Prepared:
    kind: str           # "setup" | "portable"
    version: str
    app_dir: Path
    payload: Path       # Setup.exe bzw. ausgepackter Ordner mit der neuen exe
    work_dir: Path


# ------------------------------------------------------------------ Installationsart
def app_dir() -> Path:
    return Path(sys.executable).resolve().parent


def install_kind(directory: Path | None = None, frozen: bool | None = None) -> str:
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return "source"
    d = directory or app_dir()
    try:
        if any(d.glob("unins*.exe")):
            return "setup"
    except OSError:
        pass
    return "portable"


def is_writable(directory: Path) -> bool:
    try:
        fd, name = tempfile.mkstemp(prefix=".discowars-schreibtest-", dir=directory)
        os.close(fd)
        os.unlink(name)
        return True
    except OSError:
        return False


def can_self_update(info: UpdateInfo | None, kind: str | None = None) -> bool:
    if info is None:
        return False
    if kind is None:
        if sys.platform != "win32":
            return False
        kind = install_kind()
    if kind == "setup":
        return info.setup is not None
    if kind == "portable":
        return info.zip is not None
    return False


def other_instances(run=subprocess.run) -> int:
    """Wie viele weitere Fenster der App laufen (nur Windows, im Zweifel 0)."""
    if sys.platform != "win32":
        return 0
    try:
        out = run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/FO", "CSV", "/NH"], capture_output=True,
                  stdin=subprocess.DEVNULL, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    pids = re.findall(rb'^"' + re.escape(EXE_NAME.encode()) + rb'","(\d+)"', out or b"", re.M | re.I)
    return len({int(p) for p in pids} - {os.getpid()})


def _check_ready(kind: str, directory: Path) -> None:
    """Hindernisse melden, bevor etwas geladen bzw. die App beendet wird."""
    if other_instances():
        raise UpdateError("DiscoWars Overlay-Editor ist noch in einem weiteren Fenster offen. "
                          "Bitte dort beenden und das Update noch einmal starten.")
    if kind == "portable" and not is_writable(directory):
        raise UpdateError(f"Keine Schreibrechte im Programmordner:\n{directory}\n\n"
                          "Bitte die App in einen eigenen Ordner (z. B. Dokumente) entpacken "
                          "oder die Setup-Version installieren.")


def _check_space(directory: Path, need: int) -> None:
    try:
        free = shutil.disk_usage(directory).free
    except OSError:
        return
    if need > free:
        raise UpdateError(f"Zu wenig Speicherplatz für das Update: {need / 1e6:.0f} MB nötig, "
                          f"{free / 1e6:.0f} MB frei in\n{directory}")


# ------------------------------------------------------------------ Download
def _check_url(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not any(u.hostname == h or (u.hostname or "").endswith("." + h)
                                      for h in ALLOWED_HOSTS):
        raise UpdateError(f"Unerwartete Download-Adresse, Update abgebrochen:\n{url}")


def _open(url: str, timeout: float, start: int = 0):
    _check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": f"DiscoWars/{__version__}",
                                               "Accept": "application/octet-stream"})
    if start:
        req.add_header("Range", f"bytes={start}-")
    resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (nur https, Host geprüft)
    _check_url(resp.geturl())   # auch nach Weiterleitungen nur GitHub
    return resp


def expected_sha256(asset: Asset, sums_url: str = "", timeout: float = 20.0) -> str:
    if asset.sha256:
        return asset.sha256
    if sums_url:
        try:
            with _open(sums_url, timeout) as resp:
                text = resp.read(200_000).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as e:
            raise UpdateError(f"Download fehlgeschlagen: {explain_error(e)}") from e
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == asset.name and len(parts[0]) == 64:
                return parts[0].lower()
    raise UpdateError("Für diesen Download gibt es keine Prüfsumme. Aus Sicherheitsgründen wird nicht "
                      "automatisch installiert. Bitte das Update von der Release-Seite laden.")


def _give_up(e: BaseException) -> bool:
    """Fehler, bei denen ein neuer Versuch nichts bringt (Datei fehlt, Datenträger voll, ...)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code < 500 and e.code not in (408, 429)
    if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
        return True
    return isinstance(e, OSError) and (e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112))


def download(asset: Asset, dest: Path, sha256: str, progress: Progress | None = None,
             cancelled: Callable[[], bool] = lambda: False, timeout: float = 30.0, wait: float = 2.0) -> Path:
    """Lädt ``asset`` nach ``dest`` und prüft die Prüfsumme. Reißt die Verbindung ab, wird an
    derselben Stelle weitergeladen (``wait`` = Pause vor dem zweiten Versuch, danach länger)."""
    h = hashlib.sha256()
    done = total = fails = 0
    try:
        with open(dest, "wb") as f:
            while True:
                before = done
                try:
                    with (_open(asset.url, timeout, done) if done else _open(asset.url, timeout)) as resp:
                        if done and getattr(resp, "status", 200) != 206:    # Server kann nicht fortsetzen
                            h, done = hashlib.sha256(), 0
                        f.seek(done)
                        f.truncate()
                        length = int(resp.headers.get("Content-Length") or 0)
                        total = done + length if length else asset.size
                        while True:
                            if cancelled():
                                raise Cancelled("Abgebrochen.")
                            chunk = resp.read(CHUNK)
                            if not chunk:
                                break
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                    if not length or done >= total:
                        break
                    raise ConnectionError("Verbindung abgerissen")      # Ende vor dem Dateiende
                except (OSError, http.client.HTTPException) as e:
                    fails = 1 if done > before else fails + 1           # es ging voran: neu zählen
                    if _give_up(e) or fails >= (DOWNLOAD_TRIES if done else 2):
                        raise
                    log.info("Download bei %d Bytes unterbrochen (%s), neuer Versuch", done, e)
                    end = time.monotonic() + wait * fails
                    while time.monotonic() < end:
                        if cancelled():
                            raise Cancelled("Abgebrochen.") from None
                        time.sleep(0.1)
    except UpdateError:
        dest.unlink(missing_ok=True)
        raise
    except (OSError, http.client.HTTPException) as e:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"Download fehlgeschlagen: {explain_error(e)}") from e
    if h.hexdigest() != sha256.lower():
        dest.unlink(missing_ok=True)
        raise UpdateError("Die heruntergeladene Datei ist beschädigt (Prüfsumme stimmt nicht). "
                          "Bitte später noch einmal versuchen.")
    return dest


def extract_zip(archive: Path, target: Path, cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Sicher auspacken (keine Pfade außerhalb von ``target``). Liefert den Ordner mit der exe."""
    root = target.resolve()
    try:
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                dest = (root / m.filename).resolve()
                if dest != root and root not in dest.parents:
                    raise UpdateError(f"Ungültiger Pfad im Archiv: {m.filename}")
            for m in z.infolist():
                if cancelled():
                    raise Cancelled("Abgebrochen.")
                z.extract(m, root)
    except zipfile.BadZipFile as e:
        raise UpdateError(f"ZIP-Datei ist beschädigt: {e}") from e
    except OSError as e:
        raise UpdateError(f"Update konnte nicht ausgepackt werden: {explain_error(e)}") from e
    hits = sorted(root.rglob(EXE_NAME), key=lambda p: len(p.parts))
    if not hits:
        raise UpdateError(f"{EXE_NAME} fehlt im Update-Archiv.")
    return hits[0].parent


def prepare(info: UpdateInfo, kind: str | None = None, directory: Path | None = None,
            progress: Progress | None = None, cancelled: Callable[[], bool] = lambda: False) -> Prepared:
    """Lädt und prüft alles, was das Update braucht. Ändert an der Installation noch nichts."""
    kind = kind or install_kind()
    directory = directory or app_dir()
    asset = info.setup if kind == "setup" else info.zip if kind == "portable" else None
    if asset is None:
        raise UpdateError("Für diese Installation gibt es keinen passenden Download.")
    _check_ready(kind, directory)
    _remove_old_work_dirs()
    sha = expected_sha256(asset, info.sums_url)
    try:
        work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX))
    except OSError as e:
        raise UpdateError(f"Kein Platz für den Download: {explain_error(e)}") from e
    staging = directory / STAGING
    try:
        _check_space(work, asset.size + 50_000_000)
        file = download(asset, work / Path(urllib.parse.urlparse(asset.url).path).name, sha,
                        progress, cancelled)
        if kind == "portable":
            # Gleich in den Programmordner auspacken: Das Skript muss dann nur noch umbenennen.
            shutil.rmtree(staging, ignore_errors=True)
            _check_space(directory, _unpacked_size(file) + 50_000_000)
            payload = extract_zip(file, staging, cancelled)
            file.unlink(missing_ok=True)
        else:
            payload = file
        if cancelled():         # Abbrechen kam erst nach dem letzten Datenblock
            raise Cancelled("Abgebrochen.")
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        if kind == "portable":
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return Prepared(kind, info.version, directory, payload, work)


def _unpacked_size(archive: Path) -> int:
    try:
        with zipfile.ZipFile(archive) as z:
            return sum(m.file_size for m in z.infolist())
    except (OSError, zipfile.BadZipFile):
        return 0                # meldet gleich extract_zip


def _remove_old_work_dirs(max_age: float = 3600.0) -> None:
    """Reste früherer Updates (App beim Download beendet) aus dem Temp-Ordner räumen."""
    try:
        for d in Path(tempfile.gettempdir()).glob(WORK_PREFIX + "*"):
            if time.time() - d.stat().st_mtime > max_age:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def discard(p: Prepared) -> None:
    """Geladenes Update doch nicht installieren: Dateien wieder löschen."""
    shutil.rmtree(p.work_dir, ignore_errors=True)
    if p.kind == "portable":
        shutil.rmtree(p.app_dir / STAGING, ignore_errors=True)


# ------------------------------------------------------------------ Installieren
def _ps(s: str | Path) -> str:
    """PowerShell-String in einfachen Anführungszeichen (keine Auswertung von $ usw.)."""
    return "'" + str(s).replace("'", "''") + "'"


def helper_script(p: Prepared, pid: int, log_file: Path, wait_s: int = 180) -> str:
    exe = p.app_dir / EXE_NAME
    lines = [
        "$ErrorActionPreference = 'Stop'",
        f"$log = {_ps(log_file)}",
        "function L($m) { Add-Content -LiteralPath $log -Value ((Get-Date -Format s) + ' ' + $m) "
        "-Encoding UTF8 -ErrorAction SilentlyContinue }",
        f"$exe = {_ps(exe)}",
        f"L 'Update auf {p.version} ({p.kind}) startet, warte auf Ende der App (PID {pid})'",
        f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue",
        # App läuft noch: nichts anfassen und keine zweite App starten
        f"if ($p -and -not $p.WaitForExit({wait_s * 1000})) {{ L 'Fehler: Die App wurde nicht beendet, "
        "Update abgebrochen'; exit 1 }",
        "Start-Sleep -Milliseconds 500",
        "$ok = $false",
        "try {",
    ]
    if p.kind == "setup":
        setup_log = p.work_dir / "setup.log"
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CLOSEAPPLICATIONS",
                f'/LOG="{setup_log}"']
        arglist = ",".join(_ps(a) for a in args)
        lines += [
            # Installation liegt in C:\Program Files: Windows fragt nach Administratorrechten (UAC).
            "  try {",
            f"    $r = Start-Process -FilePath {_ps(p.payload)} -ArgumentList {arglist} -Verb RunAs -Wait -PassThru",
            "  } catch { throw ('Administratorrechte nicht erteilt oder Setup nicht startbar: ' + "
            "$_.Exception.Message) }",
            "  L ('Setup beendet mit Code ' + $r.ExitCode)",
            "  if ($r.ExitCode -eq 0) { $ok = $true }",
            f"  else {{ Get-Content -LiteralPath {_ps(setup_log)} -Tail 30 -ErrorAction SilentlyContinue "
            "| ForEach-Object { L ('  ' + $_) } }",
            # Setup kann den Ort geändert haben (Umzug aus "Program Files" in den Benutzerordner)
            f"  foreach ($key in @({','.join(_ps(k) for k in UNINSTALL_KEYS)})) {{",
            "    $k = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue",
            "    if ($k -and $k.InstallLocation) { $n = Join-Path $k.InstallLocation '" + EXE_NAME + "'; "
            "if (Test-Path -LiteralPath $n) { $exe = $n; break } }",
            "  }",
        ]
    else:
        lines += [
            # Alt gegen neu nur umbenennen (.NET statt Move-Item: keine Platzhalter bei [ ] im Pfad).
            # (Name nicht "Mv": Das ist ein Alias für Move-Item und hätte Vorrang.)
            # Klappt ein Teil nicht (Datei noch benutzt), kommt alles zurück: nie halb alt, halb neu.
            f"  $app = {_ps(p.app_dir)}; $src = {_ps(p.payload)}; $alt = Join-Path $app '.update-alt'",
            "  function Umbenennen($a, $b) { if ([IO.Directory]::Exists($a)) { [IO.Directory]::Move($a, $b) } "
            "else { [IO.File]::Move($a, $b) } }",
            "  function Zurueck($a, $b) { for ($k = 1; $k -le 20; $k++) { try { Umbenennen $a $b; return } "
            "catch { $m = $_.Exception.Message; Start-Sleep -Milliseconds 500 } }; L ('Zurueck fehlgeschlagen: ' + $m) }",
            "  if (Test-Path -LiteralPath $alt) { Remove-Item -LiteralPath $alt -Recurse -Force "
            "-ErrorAction SilentlyContinue }",
            f"  if (Test-Path -LiteralPath $alt) {{ $alt = $alt + '-{pid}' }}",
            "  [void][IO.Directory]::CreateDirectory($alt)",
            "  $names = @(Get-ChildItem -LiteralPath $src -Force | Sort-Object PSIsContainer -Descending | "
            "ForEach-Object { $_.Name })",
            "  for ($i = 1; $i -le 20 -and -not $ok; $i++) {",
            "    $old = @(); $new = @()",
            "    try {",
            "      foreach ($n in $names) {",
            "        $t = Join-Path $app $n",
            "        if (Test-Path -LiteralPath $t) { Umbenennen $t (Join-Path $alt $n); $old += $n }",
            "        Umbenennen (Join-Path $src $n) $t; $new += $n",
            "      }",
            "      $ok = $true; L 'Dateien ersetzt'",
            "    } catch {",
            "      L ('Versuch ' + $i + ': ' + $_.Exception.Message)",
            "      foreach ($n in $new) { Zurueck (Join-Path $app $n) (Join-Path $src $n) }",
            "      foreach ($n in $old) { Zurueck (Join-Path $alt $n) (Join-Path $app $n) }",
            "      Start-Sleep -Seconds 1",
            "    }",
            "  }",
            "  if (-not $ok) { L 'Fehler: Programmdateien sind noch in Benutzung, bisherige Version bleibt' }",
            "  Remove-Item -LiteralPath $alt -Recurse -Force -ErrorAction SilentlyContinue",
            f"  Remove-Item -LiteralPath {_ps(p.app_dir / STAGING)} -Recurse -Force -ErrorAction SilentlyContinue",
        ]
    lines += [
        "} catch { L ('Fehler: ' + $_.Exception.Message) }",
        "try { $si = New-Object Diagnostics.ProcessStartInfo $exe; $si.UseShellExecute = $true; "
        "$si.WorkingDirectory = [IO.Path]::GetDirectoryName($exe); [void][Diagnostics.Process]::Start($si); "
        "L ('App neu gestartet: ' + $exe) }",
        "catch { L ('App-Start fehlgeschlagen: ' + $_.Exception.Message) }",
        f"Start-Sleep -Seconds 3; Remove-Item -LiteralPath {_ps(p.work_dir)} -Recurse -Force "
        "-ErrorAction SilentlyContinue",
        "if ($ok) { exit 0 } else { exit 1 }",
    ]
    return "\r\n".join(lines) + "\r\n"


def encode_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _clean_env() -> dict[str, str]:
    """Umgebung ohne die Einträge des PyInstaller-Starters: Die neu gestartete App soll nicht
    die Pfade der alten Version erben."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI_", "_MEIPASS"))}
    base = getattr(sys, "_MEIPASS", None)
    if base:
        for k in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            if base.lower() in env.get(k, "").lower():
                env.pop(k)
        env["PATH"] = os.pathsep.join(d for d in env.get("PATH", "").split(os.pathsep)
                                      if not d.lower().startswith(base.lower()))
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _set_dll_directory(path: str | None) -> None:
    """Kindprozesse erben den DLL-Suchpfad der gepackten App. PowerShell würde sonst DLLs aus
    dem Programmordner laden und genau die Dateien sperren, die es ersetzen soll."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(ctypes.c_wchar_p(path))


def launch(p: Prepared, pid: int | None = None, popen=subprocess.Popen) -> Path:
    """Startet das Hilfsskript (die App muss sich danach selbst beenden). Liefert den Log-Pfad."""
    log_file = _state_dir() / UPDATE_LOG
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.unlink(missing_ok=True)
    except OSError:
        pass
    _check_ready(p.kind, p.app_dir)
    script = helper_script(p, pid or os.getpid(), log_file)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    # Arbeitsordner nicht im Ordner des Downloads, sonst lässt der sich am Ende nicht löschen
    _set_dll_directory(None)
    try:
        popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-WindowStyle", "Hidden", "-EncodedCommand", encode_command(script)],
              creationflags=flags, close_fds=True, cwd=tempfile.gettempdir(), env=_clean_env(),
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        _set_dll_directory(getattr(sys, "_MEIPASS", None))
    set_setting(PENDING_KEY, {"version": p.version, "from": __version__, "time": time.time()})
    log.info("Update auf %s gestartet (%s, %s)", p.version, p.kind, p.app_dir)
    return log_file


def hold_mutex():
    """Benannter Mutex, solange die App läuft (Installer erkennt so eine laufende App)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    except Exception:  # noqa: BLE001
        return None


def pending_result(current: str = __version__) -> tuple[str, str] | None:
    """Nach einem Update einmalig: ("ok", Version) oder ("failed", Log-Auszug). Sonst None."""
    pend = get_setting(PENDING_KEY)
    if not pend:
        return None
    set_setting(PENDING_KEY, None)
    target = str(pend.get("version", "")) if isinstance(pend, dict) else ""
    if not target:
        return None
    if not is_newer(target, current):
        return ("ok", current)
    try:
        text = (_state_dir() / UPDATE_LOG).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        text = ""
    return ("failed", "\n".join(text.splitlines()[-15:]))
