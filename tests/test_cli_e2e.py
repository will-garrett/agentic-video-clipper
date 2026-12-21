from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _have_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg required")


@pytest.fixture(scope="module")
def fixture_paths(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    out_dir = tmp_path_factory.mktemp("fixtures")
    subprocess.run(
        ["bash", str(ROOT / "scripts" / "make_sample_fixture.sh"), str(out_dir)],
        check=True,
    )
    video = out_dir / "sample_2min.mp4"
    srt = out_dir / "sample_2min.srt"
    assert video.exists() and srt.exists()
    return video, srt


def test_cli_clip_and_verify(fixture_paths: tuple[Path, Path], tmp_path: Path):
    video, srt = fixture_paths
    out = tmp_path / "demo.mp4"
    work = tmp_path / "work"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "cli.py"),
            "clip",
            "--video",
            str(video),
            "--transcript",
            str(srt),
            "--brief",
            "cut a 45-second vertical highlight with a punchy voiced intro and burned-in captions",
            "--out",
            str(out),
            "--work-dir",
            str(work),
            "--force-heuristic",
            "--force-tts-fallback",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    summary = json.loads(proc.stdout)
    assert out.exists()
    assert summary["score"]["backend"] == "heuristic"
    assert summary["assemble"]["probe"]["is_9_16"] is True
    assert summary["assemble"]["probe"]["audio_silent"] is False

    verify = subprocess.run(
        [
            sys.executable,
            str(ROOT / "cli.py"),
            "verify",
            "--video",
            str(out),
            "--min-duration",
            "20",
            "--max-duration",
            "90",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    probe = json.loads(verify.stdout)
    assert probe["width"] == 1080
    assert probe["height"] == 1920
    assert probe["video_codec"] in {"h264", "avc1"}
    assert probe["audio_codec"] in {"aac", "mp4a"}
    assert 20.0 <= probe["duration"] <= 90.0
