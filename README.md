# Agentic Video & Voice Clipper

**100% local MVP** that turns a local MP4 + transcript + natural-language brief into a verified **9:16** highlight with a voiced intro, burned-in captions, and EBU R128 loudness normalization — no cloud APIs required.

```bash
make demo
```

That single command generates a 2-minute fixture, runs the offline pipeline, verifies the MP4 with `ffprobe`, and executes `pytest`.

## 60-second demo flow

1. **Score** transcript segments against the brief (Ollama structured JSON → heuristic fallback).
2. **Synthesize** a 1-sentence punchy intro (VoiceStudio → `espeak-ng` → audible ffmpeg tone-bed).
3. **Assemble** intro + cut + 9:16 reframe + loudnorm + caption burn-in (Orkas / FFmpeg Skill → direct `ffmpeg`).
4. **Verify** with `ffprobe` (dimensions, H.264/AAC, non-silent audio, duration).

## Architecture

```
brief + transcript ──► src/score_transcript.py  (Ollama | heuristic)
                              │
                              ▼
                     start/end + intro_script
                              │
                              ▼
                     src/synthesize_intro.py   (VoiceStudio | espeak-ng | tone)
                              │
                              ▼
                     src/assemble_clip.py      (ovs / ffmpeg-skill | ffmpeg)
                              │
                              ▼
                     ffprobe verify + cli.py verify
```

Fallback-first by design: CI and out-of-the-box demos succeed even when Ollama, VoiceStudio weights, or MCP servers are not installed.

## Repository layout

| Path | Role |
|------|------|
| `cli.py` | `clip` / `verify` entrypoint |
| `src/score_transcript.py` | Segment scoring + intro script |
| `src/synthesize_intro.py` | Offline intro TTS |
| `src/assemble_clip.py` | Stitch / 9:16 / loudnorm / captions / probe |
| `config/mcp.json` | Stdio MCP wiring for Orkas + FFmpeg Skill |
| `scripts/make_sample_fixture.sh` | Synthetic 2-minute MP4 + SRT |
| `Makefile` | `install` / `fixture` / `clip` / `verify` / `demo` / `test` |
| `tests/` | Unit + e2e coverage for every stage |

## Prerequisites (required for demo)

- **Python** ≥ 3.10
- **FFmpeg / ffprobe** ≥ 6.1 (`ffmpeg` and `ffprobe` on `PATH`)
- **espeak-ng** (recommended TTS fallback): `sudo apt install espeak-ng`

## Optional upstream tools

Inspected and pinned against their real install/CLI/MCP interfaces:

### 1. Orkas VideoStudio

- Repo: https://github.com/Orkas-AI/Orkas-VideoStudio
- Install: `npm install -g @orkas-ai/video-studio` (Node ≥ 22) then `ovs doctor`
- CLI: `ovs` (timeline import/prepare/check/render/ship, media tools)
- MCP (stdio): `npx --yes --package=@orkas-ai/video-studio ovs-mcp`
- Wired in `config/mcp.json` as `orkas-videostudio`

### 2. FFmpeg Skill

- Repo: https://github.com/kajisho5/ffmpeg-skill (npm `ffmpeg-skill` **4.40.43**)
- Requires FFmpeg ≥ 6.1, Python ≥ 3.10, stdlib only
- MCP (stdio): `python3 mcp/server.py` (set `FFMPEG_SKILL_ROOT` to the checkout)
- Tools used conceptually: `cut`, `fit` (9:16 crop), `loudness`, `caption`, `verify`
- Wired in `config/mcp.json` as `ffmpeg-skill`

### 3. VoiceStudio

- Repo: https://github.com/debpalash/VoiceStudio
- Local backend default: `http://127.0.0.1:3900`
- MCP is **HTTP** (`/mcp/`), not stdio — see upstream `docs/mcp.md`
- Tool: `generate_speech` → WAV; set `OMNIVOICE_MCP_OUTPUT_MODE=files`
- Without the daemon/weights, this project uses `espeak-ng` (logged clearly)

### 4. Ollama

- Repo: https://github.com/ollama/ollama
- Install: `curl -fsSL https://ollama.com/install.sh | sh`
- Pull a model: `ollama pull llama3.2`
- API: `POST http://127.0.0.1:11434/api/chat` with structured `format` JSON schema
- Without the daemon, `src/score_transcript.py` uses the deterministic heuristic scorer

## Quick start

```bash
# System deps (Debian/Ubuntu)
sudo apt-get install -y ffmpeg espeak-ng

# Python package + demo
python3 -m pip install -e ".[dev]"
make demo
```

Manual clip:

```bash
bash scripts/make_sample_fixture.sh
python3 cli.py clip \
  --video fixtures/sample_2min.mp4 \
  --transcript fixtures/sample_2min.srt \
  --brief "cut a 45-second vertical highlight with a punchy voiced intro and burned-in captions" \
  --out output/demo_highlight.mp4

python3 cli.py verify --video output/demo_highlight.mp4 --min-duration 20 --max-duration 90
```

## Verification checks

`cli.py verify` / assemble-time `ffprobe` asserts:

- ~**9:16** frame (`1080x1920`)
- Video codec **H.264**
- Audio codec **AAC**, present and **not silent** (mean volume above −50 dB)
- Duration within the expected highlight window (intro + selected segment)

## MCP config

See [`config/mcp.json`](config/mcp.json) for copy-paste stdio server entries for Cursor / Claude Code / Codex. VoiceStudio and Ollama remain local HTTP services and are documented there under `notes`.

## License

MIT
