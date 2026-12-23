"""Update-Weg unter schlechten Bedingungen: abgerissene Downloads, kein Netz, volle Platte,
laufende App, gesperrte Dateien, beschädigte Einstellungen."""
import errno
import hashlib
import os
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from cs2clipper.core import selfupdate as U, state
from cs2clipper.core.updates import Asset, UpdateInfo, explain_error

DATA = os.urandom(3_000_000)
SHA = hashlib.sha256(DATA).hexdigest()
windows = pytest.mark.skipif(sys.platform != "win32", reason="echtes PowerShell nur unter Windows")


class Server:
    """Kleiner HTTP-Server, der die Verbindung nach ``cuts`` Bytes abreißen lässt."""

    def __init__(self, cuts=(), ranges=True, status=200):
        self.cuts, self.ranges, self.status, self.requests = list(cuts), ranges, status, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                rng = self.headers.get("Range")
                outer.requests.append(rng)
                if outer.status != 200:
                    self.send_error(outer.status)
                    return
                start = int(rng[6:-1]) if rng and outer.ranges else 0
                body = DATA[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:outer.cuts.pop(0)] if outer.cuts else body)

            def log_message(self, *a):
                pass
        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/u.zip"


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(U, "_check_url", lambda url: None)
    made = []

    def make(**kw):
        made.append(Server(**kw))
        return made[-1]
    yield make
    for s in made:
        s.httpd.shutdown()
        s.httpd.server_close()


def get(s, tmp_path, **kw):
    return U.download(Asset("u.zip", s.url, SHA, len(DATA)), tmp_path / "u.zip", SHA, wait=0.01, **kw)


def test_download_resumes_after_dropped_connection(server, tmp_path):
    s = server(cuts=[1_000_000, 700_000])
    seen = []
    assert get(s, tmp_path, progress=lambda a, b: seen.append((a, b))).read_bytes() == DATA
    assert len(s.requests) == 3 and s.requests[0] is None and s.requests[1].startswith("bytes=")
    assert seen == sorted(seen) and seen[-1] == (len(DATA), len(DATA))


def test_download_restarts_if_server_cannot_resume(server, tmp_path):
    s = server(cuts=[1_000_000], ranges=False)
    assert get(s, tmp_path).read_bytes() == DATA


def test_download_gives_up_with_clear_message(server, tmp_path):
    s = server(cuts=[600_000] + [0] * 20)
    with pytest.raises(U.UpdateError, match="Verbindung ist abgerissen"):
        get(s, tmp_path)
    assert len(s.requests) < 10 and not (tmp_path / "u.zip").exists()


def test_missing_file_is_not_retried(server, tmp_path):
    s = server(status=404)
    with pytest.raises(U.UpdateError, match="Fehler 404"):
        get(s, tmp_path)
    assert len(s.requests) == 1


def test_cancel_while_waiting_for_retry(server, tmp_path):
    s = server(cuts=[600_000] + [0] * 20)
    calls = []

    def cancelled():
        calls.append(1)
        return len(s.requests) >= 2
    with pytest.raises(U.Cancelled):
        get(s, tmp_path, cancelled=cancelled)
    assert not (tmp_path / "u.zip").exists()


@pytest.mark.parametrize("err,text", [
    (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "Keine Internetverbindung"),
    (urllib.error.URLError(TimeoutError("timed out")), "Zeitüberschreitung"),
    (urllib.error.HTTPError("u", 403, "rate limit exceeded", None, None), "keine weiteren Anfragen"),
    (urllib.error.HTTPError("u", 502, "Bad Gateway", None, None), "gestört"),
    (ConnectionResetError(10054, "reset"), "abgerissen"),
    (OSError(errno.ENOSPC, "No space left"), "voll"),
])
def test_errors_are_explained_in_german(err, text):
    assert text in explain_error(err)


# ------------------------------------------------------------------ Vorbereiten
def _zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return path.read_bytes()


