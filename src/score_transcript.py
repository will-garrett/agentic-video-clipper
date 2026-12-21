"""Score transcript segments and script a punchy 1-sentence intro.

Primary path: Ollama structured JSON output.
Fallback: deterministic offline heuristic scorer (always available for CI/demo).
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
DEFAULT_OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2")

SCORE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "start": {"type": "number"},
        "end": {"type": "number"},
        "intro_script": {"type": "string"},
        "reason": {"type": "string"},
        "score": {"type": "number"},
    },
    "required": ["start", "end", "intro_script"],
}


@dataclass
class Cue:
    index: int
    start: float
    end: float
    text: str


@dataclass
class ScoreResult:
    start: float
    end: float
    intro_script: str
    reason: str
    score: float
    backend: str  # "ollama" | "heuristic"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_timestamp(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    if len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    return float(parts[0])


def parse_srt(text: str) -> list[Cue]:
    blocks = re.split(r"\n\s*\n", text.strip(), flags=re.MULTILINE)
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln.strip("\ufeff") for ln in block.strip().splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        # Optional numeric index
        if re.fullmatch(r"\d+", lines[0]):
            idx = int(lines[0])
            timing = lines[1]
            body = " ".join(lines[2:])
        else:
            idx = len(cues) + 1
            timing = lines[0]
            body = " ".join(lines[1:])
        if "-->" not in timing:
            continue
        left, right = [p.strip() for p in timing.split("-->", 1)]
        # Drop VTT settings after timestamp
        right = right.split()[0]
        cues.append(
            Cue(
                index=idx,
                start=_parse_timestamp(left),
                end=_parse_timestamp(right),
                text=re.sub(r"<[^>]+>", "", body).strip(),
            )
        )
    return cues


def parse_vtt(text: str) -> list[Cue]:
    # Strip WEBVTT header / NOTE blocks
    cleaned = re.sub(r"^WEBVTT[^\n]*\n", "", text.strip(), count=1, flags=re.IGNORECASE)
    cleaned = re.sub(r"^NOTE\b.*?(?=\n\n|\Z)", "", cleaned, flags=re.MULTILINE | re.DOTALL)
    return parse_srt(cleaned)


def parse_json_transcript(text: str) -> list[Cue]:
    data = json.loads(text)
    if isinstance(data, dict):
        items = data.get("segments") or data.get("cues") or data.get("utterances") or []
    else:
        items = data
    cues: list[Cue] = []
    for i, item in enumerate(items, start=1):
        start = float(item.get("start", item.get("start_time", 0)))
        end = float(item.get("end", item.get("end_time", start + 1)))
        body = str(item.get("text") or item.get("transcript") or "").strip()
        if body:
            cues.append(Cue(index=i, start=start, end=end, text=body))
    return cues


def load_transcript(path: str | Path) -> list[Cue]:
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        return parse_json_transcript(raw)
    if suffix == ".vtt":
        return parse_vtt(raw)
    return parse_srt(raw)


def extract_target_duration(brief: str, default: float = 45.0) -> float:
    patterns = [
        r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b",
        r"(\d+(?:\.\d+)?)-second",
        r"(\d+(?:\.\d+)?)\s*min(?:ute)?s?\b",
    ]
    for pat in patterns:
        m = re.search(pat, brief, flags=re.IGNORECASE)
        if not m:
            continue
        value = float(m.group(1))
        if "min" in pat:
            return value * 60.0
        return value
    return default


def _tokenize(text: str) -> set[str]:
    stop = {
        "a",
        "an",
        "the",
        "and",
        "or",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "a",
        "cut",
        "clip",
        "video",
        "vertical",
        "highlight",
        "punchy",
        "voiced",
        "intro",
        "burned",
        "burned-in",
        "captions",
        "second",
        "seconds",
        "make",
        "create",
    }
    tokens = re.findall(r"[a-z0-9']+", text.lower())
    return {t for t in tokens if len(t) > 2 and t not in stop}


def heuristic_score(
    cues: list[Cue],
    brief: str,
    *,
    target_duration: float | None = None,
) -> ScoreResult:
    """Deterministic offline scorer used when Ollama is unavailable."""
    if not cues:
        raise ValueError("Transcript has no cues")

    target = target_duration if target_duration is not None else extract_target_duration(brief)
    target = max(5.0, min(target, 120.0))
    keywords = _tokenize(brief)
    # Prefer content-bearing words from the transcript itself for highlight-y briefs
    content_boost = {
        "breakthrough",
        "discovery",
        "secret",
        "result",
        "reveal",
        "important",
        "key",
        "moment",
        "proof",
        "demo",
        "launch",
        "win",
        "surprise",
        "insight",
        "hook",
        "product",
        "feature",
        "energy",
        "power",
        "future",
        "ai",
        "agent",
        "clipper",
        "voice",
        "caption",
    }

    total_end = cues[-1].end
    best: tuple[float, float, float, str] | None = None  # score, start, end, text

    # Sliding windows over cue spans
    for i in range(len(cues)):
        start = cues[i].start
        end = start
        texts: list[str] = []
        j = i
        while j < len(cues) and (cues[j].end - start) <= target + 2.0:
            end = cues[j].end
            texts.append(cues[j].text)
            j += 1
        if end <= start:
            continue
        window_text = " ".join(texts)
        tokens = _tokenize(window_text)
        overlap = len(keywords & tokens)
        boost = len(content_boost & tokens)
        duration = end - start
        duration_penalty = abs(duration - target) / max(target, 1.0)
        # Prefer middle third of source for highlights
        mid = (start + end) / 2.0
        mid_bias = 1.0 - abs(mid - total_end / 2.0) / max(total_end / 2.0, 1.0)
        density = len(re.findall(r"[A-Za-z]", window_text)) / max(duration, 0.1)
        score = overlap * 3.0 + boost * 2.0 + mid_bias * 1.5 + min(density / 20.0, 2.0) - duration_penalty
        if best is None or score > best[0]:
            best = (score, start, end, window_text)

    assert best is not None
    score, start, end, window_text = best
    # Clamp duration to target by trimming from the end if needed
    if end - start > target:
        end = start + target

    intro = _script_intro(window_text, brief)
    return ScoreResult(
        start=round(start, 3),
        end=round(end, 3),
        intro_script=intro,
        reason="heuristic keyword/density/midpoint scoring",
        score=round(score, 3),
        backend="heuristic",
    )


def _script_intro(window_text: str, brief: str) -> str:
    # One punchy sentence from the strongest clause in the window
    sentences = re.split(r"(?<=[.!?])\s+", window_text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]
    pick = sentences[0] if sentences else window_text.strip()
    pick = re.sub(r"\s+", " ", pick)
    if len(pick) > 140:
        pick = pick[:137].rstrip(",;: ") + "..."
    if not pick.endswith((".", "!", "?")):
        pick += "."
    # Prefer imperative/hook style for vertical highlights
    if re.search(r"vertical|highlight|punchy|reel|short", brief, re.I):
        cleaned = pick[0].upper() + pick[1:] if pick else pick
        if not re.match(r"^(here|watch|this|meet|look|don'?t|get|see)\b", cleaned, re.I):
            cleaned = f"Here's the moment that matters: {cleaned[0].lower() + cleaned[1:]}"
        return cleaned
    return pick[0].upper() + pick[1:] if pick else "Don't miss this highlight."


def ollama_available(host: str = DEFAULT_OLLAMA_HOST, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"{host.rstrip('/')}/api/tags", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def score_with_ollama(
    cues: list[Cue],
    brief: str,
    *,
    host: str = DEFAULT_OLLAMA_HOST,
    model: str = DEFAULT_OLLAMA_MODEL,
    target_duration: float | None = None,
) -> ScoreResult:
    target = target_duration if target_duration is not None else extract_target_duration(brief)
    cue_payload = [
        {"i": c.index, "start": c.start, "end": c.end, "text": c.text} for c in cues
    ]
    prompt = (
        "You are a local video highlight editor. Given a transcript and a brief, "
        "pick the strongest contiguous segment and write ONE punchy intro sentence.\n"
        f"Target duration seconds: {target}\n"
        f"Brief: {brief}\n"
        f"Transcript cues JSON:\n{json.dumps(cue_payload)}\n"
        "Return JSON only matching the schema."
    )
    body = {
        "model": model,
        "stream": False,
        "format": SCORE_SCHEMA,
        "messages": [
            {
                "role": "system",
                "content": "Score transcript segments for a short vertical highlight. Output JSON only.",
            },
            {"role": "user", "content": prompt},
        ],
        "options": {"temperature": 0.2},
    }
    req = urllib.request.Request(
        f"{host.rstrip('/')}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    content = payload.get("message", {}).get("content", "{}")
    data = json.loads(content) if isinstance(content, str) else content
    start = float(data["start"])
    end = float(data["end"])
    if end <= start:
        raise ValueError("Ollama returned invalid start/end")
    # Soft clamp to target duration
    if end - start > target + 5:
        end = start + target
    return ScoreResult(
        start=round(start, 3),
        end=round(end, 3),
        intro_script=str(data["intro_script"]).strip(),
        reason=str(data.get("reason") or "ollama structured output"),
        score=float(data.get("score") or 0.0),
        backend="ollama",
    )


def score_transcript(
    transcript_path: str | Path,
    brief: str,
    *,
    prefer_ollama: bool = True,
    host: str = DEFAULT_OLLAMA_HOST,
    model: str = DEFAULT_OLLAMA_MODEL,
    force_heuristic: bool = False,
) -> ScoreResult:
    cues = load_transcript(transcript_path)
    if not cues:
        raise ValueError(f"No cues parsed from {transcript_path}")

    target = extract_target_duration(brief)
    if force_heuristic or not prefer_ollama:
        logger.info("Using heuristic transcript scorer (forced or prefer_ollama=False)")
        return heuristic_score(cues, brief, target_duration=target)

    if ollama_available(host):
        try:
            logger.info("Scoring with Ollama model=%s host=%s", model, host)
            return score_with_ollama(
                cues, brief, host=host, model=model, target_duration=target
            )
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, KeyError, ValueError) as exc:
            logger.warning("Ollama scoring failed (%s); falling back to heuristic", exc)
    else:
        logger.info("Ollama daemon not reachable at %s; using heuristic scorer", host)

    return heuristic_score(cues, brief, target_duration=target)


def main() -> None:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Score transcript for a highlight clip")
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--brief", required=True)
    parser.add_argument("--out", help="Write JSON result to this path")
    parser.add_argument("--force-heuristic", action="store_true")
    parser.add_argument("--model", default=DEFAULT_OLLAMA_MODEL)
    args = parser.parse_args()
    result = score_transcript(
        args.transcript,
        args.brief,
        model=args.model,
        force_heuristic=args.force_heuristic,
    )
    text = json.dumps(result.to_dict(), indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
