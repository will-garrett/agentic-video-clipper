from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from src.assemble_clip import assemble_clip, probe_media, verify_output
from src.synthesize_intro import synthesize_intro


def _have_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        subprocess.run(["ffprobe", "-version"], capture_output=True, check=True)
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg/ffprobe required")


def _tiny_fixture(tmp_path: Path) -> tuple[Path, Path]:
    video = tmp_path / "src.mp4"
    srt = tmp_path / "src.srt"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "smptebars=size=1280x720:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            video,
        ],
        check=True,
        capture_output=True,
    )
    srt.write_text(
        "1\n00:00:02,000 --> 00:00:08,000\nBreakthrough product proof for vertical reels.\n",
        encoding="utf-8",
    )
    return video, srt


def test_assemble_produces_valid_9x16(tmp_path: Path):
    video, srt = _tiny_fixture(tmp_path)
    intro = tmp_path / "intro.wav"
    synthesize_intro("Watch this breakthrough moment.", intro, force_fallback=True)
    out = tmp_path / "out.mp4"
    result = assemble_clip(video, srt, intro, 2.0, 8.0, out, work_dir=tmp_path / "work")
    assert out.exists()
    probe = verify_output(out, expect_min_duration=4.0, expect_max_duration=30.0)
    assert probe.is_9_16
    assert probe.width == 1080
    assert probe.height == 1920
    assert probe.video_codec in {"h264", "avc1"}
    assert probe.has_audio
    assert not probe.audio_silent
    assert result.captioned is True
    assert result.backend in {"ffmpeg-direct", "ffmpeg-skill", "orkas+ffmpeg"}


def test_probe_fixture_dimensions(tmp_path: Path):
    video, _ = _tiny_fixture(tmp_path)
    probe = probe_media(video)
    assert probe.width == 1280
    assert probe.height == 720
    assert probe.has_audio
