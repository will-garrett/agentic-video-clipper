"""Assemble the final vertical highlight clip.

Orchestration preference:
1. Orkas VideoStudio CLI (`ovs`) when installed
2. FFmpeg Skill scripts when the skill checkout/npm package is available
3. Direct local ffmpeg (always available for CI/demo)

Pipeline: cut → intro video → concat → 9:16 crop → loudnorm → caption burn-in → ffprobe verify.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.score_transcript import Cue, load_transcript

logger = logging.getLogger(__name__)

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920


@dataclass
class ProbeInfo:
    path: str
    width: int
    height: int
    duration: float
    video_codec: str
    audio_codec: str
    has_audio: bool
    audio_silent: bool
    mean_volume_db: float | None

    @property
    def is_9_16(self) -> bool:
        if self.height <= 0:
            return False
        ratio = self.width / self.height
        return abs(ratio - (9 / 16)) < 0.03

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["is_9_16"] = self.is_9_16
        return d


@dataclass
class AssembleResult:
    output: str
    start: float
    end: float
    intro_path: str
    backend: str
    probe: ProbeInfo
    captioned: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "output": self.output,
            "start": self.start,
            "end": self.end,
            "intro_path": self.intro_path,
            "backend": self.backend,
            "captioned": self.captioned,
            "probe": self.probe.to_dict(),
        }


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    logger.info("$ %s", " ".join(cmd))
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def which_ovs() -> str | None:
    return shutil.which("ovs")


def find_ffmpeg_skill_root() -> Path | None:
    env = os.environ.get("FFMPEG_SKILL_ROOT")
    if env and Path(env, "scripts").is_dir():
        return Path(env)
    # Common local vendor checkout
    here = Path(__file__).resolve().parents[1]
    for candidate in (
        here / "vendor" / "ffmpeg-skill",
        Path.home() / ".cache" / "agentic-video-clipper" / "ffmpeg-skill",
    ):
        if (candidate / "scripts").is_dir():
            return candidate
    return None


def probe_media(path: str | Path) -> ProbeInfo:
    path = Path(path)
    proc = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float((data.get("format") or {}).get("duration") or 0.0)
    width = int((video or {}).get("width") or 0)
    height = int((video or {}).get("height") or 0)
    mean_db, silent = _measure_silence(path)
    return ProbeInfo(
        path=str(path.resolve()),
        width=width,
        height=height,
        duration=duration,
        video_codec=str((video or {}).get("codec_name") or ""),
        audio_codec=str((audio or {}).get("codec_name") or ""),
        has_audio=audio is not None,
        audio_silent=silent,
        mean_volume_db=mean_db,
    )


def _measure_silence(path: Path) -> tuple[float | None, bool]:
    proc = _run(
        ["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        check=False,
    )
    stderr = proc.stderr or ""
    m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", stderr)
    if not m:
        return None, False
    mean = float(m.group(1))
    # Treat extremely quiet tracks as silent for verification purposes
    return mean, mean < -50.0


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _write_ass_from_cues(cues: list[Cue], out_path: Path, *, time_offset: float = 0.0) -> Path:
    """Write a simple ASS subtitle file for reliable burn-in."""

    def ts(seconds: float) -> str:
        if seconds < 0:
            seconds = 0.0
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = seconds % 60
        return f"{h}:{m:02d}:{s:05.2f}"

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,DejaVu Sans,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "0,0,0,0,100,100,0,0,1,3,0,2,40,40,160,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        start = cue.start + time_offset
        end = cue.end + time_offset
        text = cue.text.replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{ts(start)},{ts(end)},Default,,0,0,0,,{text}")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def cues_overlapping(cues: list[Cue], start: float, end: float) -> list[Cue]:
    out: list[Cue] = []
    for cue in cues:
        if cue.end <= start or cue.start >= end:
            continue
        out.append(
            Cue(
                index=cue.index,
                start=max(0.0, cue.start - start),
                end=max(0.0, min(cue.end, end) - start),
                text=cue.text,
            )
        )
    return out


def _make_intro_video(intro_audio: Path, work: Path, *, width: int, height: int) -> Path:
    intro_video = work / "intro.mp4"
    # Solid dark frame while intro audio plays. Prefer drawtext; fall back to plain color.
    common = [
        "ffmpeg",
        "-y",
        "-i",
        str(intro_audio),
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x101820:s={width}x{height}:r=30",
        "-shortest",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(intro_video),
    ]
    with_text = common[:]
    # Insert -vf before codecs
    idx = with_text.index("-c:v")
    with_text[idx:idx] = [
        "-vf",
        "drawtext=text='HOOK':fontcolor=white:fontsize=72:x=(w-text_w)/2:y=(h-text_h)/2",
    ]
    proc = _run(with_text, check=False)
    if proc.returncode != 0 or not intro_video.exists():
        logger.warning("drawtext intro failed; using plain color intro (%s)", proc.stderr[-400:] if proc.stderr else "")
        if intro_video.exists():
            intro_video.unlink()
        _run(common)
    return intro_video


def _cut_segment(video: Path, start: float, end: float, out_path: Path) -> Path:
    duration = max(0.1, end - start)
    _run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(video),
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ]
    )
    return out_path


def _reframe_9x16(src: Path, out_path: Path) -> Path:
    # Center crop to 9:16 then scale to 1080x1920
    vf = (
        "crop='min(iw\\,ih*9/16)':'min(ih\\,iw*16/9)',"
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT},setsar=1"
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ]
    )
    return out_path


def _concat(intro: Path, body: Path, out_path: Path) -> Path:
    # Re-encode concat for mismatched streams (intro vs body)
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(intro),
            "-i",
            str(body),
            "-filter_complex",
            "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ]
    )
    return out_path


def _loudnorm(src: Path, out_path: Path) -> Path:
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ]
    )
    return out_path


def _burn_captions(src: Path, ass_path: Path, out_path: Path) -> Path:
    # Escape path for ffmpeg subtitles filter (Windows-hostile chars unlikely here)
    ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-vf",
            f"ass={ass}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
    )
    return out_path


def assemble_with_ffmpeg(
    video: Path,
    transcript: Path,
    intro_audio: Path,
    start: float,
    end: float,
    out_path: Path,
    work: Path,
) -> AssembleResult:
    video = Path(video)
    transcript = Path(transcript)
    intro_audio = Path(intro_audio)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cues = load_transcript(transcript)
    segment_cues = cues_overlapping(cues, start, end)

    cut = _cut_segment(video, start, end, work / "cut.mp4")
    body_9x16 = _reframe_9x16(cut, work / "body_9x16.mp4")
    intro_video = _make_intro_video(
        intro_audio, work, width=TARGET_WIDTH, height=TARGET_HEIGHT
    )
    intro_probe = probe_media(intro_video)
    stitched = _concat(intro_video, body_9x16, work / "stitched.mp4")
    normalized = _loudnorm(stitched, work / "loudnorm.mp4")

    ass = _write_ass_from_cues(
        segment_cues, work / "captions.ass", time_offset=intro_probe.duration
    )
    final = _burn_captions(normalized, ass, out_path)
    probe = probe_media(final)
    return AssembleResult(
        output=str(final.resolve()),
        start=start,
        end=end,
        intro_path=str(Path(intro_audio).resolve()),
        backend="ffmpeg-direct",
        probe=probe,
        captioned=bool(segment_cues),
    )


def try_assemble_with_ffmpeg_skill(
    video: Path,
    transcript: Path,
    intro_audio: Path,
    start: float,
    end: float,
    out_path: Path,
    work: Path,
) -> AssembleResult | None:
    root = find_ffmpeg_skill_root()
    if root is None:
        return None
    scripts = root / "scripts"
    cut_py = scripts / "cut.py"
    fit_py = scripts / "fit.py"
    caption_py = scripts / "caption.py"
    loudness_py = scripts / "loudness.py"
    if not all(p.exists() for p in (cut_py, fit_py, caption_py, loudness_py)):
        return None

    logger.info("Using ffmpeg-skill scripts from %s", root)
    cut = work / "skill_cut.mp4"
    _run(
        [
            "python3",
            str(cut_py),
            str(video),
            "--start",
            f"{start:.3f}",
            "--end",
            f"{end:.3f}",
            "-o",
            str(cut),
            "--overwrite",
        ]
    )
    fitted = work / "skill_fit.mp4"
    _run(
        [
            "python3",
            str(fit_py),
            str(cut),
            "--aspect",
            "9:16",
            "--width",
            str(TARGET_WIDTH),
            "--fit",
            "crop",
            "-o",
            str(fitted),
            "--overwrite",
        ]
    )
    # Fall back to our concat/loudnorm/caption for intro stitch (skill has join/audio tools,
    # but intro video generation is our concern).
    intro_video = _make_intro_video(
        intro_audio, work, width=TARGET_WIDTH, height=TARGET_HEIGHT
    )
    stitched = _concat(intro_video, fitted, work / "skill_stitched.mp4")
    loud = work / "skill_loud.mp4"
    _run(
        [
            "python3",
            str(loudness_py),
            str(stitched),
            "--target",
            "-16",
            "-o",
            str(loud),
            "--overwrite",
        ],
        check=False,
    )
    if not loud.exists():
        loud = _loudnorm(stitched, loud)

    # Build shifted SRT for caption burn-in
    intro_dur = probe_media(intro_video).duration
    cues = cues_overlapping(load_transcript(transcript), start, end)
    srt_path = work / "shifted.srt"
    _write_srt(cues, srt_path, time_offset=intro_dur)
    captioned = work / "skill_captioned.mp4"
    cap = _run(
        [
            "python3",
            str(caption_py),
            str(loud),
            "--srt",
            str(srt_path),
            "-o",
            str(captioned),
            "--overwrite",
        ],
        check=False,
    )
    if cap.returncode != 0 or not captioned.exists():
        ass = _write_ass_from_cues(cues, work / "captions.ass", time_offset=intro_dur)
        captioned = _burn_captions(loud, ass, out_path)
    else:
        shutil.copy2(captioned, out_path)
        captioned = out_path

    probe = probe_media(out_path)
    return AssembleResult(
        output=str(Path(out_path).resolve()),
        start=start,
        end=end,
        intro_path=str(Path(intro_audio).resolve()),
        backend="ffmpeg-skill",
        probe=probe,
        captioned=True,
    )


def _write_srt(cues: list[Cue], out_path: Path, *, time_offset: float = 0.0) -> Path:
    def ts(seconds: float) -> str:
        if seconds < 0:
            seconds = 0.0
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = seconds % 60
        whole = int(s)
        ms = int(round((s - whole) * 1000))
        return f"{h:02d}:{m:02d}:{whole:02d},{ms:03d}"

    chunks: list[str] = []
    for i, cue in enumerate(cues, start=1):
        chunks.append(
            f"{i}\n{ts(cue.start + time_offset)} --> {ts(cue.end + time_offset)}\n{cue.text}\n"
        )
    out_path.write_text("\n".join(chunks) + "\n", encoding="utf-8")
    return out_path


def try_assemble_with_orkas(
    video: Path,
    transcript: Path,
    intro_audio: Path,
    start: float,
    end: float,
    out_path: Path,
    work: Path,
) -> AssembleResult | None:
    """Best-effort Orkas path: use `ovs` for media inspection if present, then ffmpeg assemble.

    Full Orkas production timelines are richer than this MVP needs; we document the CLI/MCP
    wiring in config/mcp.json and prefer `ovs doctor` / probe when available.
    """
    ovs = which_ovs()
    if not ovs:
        return None
    logger.info("Orkas `ovs` detected at %s — using it for doctor/probe, ffmpeg for edit", ovs)
    _run([ovs, "doctor"], check=False)
    result = assemble_with_ffmpeg(
        video, transcript, intro_audio, start, end, out_path, work
    )
    result.backend = "orkas+ffmpeg"
    return result


def verify_output(
    path: str | Path,
    *,
    expect_min_duration: float = 3.0,
    expect_max_duration: float | None = None,
) -> ProbeInfo:
    probe = probe_media(path)
    errors: list[str] = []
    if not probe.is_9_16:
        errors.append(f"expected ~9:16, got {probe.width}x{probe.height}")
    if probe.video_codec not in {"h264", "avc1"}:
        errors.append(f"expected h264 video, got {probe.video_codec}")
    if not probe.has_audio or probe.audio_codec not in {"aac", "mp4a"}:
        errors.append(f"expected AAC audio, got has_audio={probe.has_audio} codec={probe.audio_codec}")
    if probe.audio_silent:
        errors.append(f"audio appears silent (mean_volume={probe.mean_volume_db})")
    if probe.duration < expect_min_duration:
        errors.append(f"duration too short: {probe.duration:.2f}s")
    if expect_max_duration is not None and probe.duration > expect_max_duration:
        errors.append(f"duration too long: {probe.duration:.2f}s > {expect_max_duration}")
    if errors:
        raise AssertionError("ffprobe verification failed: " + "; ".join(errors))
    return probe


def assemble_clip(
    video: str | Path,
    transcript: str | Path,
    intro_audio: str | Path,
    start: float,
    end: float,
    out_path: str | Path,
    *,
    work_dir: str | Path | None = None,
) -> AssembleResult:
    video = Path(video)
    transcript = Path(transcript)
    intro_audio = Path(intro_audio)
    out_path = Path(out_path)

    own_tmp = None
    if work_dir is None:
        own_tmp = tempfile.TemporaryDirectory(prefix="avc-assemble-")
        work = Path(own_tmp.name)
    else:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)

    try:
        for attempt in (
            lambda: try_assemble_with_orkas(
                video, transcript, intro_audio, start, end, out_path, work
            ),
            lambda: try_assemble_with_ffmpeg_skill(
                video, transcript, intro_audio, start, end, out_path, work
            ),
            lambda: assemble_with_ffmpeg(
                video, transcript, intro_audio, start, end, out_path, work
            ),
        ):
            result = attempt()
            if result is not None:
                verify_output(
                    result.output,
                    expect_min_duration=max(3.0, (end - start) * 0.5),
                )
                return result
        raise RuntimeError("No assembly backend succeeded")
    finally:
        if own_tmp is not None:
            own_tmp.cleanup()


def main() -> None:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Assemble vertical highlight clip")
    parser.add_argument("--video", required=True)
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--intro-audio", required=True)
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--end", type=float, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--work-dir")
    args = parser.parse_args()
    result = assemble_clip(
        args.video,
        args.transcript,
        args.intro_audio,
        args.start,
        args.end,
        args.out,
        work_dir=args.work_dir,
    )
    print(json.dumps(result.to_dict(), indent=2))


if __name__ == "__main__":
    main()
