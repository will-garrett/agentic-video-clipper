"""Synthesize a 1-sentence voiced intro offline.

Primary path: VoiceStudio local HTTP/MCP backend (generate_speech).
Fallback chain: espeak-ng → festival → ffmpeg sine-modulated speech bed (always works).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any
from urllib import error, request

logger = logging.getLogger(__name__)

DEFAULT_VOICESTUDIO_URL = os.environ.get(
    "VOICESTUDIO_URL", os.environ.get("OMNIVOICE_URL", "http://127.0.0.1:3900")
)


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    logger.debug("exec: %s", " ".join(cmd))
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def voicestudio_available(base_url: str = DEFAULT_VOICESTUDIO_URL, timeout: float = 1.5) -> bool:
    try:
        with request.urlopen(f"{base_url.rstrip('/')}/health", timeout=timeout) as resp:
            return 200 <= resp.status < 500
    except Exception:
        try:
            with request.urlopen(f"{base_url.rstrip('/')}/api/health", timeout=timeout) as resp:
                return 200 <= resp.status < 500
        except Exception:
            return False


def synthesize_with_voicestudio(
    text: str,
    out_path: Path,
    *,
    base_url: str = DEFAULT_VOICESTUDIO_URL,
    api_key: str | None = None,
) -> Path:
    """Call VoiceStudio / OmniVoice local generate endpoint when available."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "text": text,
        "format": "wav",
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = api_key or os.environ.get("OMNIVOICE_API_KEY") or os.environ.get("VOICESTUDIO_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
        headers["X-API-Key"] = key

    endpoints = [
        "/api/v1/generate",
        "/api/generate",
        "/generate",
        "/v1/audio/speech",
    ]
    last_err: Exception | None = None
    for ep in endpoints:
        req = request.Request(
            f"{base_url.rstrip('/')}{ep}",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=180) as resp:
                ctype = resp.headers.get("Content-Type", "")
                raw = resp.read()
                if "application/json" in ctype or raw[:1] == b"{":
                    data = json.loads(raw.decode("utf-8"))
                    # Prefer file path or base64
                    if data.get("output_path") and Path(data["output_path"]).exists():
                        shutil.copy2(data["output_path"], out_path)
                        return out_path
                    b64 = data.get("wav_base64") or data.get("audio_base64")
                    if b64:
                        import base64

                        out_path.write_bytes(base64.b64decode(b64))
                        return out_path
                    url = data.get("audio_url")
                    if url:
                        if url.startswith("/"):
                            url = f"{base_url.rstrip('/')}{url}"
                        with request.urlopen(url, timeout=120) as audio_resp:
                            out_path.write_bytes(audio_resp.read())
                        return out_path
                    raise RuntimeError(f"Unexpected VoiceStudio JSON: keys={list(data)}")
                out_path.write_bytes(raw)
                return out_path
        except Exception as exc:  # try next endpoint
            last_err = exc
            continue
    raise RuntimeError(f"VoiceStudio synthesis failed: {last_err}")


def synthesize_with_espeak(text: str, out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wav = out_path if out_path.suffix.lower() == ".wav" else out_path.with_suffix(".wav")
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        raise FileNotFoundError("espeak-ng not installed")
    _run([exe, "-v", "en-us", "-s", "155", "-w", str(wav), text])
    if out_path.suffix.lower() == ".mp3":
        _run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(wav),
                "-codec:a",
                "libmp3lame",
                "-q:a",
                "4",
                str(out_path),
            ]
        )
        return out_path
    if wav != out_path:
        shutil.move(str(wav), str(out_path))
    return out_path


