import urllib.error

import pytest

from cs2clipper.core import updates


def rel(tag, draft=False, assets=("CS2Clipper-{v}-win64.zip", "CS2Clipper-Setup-{v}.exe")):
    v = tag.lstrip("v")
    return {"tag_name": tag, "draft": draft, "prerelease": True, "body": f"Notizen {v}",
            "html_url": f"https://github.com/x/releases/tag/{tag}",
            "assets": [{"name": a.format(v=v), "browser_download_url": "https://dl/" + a.format(v=v)} for a in assets]}


@pytest.mark.parametrize("a,b,newer", [
    ("v0.2.0", "0.1.0", True), ("0.1.0", "0.1.0", False), ("v0.1", "0.1.0", False),
    ("v0.10.0", "0.9.9", True), ("v1.0.0", "0.99", True), ("kaputt", "0.1.0", False), ("0.0.9", "0.1.0", False)])
def test_is_newer(a, b, newer):
    assert updates.is_newer(a, b) is newer


def test_newest_picks_highest_prerelease_and_setup_link():
    info = updates.newest([rel("v0.1.0"), rel("v0.3.0", draft=True), rel("v0.2.1"), rel("v0.2.0"), {"x": 1}, "müll"],
                          "0.1.0")
    assert info.version == "0.2.1"
    assert info.url == "https://dl/CS2Clipper-Setup-0.2.1.exe"
    assert info.notes == "Notizen 0.2.1"


def test_newest_none_when_current_and_fallback_to_page():
    assert updates.newest([rel("v0.1.0")], "0.1.0") is None
    assert updates.newest({"message": "rate limit"}, "0.1.0") is None
    info = updates.newest([rel("v0.2.0", assets=("nur.zip",))], "0.1.0")
    assert info.url == info.page == "https://github.com/x/releases/tag/v0.2.0"


def test_check_never_raises_without_network(monkeypatch, caplog):
    def boom(*a, **k):
        raise urllib.error.URLError("kein Netz")
    caplog.set_level("INFO", logger="cs2clipper")
    monkeypatch.setattr(updates.urllib.request, "urlopen", boom)
    assert updates.check("0.1.0") is None
    assert "kein Netz" in caplog.text
    with pytest.raises(urllib.error.URLError):
        updates.check("0.1.0", raise_errors=True)


def test_check_with_fake_response(monkeypatch):
    monkeypatch.setattr(updates, "fetch_releases", lambda timeout: [rel("v9.0.0")])
    assert updates.check("0.1.0").version == "9.0.0"
