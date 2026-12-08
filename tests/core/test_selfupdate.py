import base64
import hashlib
import io
import zipfile
from pathlib import Path as Path_

import pytest

from cs2clipper.core import selfupdate, state, updates

GH = "https://github.com/Rn11/unaguan-editor/releases/download/v9.9.9/"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class FakeResp(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}
        self._url = url

    def geturl(self):
        return self._url


def fake_net(monkeypatch, files: dict, redirect=None):
    def _open(url, timeout):
        selfupdate._check_url(url)
        final = redirect or url
        selfupdate._check_url(final)
        return FakeResp(files[url], final)
    monkeypatch.setattr(selfupdate, "_open", _open)


def make_zip(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def release(setup=b"SETUP", zipdata=b"ZIP", digest=True, sums=False):
    assets = [
        {"name": "CS2Clipper-Setup-9.9.9.exe", "browser_download_url": GH + "CS2Clipper-Setup-9.9.9.exe",
         "size": len(setup), "digest": f"sha256:{sha(setup)}" if digest else None},
        {"name": "CS2Clipper-9.9.9-win64.zip", "browser_download_url": GH + "CS2Clipper-9.9.9-win64.zip",
         "size": len(zipdata), "digest": f"sha256:{sha(zipdata)}" if digest else None},
    ]
    if sums:
        assets.append({"name": "SHA256SUMS.txt", "browser_download_url": GH + "SHA256SUMS.txt"})
    return {"tag_name": "v9.9.9", "html_url": "https://github.com/x/releases/tag/v9.9.9", "assets": assets}


def test_newest_reads_assets_and_digests():
    info = updates.newest([release(sums=True)], "0.1.0")
    assert info.setup.name.endswith("Setup-9.9.9.exe") and info.setup.sha256 == sha(b"SETUP")
    assert info.zip.name.endswith(".zip") and info.zip.sha256 == sha(b"ZIP")
    assert info.sums_url.endswith("SHA256SUMS.txt")
    assert info.url == info.setup.url
    bad = release()
    bad["assets"][0]["digest"] = "sha256:kaputt"
    assert updates.newest([bad], "0.1.0").setup.sha256 == ""


def test_install_kind(tmp_path):
    assert selfupdate.install_kind(tmp_path, frozen=False) == "source"
    assert selfupdate.install_kind(tmp_path, frozen=True) == "portable"
    (tmp_path / "unins000.exe").write_bytes(b"")
    assert selfupdate.install_kind(tmp_path, frozen=True) == "setup"


def test_can_self_update():
    info = updates.newest([release()], "0.1.0")
    assert selfupdate.can_self_update(info, "setup") and selfupdate.can_self_update(info, "portable")
    assert not selfupdate.can_self_update(info, "source")
    assert not selfupdate.can_self_update(None, "setup")
    info.zip = None
    assert not selfupdate.can_self_update(info, "portable")


@pytest.mark.parametrize("url", ["http://github.com/x", "https://evil.example/x", "https://github.com.evil.de/x",
                                 "file:///C:/x", "ftp://github.com/x"])
def test_only_https_github(url):
    with pytest.raises(selfupdate.UpdateError):
        selfupdate._check_url(url)


def test_redirect_to_foreign_host_rejected(monkeypatch, tmp_path):
    info = updates.newest([release()], "0.1.0")
    fake_net(monkeypatch, {info.setup.url: b"SETUP"}, redirect="https://evil.example/s.exe")
    with pytest.raises(selfupdate.UpdateError, match="Unerwartete"):
        selfupdate.download(info.setup, tmp_path / "s.exe", info.setup.sha256)


def test_download_checks_hash(monkeypatch, tmp_path):
    info = updates.newest([release()], "0.1.0")
    fake_net(monkeypatch, {info.setup.url: b"SETUP"},
             redirect="https://objects.githubusercontent.com/abc")
    seen = []
    out = selfupdate.download(info.setup, tmp_path / "s.exe", info.setup.sha256, lambda a, b: seen.append((a, b)))
    assert out.read_bytes() == b"SETUP" and seen[-1] == (5, 5)
    with pytest.raises(selfupdate.UpdateError, match="Prüfsumme"):
        selfupdate.download(info.setup, tmp_path / "t.exe", sha(b"anders"))
    assert not (tmp_path / "t.exe").exists()
    with pytest.raises(selfupdate.Cancelled):
        selfupdate.download(info.setup, tmp_path / "u.exe", info.setup.sha256, cancelled=lambda: True)


def test_checksum_from_sums_file_or_refuse(monkeypatch):
    info = updates.newest([release(digest=False, sums=True)], "0.1.0")
    fake_net(monkeypatch, {info.sums_url: f"{sha(b'ZIP')} *CS2Clipper-9.9.9-win64.zip\n".encode()})
    assert selfupdate.expected_sha256(info.zip, info.sums_url) == sha(b"ZIP")
    with pytest.raises(selfupdate.UpdateError, match="keine Prüfsumme"):
        selfupdate.expected_sha256(info.setup, info.sums_url)
    with pytest.raises(selfupdate.UpdateError, match="keine Prüfsumme"):
        selfupdate.expected_sha256(info.setup, "")


def test_extract_zip_safe(tmp_path):
    good = tmp_path / "g.zip"
    good.write_bytes(make_zip({"CS2Clipper/CS2Clipper.exe": b"x", "CS2Clipper/_internal/a.dll": b"y"}))
    d = selfupdate.extract_zip(good, tmp_path / "out")
    assert d.name == "CS2Clipper" and (d / "_internal" / "a.dll").exists()
    evil = tmp_path / "e.zip"
    evil.write_bytes(make_zip({"../../boese.txt": b"x", "CS2Clipper.exe": b"x"}))
    with pytest.raises(selfupdate.UpdateError, match="Ungültiger Pfad"):
        selfupdate.extract_zip(evil, tmp_path / "out2")
    empty = tmp_path / "n.zip"
    empty.write_bytes(make_zip({"readme.txt": b"x"}))
    with pytest.raises(selfupdate.UpdateError, match="fehlt"):
        selfupdate.extract_zip(empty, tmp_path / "out3")
    broken = tmp_path / "b.zip"
    broken.write_bytes(b"kein zip")
    with pytest.raises(selfupdate.UpdateError, match="beschädigt"):
        selfupdate.extract_zip(broken, tmp_path / "out4")


def test_prepare_portable_and_setup(monkeypatch, tmp_path):
    z = make_zip({"CS2Clipper/CS2Clipper.exe": b"neu"})
    info = updates.newest([release(zipdata=z)], "0.1.0")
    fake_net(monkeypatch, {info.zip.url: z, info.setup.url: b"SETUP"})
    p = selfupdate.prepare(info, "portable", tmp_path)
    assert p.kind == "portable" and (p.payload / "CS2Clipper.exe").read_bytes() == b"neu"
    assert not list(p.work_dir.glob("*.zip"))
    s = selfupdate.prepare(info, "setup", tmp_path)
    assert s.payload.read_bytes() == b"SETUP" and s.payload.name == "CS2Clipper-Setup-9.9.9.exe"
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.prepare(info, "source", tmp_path)


def decode(cmd):
    return base64.b64decode(cmd[cmd.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_launch_portable_writes_pending_and_script(tmp_path):
    app = tmp_path / "Max's Ordner $x"
    app.mkdir()
    p = selfupdate.Prepared("portable", "9.9.9", app, tmp_path / "neu" / "CS2Clipper", tmp_path)
    calls = []
    selfupdate.launch(p, pid=4242, popen=lambda cmd, **kw: calls.append((cmd, kw)))
    cmd, kw = calls[0]
    assert cmd[0] == "powershell.exe" and "-NoProfile" in cmd
    script = decode(cmd)
    assert "Wait-Process -Id 4242" in script and "Copy-Item" in script
    assert "'" + str(app).replace("'", "''") + "'" in script   # Anführungszeichen sicher maskiert
    assert state.get_setting(selfupdate.PENDING_KEY)["version"] == "9.9.9"


def test_launch_setup_script(tmp_path, monkeypatch):
    p = selfupdate.Prepared("setup", "9.9.9", tmp_path, tmp_path / "Setup.exe", tmp_path)
    calls = []
    selfupdate.launch(p, pid=1, popen=lambda cmd, **kw: calls.append(cmd))
    script = decode(calls[0])
    assert "/VERYSILENT" in script and "/REMOVEOLD" not in script and "InstallLocation" in script
    monkeypatch.setattr(selfupdate, "is_writable", lambda d: False)
    calls.clear()
    selfupdate.launch(p, pid=1, popen=lambda cmd, **kw: calls.append(cmd))
    assert "/REMOVEOLD" in decode(calls[0])


def test_launch_portable_readonly_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(selfupdate, "is_writable", lambda d: False)
    p = selfupdate.Prepared("portable", "9.9.9", tmp_path, tmp_path, tmp_path)
    with pytest.raises(selfupdate.UpdateError, match="Schreibrechte"):
        selfupdate.launch(p, pid=1, popen=lambda *a, **k: None)


def test_pending_result():
    assert selfupdate.pending_result("1.0.0") is None
    state.set_setting(selfupdate.PENDING_KEY, {"version": "1.0.0"})
    assert selfupdate.pending_result("1.0.0") == ("ok", "1.0.0")
    assert selfupdate.pending_result("1.0.0") is None          # nur einmal
    state.set_setting(selfupdate.PENDING_KEY, {"version": "2.0.0"})
    (state.state_dir() / selfupdate.UPDATE_LOG).write_text("Setup beendet mit Code 5\n", encoding="utf-8")
    status, detail = selfupdate.pending_result("1.0.0")
    assert status == "failed" and "Code 5" in detail


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="echtes PowerShell nur unter Windows")
def test_helper_script_runs_in_real_powershell(tmp_path):
    """Führt das Hilfsskript wirklich aus: wartet auf den Prozess, kopiert, schreibt das Log."""
    import subprocess
    import sys
    app = tmp_path / "App mit ' und $ und Ä"
    app.mkdir()
    (app / "alt.txt").write_text("bleibt")
    (app / "CS2Clipper.exe").write_text("alt")
    new = tmp_path / "neu" / "CS2Clipper"
    (new / "_internal").mkdir(parents=True)
    (new / "CS2Clipper.exe").write_text("neu")
    (new / "_internal" / "x.dll").write_text("neu")
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    p = selfupdate.Prepared("portable", "9.9.9", app, new, tmp_path / "arbeit")
    p.work_dir.mkdir()
    log_file = tmp_path / "update.log"
    script = selfupdate.helper_script(p, sleeper.pid, log_file)
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", selfupdate.encode_command(script)], capture_output=True, timeout=120)
    log = log_file.read_text(encoding="utf-8-sig")
    assert r.returncode == 0, (r.stdout, r.stderr, log)
    assert sleeper.poll() is not None                       # hat auf das Ende gewartet
    assert (app / "CS2Clipper.exe").read_text() == "neu" and (app / "_internal" / "x.dll").exists()
    assert (app / "alt.txt").exists() and "Dateien ersetzt" in log


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="echtes PowerShell nur unter Windows")
def test_helper_script_setup_failure_is_logged(tmp_path):
    import subprocess
    import sys
    p = selfupdate.Prepared("setup", "9.9.9", tmp_path, Path_(sys.executable), tmp_path / "arbeit")
    p.work_dir.mkdir()
    log_file = tmp_path / "update.log"
    script = selfupdate.helper_script(p, 999999, log_file, remove_old=True)
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", selfupdate.encode_command(script)], capture_output=True, timeout=120)
    log = log_file.read_text(encoding="utf-8-sig")
    assert r.returncode == 1 and "Setup beendet mit Code" in log, (r.stderr, log)
