from __future__ import annotations

from pathlib import Path

from src.synthesize_intro import synthesize_intro


def test_espeak_or_tone_fallback_produces_audible_wav(tmp_path: Path):
    out = tmp_path / "intro.wav"
    meta = synthesize_intro(
        "Here's the breakthrough moment for local vertical highlights.",
        out,
        force_fallback=True,
    )
    assert out.exists()
    assert out.stat().st_size > 1000
    assert meta["backend"] in {"espeak-ng", "espeak", "pico2wave", "ffmpeg-tone"}
    assert meta["bytes"] == out.stat().st_size
