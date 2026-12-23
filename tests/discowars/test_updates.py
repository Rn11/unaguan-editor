import hashlib
import zipfile

import pytest

from discowars import __version__
from discowars import updates as U


def _rel(tag, assets=(), draft=False):
    return {"tag_name": tag, "draft": draft, "html_url": f"https://github.com/Rn11/unaguan-editor/releases/tag/{tag}",
            "body": "Neu", "assets": [{"name": n, "browser_download_url": f"https://github.com/x/{n}",
                                       "digest": "sha256:" + "a" * 64, "size": 10} for n in assets]}


def test_only_discowars_tags_count():
    rels = [_rel("v9.9.9", ["CS2Clipper-Setup-9.9.9.exe"]),
            _rel("discowars-v0.3.0", ["DiscoWars-Setup-0.3.0.exe", "DiscoWars-0.3.0-win64.zip", "SHA256SUMS.txt"]),
            _rel("discowars-v0.4.0", ["DiscoWars-Setup-0.4.0.exe"], draft=True),
            _rel("discowars-v0.2.5")]
    info = U.newest(rels, "0.2.0")
    assert info.version == "0.3.0"
    assert info.setup.name == "DiscoWars-Setup-0.3.0.exe" and info.zip.name.endswith(".zip")
    assert info.sums_url.endswith("SHA256SUMS.txt")
    assert U.newest(rels, "0.3.0") is None
    assert U.newest([_rel("v9.9.9")], "0.0.1") is None


def test_check_never_raises_without_network(monkeypatch):
    def boom(timeout=6.0):
        raise OSError("kein Netz")
    monkeypatch.setattr(U, "fetch_releases", boom)
    assert U.check("0.1.0") is None
    with pytest.raises(OSError):
        U.check("0.1.0", raise_errors=True)


def test_settings_and_env(monkeypatch):
    assert U.check_enabled() is False                     # conftest: DISCOWARS_NO_UPDATE_CHECK=1
    monkeypatch.delenv("DISCOWARS_NO_UPDATE_CHECK")
    assert U.check_enabled() is True
    U.set_check_enabled(False)
    assert U.check_enabled() is False and U.get_setting(U.SETTING_KEY) is False
    U.set_setting(U.SETTING_KEY, None)
    assert U.check_enabled() is True


def test_helper_script_targets_discowars(tmp_path):
    p = U.Prepared("setup", "0.3.0", tmp_path, tmp_path / "DiscoWars-Setup-0.3.0.exe", tmp_path / "w")
    s = U.helper_script(p, 1234, tmp_path / "update.log")
    assert "DiscoWars.exe" in s and "CS2Clipper" not in s
    assert "B3D5F0A2-6E41-4B7C-9A2E-8D1C5F7E3A64" in s and "-Verb RunAs" in s
    q = U.Prepared("portable", "0.3.0", tmp_path, tmp_path / "neu", tmp_path / "w")
    assert "[IO.Directory]::Move" in U.helper_script(q, 1, tmp_path / "update.log")


def test_installer_has_matching_ids():
    from pathlib import Path
    iss = (Path(__file__).parents[2] / "packaging" / "discowars-installer.iss").read_text(encoding="utf-8")
    assert U.APP_ID.strip("{}") in iss and f"AppMutex={U.MUTEX_NAME}" in iss


def test_download_and_extract_checks(tmp_path, monkeypatch):
    z = tmp_path / "u.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("DiscoWars/DiscoWars.exe", b"exe")
    data = z.read_bytes()

    class Resp:
        headers = {"Content-Length": str(len(data))}

        def __init__(self):
            self.buf = data

        def read(self, n):
            out, self.buf = self.buf[:n], self.buf[n:]
            return out

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(U, "_open", lambda url, timeout: Resp())
    a = U.Asset("u.zip", "https://github.com/x/u.zip")
    got = U.download(a, tmp_path / "d.zip", hashlib.sha256(data).hexdigest())
    assert U.extract_zip(got, tmp_path / "neu").name == "DiscoWars"
    with pytest.raises(U.UpdateError, match="beschädigt"):
        U.download(a, tmp_path / "e.zip", "0" * 64)
    with pytest.raises(U.UpdateError, match="Download-Adresse"):
        U._check_url("https://example.com/x.exe")


def test_pending_result(tmp_path):
    U.set_setting(U.PENDING_KEY, {"version": "99.0.0"})
    status, _ = U.pending_result(__version__)
    assert status == "failed" and U.pending_result(__version__) is None
    U.set_setting(U.PENDING_KEY, {"version": __version__})
    assert U.pending_result(__version__) == ("ok", __version__)