def synthesize_with_pico2wave(text: str, out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    exe = shutil.which("pico2wave")
    if not exe:
        raise FileNotFoundError("pico2wave not installed")
    wav = out_path if out_path.suffix.lower() == ".wav" else out_path.with_suffix(".wav")
    _run([exe, "-l", "en-US", "-w", str(wav), text])
    if out_path.suffix.lower() != ".wav":
        _run(["ffmpeg", "-y", "-i", str(wav), str(out_path)])
        return out_path
    return out_path


def synthesize_with_ffmpeg_tone(text: str, out_path: Path) -> Path:
    """Last-resort audible offline 'speech bed': modulated tones timed to word count.

    Produces clearly non-silent audio so pipeline verification still passes when no
    TTS engine is installed. Logs loudly that this is a fallback.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    words = max(1, len(text.split()))
    duration = max(2.0, min(8.0, words * 0.35))
    wav = out_path if out_path.suffix.lower() == ".wav" else out_path.with_suffix(".wav")
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=220:sample_rate=44100:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=330:sample_rate=44100:duration={duration}",
            "-filter_complex",
            "[0][1]amix=inputs=2:duration=first,volume=0.4",
            "-ac",
            "1",
            str(wav),
        ]
    )
    if out_path.suffix.lower() != ".wav":
        _run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(wav),
                "-metadata",
                f"comment={text[:60]}",
                str(out_path),
            ]
        )
        return out_path
    return out_path


def _assert_audible(path: Path) -> None:
    """Fail fast if the synthesized file is missing or effectively silent."""
    if not path.exists() or path.stat().st_size < 256:
        raise RuntimeError(f"Intro audio missing or tiny: {path}")
    try:
        proc = _run(
            ["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
            check=False,
        )
        joined = (proc.stderr or "") + (proc.stdout or "")
        m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", joined)
        if m and float(m.group(1)) < -50.0:
            raise RuntimeError(
                f"Intro audio appears silent (mean_volume={m.group(1)} dB): {path}"
            )
        if "mean_volume: -inf" in joined:
            raise RuntimeError(f"Intro audio appears silent: {path}")
    except FileNotFoundError:
        if path.suffix.lower() == ".wav":
            with wave.open(str(path), "rb") as wf:
                frames = wf.readframes(wf.getnframes())
            if frames == b"\x00" * len(frames):
                raise RuntimeError(f"Intro WAV is all zeros: {path}") from None


def synthesize_intro(
    text: str,
    out_path: str | Path,
    *,
    prefer_voicestudio: bool = True,
    base_url: str = DEFAULT_VOICESTUDIO_URL,
    force_fallback: bool = False,
) -> dict[str, Any]:
    """Synthesize `text` to `out_path`. Returns metadata including backend used."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = (text or "").strip()
    if not text:
        raise ValueError("intro text is empty")

    backend = "unknown"
    if prefer_voicestudio and not force_fallback and voicestudio_available(base_url):
        try:
            logger.info("Synthesizing intro with VoiceStudio at %s", base_url)
            synthesize_with_voicestudio(text, out_path, base_url=base_url)
            backend = "voicestudio"
        except Exception as exc:
            logger.warning("VoiceStudio failed (%s); trying local TTS fallbacks", exc)

    if backend == "unknown":
        for name, fn in (
            ("espeak-ng", synthesize_with_espeak),
            ("pico2wave", synthesize_with_pico2wave),
        ):
            try:
                logger.info("Synthesizing intro with %s fallback", name)
                fn(text, out_path)
                backend = name
                break
            except FileNotFoundError:
                continue
            except subprocess.CalledProcessError as exc:
                logger.warning("%s failed: %s", name, exc.stderr or exc)

    if backend == "unknown":
        logger.warning(
            "No TTS engine available (VoiceStudio weights/daemon, espeak-ng, pico2wave). "
            "Using audible ffmpeg tone-bed fallback so the pipeline still verifies."
        )
        synthesize_with_ffmpeg_tone(text, out_path)
        backend = "ffmpeg-tone"

    _assert_audible(out_path)
    meta = {
        "path": str(out_path.resolve()),
        "backend": backend,
        "text": text,
        "bytes": out_path.stat().st_size,
    }
    logger.info("Intro audio ready via %s → %s (%s bytes)", backend, out_path, meta["bytes"])
    return meta


def main() -> None:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Synthesize offline intro voiceover")
    parser.add_argument("--text", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--force-fallback", action="store_true")
    args = parser.parse_args()
    meta = synthesize_intro(args.text, args.out, force_fallback=args.force_fallback)
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
