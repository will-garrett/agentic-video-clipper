from __future__ import annotations

from pathlib import Path

from src.score_transcript import (
    extract_target_duration,
    heuristic_score,
    load_transcript,
    parse_srt,
    score_transcript,
)

SAMPLE_SRT = """1
00:00:00,000 --> 00:00:10,000
Welcome to the quiet opening of the demo.

2
00:00:30,000 --> 00:00:40,000
Here comes the breakthrough: local agents cut vertical highlights without cloud APIs.

3
00:00:40,000 --> 00:00:50,000
The key moment is the offline voice intro stitched to a punchy product proof.

4
00:01:50,000 --> 00:02:00,000
That closes the demo fixture.
"""


def test_parse_srt_timestamps():
    cues = parse_srt(SAMPLE_SRT)
    assert len(cues) == 4
    assert cues[1].start == 30.0
    assert cues[1].end == 40.0
    assert "breakthrough" in cues[1].text


def test_extract_target_duration():
    assert extract_target_duration("cut a 45-second vertical highlight") == 45.0
    assert extract_target_duration("make a 1 minute reel") == 60.0


def test_heuristic_prefers_breakthrough_window(tmp_path: Path):
    path = tmp_path / "t.srt"
    path.write_text(SAMPLE_SRT, encoding="utf-8")
    result = score_transcript(
        path,
        "cut a 20-second vertical highlight with a punchy voiced intro",
        force_heuristic=True,
    )
    assert result.backend == "heuristic"
    assert 25.0 <= result.start <= 45.0
    assert result.end > result.start
    assert result.end - result.start <= 22.0
    assert result.intro_script
    assert len(result.intro_script.split()) >= 4


def test_load_json_transcript(tmp_path: Path):
    path = tmp_path / "t.json"
    path.write_text(
        '{"segments":[{"start":0,"end":2,"text":"Hello world breakthrough"}]}',
        encoding="utf-8",
    )
    cues = load_transcript(path)
    assert len(cues) == 1
    scored = heuristic_score(cues, "cut a 5-second highlight")
    assert scored.start == 0.0
