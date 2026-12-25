"""Pakettest: echte ZIP und echtes Setup unter Windows installieren, starten, aktualisieren.

Läuft nur in CI (Job „pakettest“), denn er installiert nach C:\\Program Files. Umgebung:
``PAKETTEST_APP`` (clipper|discowars), ``PAKETTEST_DIR`` (neue ZIP + Setup), ``PAKETTEST_VERSION``,
``PAKETTEST_ALT_APP`` (Ordner der Test-exe aus start_*.py), ``PAKETTEST_ALTE_SETUPS`` (frühere Releases).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

if sys.platform != "win32" or not os.environ.get("PAKETTEST_DIR"):
    pytest.skip("nur im CI-Job „pakettest“", allow_module_level=True)

import ctypes  # noqa: E402
import winreg  # noqa: E402
from ctypes import wintypes  # noqa: E402

CLIPPER = os.environ["PAKETTEST_APP"] == "clipper"
if CLIPPER:
    EXE, NAME = "CS2Clipper.exe", "CS2 Clipper"
    STATE_VAR, SETTINGS, OFF_VAR = "CS2CLIPPER_STATE_DIR", "settings.json", "CS2CLIPPER_NO_UPDATE_CHECK"
    APP_ID = "{6C1E2F3A-8E2B-4C55-9B0D-2F4C1A7D5E91}"
else:
    EXE, NAME = "DiscoWars.exe", "DiscoWars Overlay-Editor"
    STATE_VAR, SETTINGS, OFF_VAR = "DISCOWARS_STATE_DIR", "einstellungen.json", "DISCOWARS_NO_UPDATE_CHECK"
    APP_ID = "{B3D5F0A2-6E41-4B7C-9A2E-8D1C5F7E3A64}"
NEW = Path(os.environ["PAKETTEST_DIR"]).resolve()
os.environ["PAKETTEST_DIR"] = str(NEW)       # die App startet in einem anderen Ordner
ZIP = next(NEW.glob("*.zip"))
SETUP = next(NEW.glob("*Setup*.exe"))
OLD_APP = Path(os.environ["PAKETTEST_ALT_APP"]).resolve()
OLD_SETUPS = sorted(Path(os.environ["PAKETTEST_ALTE_SETUPS"]).resolve().glob("*.exe"))
INSTALLED = Path(os.environ["ProgramFiles"]) / NAME
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def new_exe_digest():
    with zipfile.ZipFile(ZIP) as z:
        name = next(n for n in z.namelist() if n.replace("\\", "/").endswith("/" + EXE))
        return hashlib.sha256(z.read(name)).hexdigest()


def pids():
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE}", "/FO", "CSV", "/NH"], capture_output=True).stdout
    return [int(line.split(b'","')[1]) for line in out.splitlines() if line.startswith(b'"')]


def dialog_text(hwnd):
    """Texte in einem einfachen Windows-Dialog, z. B. der Absturzmeldung der gepackten App."""
    texts = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(child, _):
        buf = ctypes.create_unicode_buffer(4000)
        ctypes.windll.user32.SendMessageW(wintypes.HWND(child), 0x000D, 4000, buf)      # WM_GETTEXT
        texts.append(buf.value)
        return True
    ctypes.windll.user32.EnumChildWindows(wintypes.HWND(hwnd), cb, 0)
    return " | ".join(x for x in texts if x)


def windows(pid):
    """Titel aller sichtbaren Fenster eines Prozesses. Eine Absturzmeldung lässt den Test scheitern."""
    found, crashes = [], []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        owner = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and ctypes.windll.user32.IsWindowVisible(hwnd):
            text = ctypes.create_unicode_buffer(300)
            ctypes.windll.user32.GetWindowTextW(hwnd, text, 300)
            found.append(text.value)
            if text.value.startswith("Unhandled exception"):
                crashes.append(dialog_text(hwnd))
        return True
    ctypes.windll.user32.EnumWindows(cb, 0)
    assert not crashes, f"App abgestürzt: {crashes[0]}"
    return found


def has_window(pid):
    return bool(windows(pid))


def wait_for(cond, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.5)
    pytest.fail(f"Zeit abgelaufen: {what}")


def writable(p):
    try:
        with open(p, "r+b"):
            return True
    except PermissionError:
        return False


def kill_all():
    subprocess.run(["taskkill", "/F", "/IM", EXE], capture_output=True)


def close_nicely(seconds=30):
    """Fenster schließen wie der Nutzer (WM_CLOSE), nicht abschießen."""
    out = subprocess.run(["taskkill", "/IM", EXE], capture_output=True)
    try:
        wait_for(lambda: not pids(), seconds, "App beendet sich nach dem Schließen nicht")
    finally:
        if pids():
            print("taskkill:", out.returncode, out.stdout, out.stderr)
            print("Fenster:", {p: windows(p) for p in pids()})
            for p in Path(os.environ[STATE_VAR]).glob("*.log"):
                print(p.name, p.read_text(encoding="utf-8", errors="replace")[-1500:])


def run_setup(setup, *extra):
    log = Path(os.environ["RUNNER_TEMP"]) / "setup.log"
    log.unlink(missing_ok=True)
    code = subprocess.run([str(setup), *SILENT, f"/LOG={log}", *extra], timeout=400).returncode
    text = log.read_text(encoding="utf-8-sig", errors="replace") if log.exists() else ""
    print(f"{setup.name} -> {code}\n" + "\n".join(text.splitlines()[-25:]))
    return code


def installations():
    found = []
    for hive, name in ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU")):
        try:
            with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1") as k:
                found.append((name, winreg.QueryValueEx(k, "InstallLocation")[0].rstrip("\\")))
        except OSError:
            pass
    return found


def selftest(folder):
    return subprocess.run([str(folder / EXE), "--selftest"], timeout=180).returncode


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setenv(STATE_VAR, str(tmp_path / "zustand"))
    monkeypatch.delenv(OFF_VAR, raising=False)
    yield
    kill_all()
    for _, folder in installations():
        subprocess.run([str(Path(folder) / "unins000.exe"), *SILENT[:3]], timeout=180)
        wait_for(lambda f=folder: not Path(f, "unins000.exe").exists(), 60, "Deinstallation")
        shutil.rmtree(folder, ignore_errors=True)       # was die Tests selbst dort abgelegt haben


def settings(tmp_path):
    try:
        return json.loads((tmp_path / "zustand" / SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_update(folder, tmp_path):
    """Startet die alte App; sie aktualisiert sich selbst. Wartet, bis die neue läuft."""
    state = tmp_path / "zustand"
    state.mkdir()
    (state / SETTINGS).write_text(json.dumps({"meine_einstellung": "bleibt"}), encoding="utf-8")
    subprocess.Popen([str(folder / EXE)], cwd=folder)

    def log():
        p = state / "update.log"
        return p.read_text(encoding="utf-8-sig", errors="replace") if p.exists() else ""

    def finished():
        for p in pids():
            windows(p)          # schlägt bei einer Absturzmeldung sofort fehl
        return "App neu gestartet" in log() or "fehlgeschlagen" in log()
    try:
        wait_for(finished, 120, "Update")
        wait_for(lambda: pids() and has_window(pids()[0]), 60, "neue App zeigt kein Fenster")
        # Erst die neue App löscht den Merker, und zwar nur beim normalen Start der Oberfläche
        wait_for(lambda: not settings(tmp_path).get("pending_update"), 30, "neue App hat das Update nicht erkannt")
    finally:
        print("update.log:\n" + log())
        print("Fenster:", {p: windows(p) for p in pids()})
        for p in state.glob("cs2clipper.log"):
            print(p.name, p.read_text(encoding="utf-8", errors="replace")[-1500:])
    assert "Fehler" not in log()
    assert digest(folder / EXE) == new_exe_digest()
    assert settings(tmp_path).get("meine_einstellung") == "bleibt"
    assert not (folder / "_internal" / "veraltet.txt").exists()
    assert not list(folder.glob("*.alt")) + list(folder.glob(".update-alt*")) + list(folder.glob(".update-neu"))
    close_nicely()


def test_zip_starts_shows_window_and_quits(tmp_path, monkeypatch):
    monkeypatch.setenv(OFF_VAR, "1")
    folder = tmp_path / "Max's [Clips] Ä"
    shutil.unpack_archive(ZIP, folder)
    app = next(folder.rglob(EXE)).parent
    p = subprocess.Popen([str(app / EXE)], cwd=app)
    wait_for(lambda: has_window(p.pid), 60, "kein Fenster")
    time.sleep(2)
    assert p.poll() is None
    close_nicely()
    assert p.wait(5) == 0


def test_portable_app_updates_itself(tmp_path):
    folder = tmp_path / "Max's [Clips] Ä"
    shutil.copytree(OLD_APP, folder)
    (folder / "_internal" / "veraltet.txt").write_text("alt")
    (folder / "mein_clip.mp4").write_text("bleibt")
    run_update(folder, tmp_path)
    assert (folder / "mein_clip.mp4").exists() and (folder / "ffmpeg" / "ffmpeg.exe").exists()
    assert selftest(folder) == 0


def test_installed_app_updates_itself(tmp_path):
    assert run_setup(SETUP) == 0
    shutil.rmtree(INSTALLED / "_internal")
    # Direkt nach dem Setup hält Windows die neue exe manchmal noch kurz fest (WinError 32)
    wait_for(lambda: writable(INSTALLED / EXE), 60, "frisch installierte exe bleibt gesperrt")
    shutil.copytree(OLD_APP, INSTALLED, dirs_exist_ok=True)
    (INSTALLED / "_internal" / "veraltet.txt").write_text("alt")
    run_update(INSTALLED, tmp_path)
    assert installations() == [("HKLM", str(INSTALLED))]
    assert selftest(INSTALLED) == 0


def test_setup_refuses_while_app_is_open(tmp_path, monkeypatch):
    monkeypatch.setenv(OFF_VAR, "1")
    assert run_setup(SETUP) == 0
    p = subprocess.Popen([str(INSTALLED / EXE)])
    wait_for(lambda: has_window(p.pid), 60, "kein Fenster")
    assert run_setup(SETUP) != 0
    assert p.poll() is None
    close_nicely()
    assert selftest(INSTALLED) == 0


def test_failed_setup_brings_old_version_back(tmp_path):
    assert run_setup(SETUP) == 0
    marker = INSTALLED / "_internal" / "alte_version.txt"
    marker.write_text("alt")
    with open(INSTALLED / "ffmpeg" / "ffmpeg.exe", "rb"):       # gesperrt -> Setup muss abbrechen
        assert run_setup(SETUP, "/NOCLOSEAPPLICATIONS") != 0
    assert marker.exists() and not list(INSTALLED.glob("*.alt"))
    assert selftest(INSTALLED) == 0


@pytest.mark.parametrize("old", OLD_SETUPS, ids=lambda p: p.stem)
def test_setup_over_old_release(old, tmp_path):
    assert run_setup(old) == 0
    before = Path(installations()[0][1])
    own = before / "mein_clip.mp4"
    own.write_text("bleibt")
    assert run_setup(SETUP) == 0
    assert installations() == [("HKLM", str(INSTALLED))]
    assert digest(INSTALLED / EXE) == new_exe_digest() and selftest(INSTALLED) == 0
    assert not list(INSTALLED.glob("*.alt"))
    assert own.exists(), "eigene Datei des Nutzers gelöscht"
    assert before == INSTALLED or not (before / EXE).exists()
    own.unlink()


def test_uninstall_removes_program_but_keeps_settings(tmp_path):
    assert run_setup(SETUP) == 0
    selftest(INSTALLED)
    (tmp_path / "zustand").mkdir(exist_ok=True)
    keep = tmp_path / "zustand" / SETTINGS
    keep.write_text("{}")
    subprocess.run([str(INSTALLED / "unins000.exe"), *SILENT[:3]], timeout=180)
    try:
        wait_for(lambda: not INSTALLED.exists(), 60, "Programmordner bleibt liegen")
    finally:
        print("Reste:", list(INSTALLED.rglob("*"))[:20])
    assert keep.exists() and not installations()
