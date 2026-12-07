import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "release_notes", Path(__file__).resolve().parent.parent / "scripts" / "release_notes.py")
rn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rn)

TEXT = "# X\n\n## 0.2.0\n\nNeu A\n\n## 0.1.0\n\nAlt B\n"


def test_section():
    assert rn.changelog_section("0.2.0", TEXT) == "Neu A"
    assert rn.changelog_section("0.1.0", TEXT) == "Alt B"
    assert rn.changelog_section("0.3.0", TEXT) is None


def test_versions():
    assert rn.versions(TEXT) == ["0.2.0", "0.1.0"]


def test_real_changelog_has_all_released_versions():
    text = (Path(rn.ROOT) / "CHANGELOG.md").read_text(encoding="utf-8")
    for v in ("0.0.1", "0.0.2", "0.1.0"):
        assert rn.changelog_section(v, text)
    notes = rn.notes("0.1.0")
    assert "Drag & Drop" in notes and "CS2Clipper-Setup-0.1.0.exe" in notes
