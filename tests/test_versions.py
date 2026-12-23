"""Stimmen die Versionsangaben überein? Sonst böte sich die App nach jedem Update selbst wieder an."""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _version(package: str) -> str:
    return re.search(r'^__version__ = "(.+)"', (ROOT / package / "__init__.py").read_text(encoding="utf-8"), re.M)[1]


def test_clipper_version_matches_pyproject():
    assert _version("cs2clipper") == tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_current_versions_have_a_changelog_section():
    for package, log in (("cs2clipper", "CHANGELOG.md"), ("discowars", "discowars/CHANGELOG.md")):
        assert re.search(rf"^## {re.escape(_version(package))}\s*$", (ROOT / log).read_text(encoding="utf-8"), re.M)
