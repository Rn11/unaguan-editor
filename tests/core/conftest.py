import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cs2clipper.core.tools import find_tool  # noqa: E402

FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")
if os.environ.get("CS2CLIPPER_REQUIRE_FFMPEG") and not (FFMPEG and FFPROBE):
    raise RuntimeError("CI: ffmpeg/ffprobe fehlen, Tests würden still übersprungen")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe nicht vorhanden")


def make_video(path: Path, seconds: int, audio_tracks: int = 2) -> Path:
    """Kleines Testvideo: 64x36, 10 fps, n Tonspuren (wie OBS mit mehreren Spuren)."""
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc=size=64x36:rate=10:duration={seconds}"]
    for i in range(audio_tracks):
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={300 + 200 * i}:duration={seconds}:sample_rate=8000"]
    cmd += ["-map", "0:v"]
    for i in range(audio_tracks):
        cmd += ["-map", f"{i + 1}:a"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-c:a", "aac", "-b:a", "32k", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture(scope="session")
def video_dir(tmp_path_factory):
    if not (FFMPEG and FFPROBE):
        pytest.skip("ffmpeg/ffprobe nicht vorhanden")
    d = tmp_path_factory.mktemp("videos")
    make_video(d / "cs2_001.mkv", 40)
    make_video(d / "cs2_002.mp4", 90)
    make_video(d / "aufnahme_ohne_namen.mkv", 30, audio_tracks=3)
    return d
