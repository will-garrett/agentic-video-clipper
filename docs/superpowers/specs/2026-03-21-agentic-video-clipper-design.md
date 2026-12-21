# Agentic Video & Voice Clipper — Design

## Goal

Offline MVP that turns a local MP4 + transcript + natural-language brief into a verified 9:16 highlight clip with a voiced intro, burned-in captions, and loudness-normalized audio.

## Architecture (fallback-first)

```
brief + transcript ──► score_transcript (Ollama → heuristic)
                              │
                              ▼
                     start/end + intro script
                              │
                              ▼
                     synthesize_intro (VoiceStudio → espeak-ng → ffmpeg sine+voice bed)
                              │
                              ▼
                     assemble_clip (Orkas/ffmpeg-skill MCP/CLI → direct ffmpeg)
                              │
                              ▼
                     ffprobe verify (9:16, H.264/AAC, audible audio, duration)
```

Every stage has a deterministic local fallback so `make demo` and CI succeed without Ollama models, VoiceStudio weights, or MCP servers.

## Components

| Module | Responsibility |
|--------|----------------|
| `src/score_transcript.py` | Parse SRT/VTT/JSON; pick window matching brief; script 1-sentence intro |
| `src/synthesize_intro.py` | Offline TTS to WAV/MP3 |
| `src/assemble_clip.py` | Intro stitch, 9:16 reframe, loudnorm, caption burn-in, probe |
| `cli.py` | `clip` and `verify` entrypoints |
| `scripts/make_sample_fixture.sh` | Synthetic 2-minute 16:9 MP4 + matching SRT |
| `config/mcp.json` | Stdio MCP wiring for Orkas VideoStudio + FFmpeg Skill |

## Verified upstream pins

- Orkas VideoStudio: `@orkas-ai/video-studio` (`ovs` / `npx … ovs-mcp`), Node ≥22, ffmpeg/ffprobe
- FFmpeg Skill: `ffmpeg-skill` npm / `python3 mcp/server.py`, FFmpeg ≥6.1, Python ≥3.10
- VoiceStudio: local backend `http://127.0.0.1:3900` (`generate_speech` MCP / HTTP API)
- Ollama: local daemon `http://127.0.0.1:11434`, structured JSON chat

## Success criteria

`make demo` generates the fixture, runs the pipeline offline, and produces an MP4 that passes automated `ffprobe` + `pytest` checks for aspect, codecs, non-silent audio, captions, and duration.