@pytest.fixture
def portable(tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    data = _zip(tmp_path / "src.zip", {"X/" + U.EXE_NAME: b"neu", "X/_internal/a.dll": b"neu"})
    asset = Asset("u.zip", "https://github.com/x/u.zip", hashlib.sha256(data).hexdigest(), len(data))
    info = UpdateInfo("9.9.9", asset.url, "https://page", zip=asset)

    def fake(a, dest, sha, progress=None, cancelled=None, **kw):
        dest.write_bytes(data)
        return dest
    monkeypatch.setattr(U, "download", fake)
    monkeypatch.setattr(U.tempfile, "tempdir", str(tmp_path))
    return app, info


def _leftovers(tmp_path, app):
    return list(tmp_path.glob(U.WORK_PREFIX + "*")) + list(app.glob(".update*"))


def test_portable_is_unpacked_next_to_the_app(portable, tmp_path):
    app, info = portable
    p = U.prepare(info, "portable", app)
    assert p.payload.parent == app / U.STAGING and (p.payload / U.EXE_NAME).read_bytes() == b"neu"
    U.discard(p)
    assert not _leftovers(tmp_path, app)


def test_cancel_during_unpacking_cleans_up(portable, tmp_path):
    app, info = portable
    with pytest.raises(U.Cancelled):
        U.prepare(info, "portable", app, cancelled=lambda: True)
    assert not _leftovers(tmp_path, app)


def test_problems_are_reported_before_download(portable, tmp_path, monkeypatch):
    app, info = portable
    monkeypatch.setattr(U, "download", lambda *a, **k: pytest.fail("darf nicht laden"))
    with monkeypatch.context() as m:
        m.setattr(U, "is_writable", lambda d: False)
        with pytest.raises(U.UpdateError, match="Schreibrechte"):
            U.prepare(info, "portable", app)
    with monkeypatch.context() as m:
        m.setattr(U, "other_instances", lambda: 1)
        with pytest.raises(U.UpdateError, match="weiteren Fenster"):
            U.prepare(info, "portable", app)
    with monkeypatch.context() as m:
        m.setattr(U.shutil, "disk_usage", lambda d: type("D", (), {"free": 1000})())
        with pytest.raises(U.UpdateError, match="Speicherplatz"):
            U.prepare(info, "portable", app)
    assert not _leftovers(tmp_path, app)


def test_old_work_dirs_are_removed(portable, tmp_path):
    app, info = portable
    old, fresh = tmp_path / (U.WORK_PREFIX + "alt"), tmp_path / (U.WORK_PREFIX + "neu")
    old.mkdir(), fresh.mkdir()
    os.utime(old, (1, 1))
    U.prepare(info, "portable", app)
    assert not old.exists() and fresh.exists()


def test_other_instances_counts_only_foreign_windows(monkeypatch):
    exe = U.EXE_NAME.encode()
    out = b'"%s","%d","Console","1","9 K"\r\n"%s","4711","Console","1","9 K"\r\n' % (exe, os.getpid(), exe)
    monkeypatch.setattr(U.sys, "platform", "win32")
    monkeypatch.setattr(U.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    result = lambda o: lambda *a, **k: type("R", (), {"stdout": o})()   # noqa: E731
    assert U.other_instances(run=result(out)) == 1
    assert U.other_instances(run=result(b"INFO: Es werden keine Aufgaben ausgefuehrt.\r\n")) == 0


def test_restarted_app_does_not_inherit_bundle_environment(monkeypatch):
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "x")
    env = U._clean_env()
    assert "_PYI_APPLICATION_HOME_DIR" not in env and env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


# ------------------------------------------------------------------ Einstellungen
def _settings_path() -> Path:
    return state.state_dir() / state.SETTINGS_FILE


def test_unreadable_settings_are_not_overwritten(monkeypatch):
    state.set_setting("a", 1)
    before = _settings_path().read_bytes()
    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError(13, "gesperrt")))
        state.set_setting("b", 2)
        assert state.get_setting("a", "ersatz") == "ersatz"
    assert _settings_path().read_bytes() == before


def test_damaged_settings_are_kept_as_copy():
    p = _settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'{"a": 1, "b"')
    state.set_setting("c", 3)
    assert state.get_setting("c") == 3
    assert p.with_name(p.name + ".kaputt").read_bytes() == b'{"a": 1, "b"'


def test_settings_from_parallel_threads_all_survive():
    ts = [threading.Thread(target=state.set_setting, args=(f"k{i}", i)) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert [state.get_setting(f"k{i}") for i in range(20)] == list(range(20))


# ------------------------------------------------------------------ Hilfsskript in echtem PowerShell
def _run_helper(p, pid, tmp_path, wait_s=180):
    log_file = tmp_path / "update.log"
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", U.encode_command(U.helper_script(p, pid, log_file, wait_s))],
                       capture_output=True, timeout=120)
    return r.returncode, log_file.read_text(encoding="utf-8-sig")


@pytest.fixture
def swap(tmp_path):
    app = tmp_path / "Max's [CS2] $x Ä"
    new = app / U.STAGING / "X"
    for d, text in ((app, "alt"), (new, "neu")):
        (d / "_internal").mkdir(parents=True)
        (d / U.EXE_NAME).write_text(text)
        (d / "_internal" / "a.dll").write_text(text)
    (app / "_internal" / "veraltet.dll").write_text("alt")
    (app / "mein_clip.mp4").write_text("bleibt")
    work = tmp_path / "arbeit"
    work.mkdir()
    return U.Prepared("portable", "9.9.9", app, new, work)


@windows
def test_swap_replaces_everything_and_keeps_user_files(swap, tmp_path):
    code, log = _run_helper(swap, 999999, tmp_path)
    app = swap.app_dir
    assert code == 0, log
    assert (app / U.EXE_NAME).read_text() == "neu" and (app / "_internal" / "a.dll").read_text() == "neu"
    assert not (app / "_internal" / "veraltet.dll").exists() and (app / "mein_clip.mp4").exists()
    assert not list(app.glob(".update*")) and not swap.work_dir.exists(), log


@windows
def test_locked_file_leaves_old_version_complete(swap, tmp_path):
    app = swap.app_dir
    with open(app / "_internal" / "a.dll"):
        code, log = _run_helper(swap, 999999, tmp_path)
    assert code == 1 and "in Benutzung" in log
    assert (app / U.EXE_NAME).read_text() == "alt" and (app / "_internal" / "a.dll").read_text() == "alt"
    assert (app / "_internal" / "veraltet.dll").exists() and not list(app.glob(".update*")), log


@windows
def test_app_that_stays_open_is_left_alone(swap, tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        code, log = _run_helper(swap, proc.pid, tmp_path, wait_s=2)
    finally:
        proc.kill()
    assert code == 1 and "nicht beendet" in log and "neu gestartet" not in log
    assert (swap.app_dir / U.EXE_NAME).read_text() == "alt"
