#!/usr/bin/env python3
"""CLI entrypoint for the Agentic Video & Voice Clipper."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from src.assemble_clip import assemble_clip, probe_media, verify_output
from src.score_transcript import score_transcript
from src.synthesize_intro import synthesize_intro

logger = logging.getLogger("agentic-video-clipper")


def cmd_clip(args: argparse.Namespace) -> int:
    video = Path(args.video)
    transcript = Path(args.transcript)
    out = Path(args.out)
    work = Path(args.work_dir) if args.work_dir else out.parent / ".avc-work"
    work.mkdir(parents=True, exist_ok=True)

    if not video.exists():
        logger.error("Video not found: %s", video)
        return 2
    if not transcript.exists():
        logger.error("Transcript not found: %s", transcript)
        return 2

    logger.info("Scoring transcript against brief…")
    score = score_transcript(
        transcript,
        args.brief,
        force_heuristic=args.force_heuristic,
        model=args.ollama_model,
    )
    score_path = work / "score.json"
    score_path.write_text(json.dumps(score.to_dict(), indent=2) + "\n", encoding="utf-8")
    logger.info(
        "Selected %.2fs–%.2fs via %s | intro: %s",
        score.start,
        score.end,
        score.backend,
        score.intro_script,
    )

    intro_audio = work / "intro.wav"
    logger.info("Synthesizing voiced intro…")
    synth = synthesize_intro(
        score.intro_script,
        intro_audio,
        force_fallback=args.force_tts_fallback,
    )
    (work / "intro_meta.json").write_text(json.dumps(synth, indent=2) + "\n", encoding="utf-8")

    logger.info("Assembling 9:16 clip with captions + loudnorm…")
    result = assemble_clip(
        video,
        transcript,
        intro_audio,
        score.start,
        score.end,
        out,
        work_dir=work / "assemble",
    )
    summary = {
        "score": score.to_dict(),
        "intro": synth,
        "assemble": result.to_dict(),
    }
    (work / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    logger.info("Wrote %s", out)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    path = Path(args.video)
    if not path.exists():
        logger.error("File not found: %s", path)
        return 2
    try:
        probe = verify_output(
            path,
            expect_min_duration=args.min_duration,
            expect_max_duration=args.max_duration,
        )
    except AssertionError as exc:
        logger.error("%s", exc)
        print(json.dumps(probe_media(path).to_dict(), indent=2))
        return 1
    print(json.dumps(probe.to_dict(), indent=2))
    logger.info("Verification passed for %s", path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentic-clip",
        description="100% local Agentic Video & Voice Clipper",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    clip = sub.add_parser("clip", help="Score, synthesize intro, assemble, and verify")
    clip.add_argument("--video", required=True, help="Input MP4 path")
    clip.add_argument("--transcript", required=True, help="SRT/VTT/JSON transcript")
    clip.add_argument("--brief", required=True, help="Natural-language edit brief")
    clip.add_argument("--out", required=True, help="Output MP4 path")
    clip.add_argument("--work-dir", help="Scratch directory for intermediates")
    clip.add_argument("--force-heuristic", action="store_true", help="Skip Ollama")
    clip.add_argument("--force-tts-fallback", action="store_true", help="Skip VoiceStudio")
    clip.add_argument("--ollama-model", default="llama3.2")
    clip.set_defaults(func=cmd_clip)

    verify = sub.add_parser("verify", help="ffprobe validation for a finished clip")
    verify.add_argument("--video", required=True)
    verify.add_argument("--min-duration", type=float, default=3.0)
    verify.add_argument("--max-duration", type=float, default=None)
    verify.set_defaults(func=cmd_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
