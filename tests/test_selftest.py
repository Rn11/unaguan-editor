import os
from pathlib import Path

import pytest

from cs2clipper import selftest as st


def _fake_tool(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        p = directory / f"{name}.exe"
        p.write_text("")
    else:
        p = directory / name
        p.write_text(f"#!/bin/sh\necho '{name} version test'\n")
        p.chmod(0o755)
    return p


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("CS2CLIPPER_FFMPEG_DIR", raising=False)


def test_find_tool_in_ffmpeg_dir(tmp_path):
    p = _fake_tool(tmp_path / "ffmpeg", "ffmpeg")
    assert st.find_tool("ffmpeg", base=tmp_path) == p


def test_env_var_wins(tmp_path, monkeypatch):
    _fake_tool(tmp_path / "ffmpeg", "ffmpeg")
    p = _fake_tool(tmp_path / "other", "ffmpeg")
    monkeypatch.setenv("CS2CLIPPER_FFMPEG_DIR", str(tmp_path / "other"))
    assert st.find_tool("ffmpeg", base=tmp_path) == p


def test_find_tool_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert st.find_tool("ffmpeg", base=tmp_path) is None


def test_selftest_fails_without_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    assert st.selftest(tmp_path) == 1
    assert "FEHLGESCHLAGEN" in (tmp_path / "selftest.log").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="Shell-Skript als Fake-Tool")
def test_selftest_ok_with_fake_tools(tmp_path):
    for n in ("ffmpeg", "ffprobe"):
        _fake_tool(tmp_path / "ffmpeg", n)
    assert st.selftest(tmp_path) == 0
    assert "SELFTEST OK" in (tmp_path / "selftest.log").read_text(encoding="utf-8")
