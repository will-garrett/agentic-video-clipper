#!/usr/bin/env bash
# Generate a synthetic 2-minute 16:9 MP4 (real frames + audible audio) + matching SRT.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${1:-$ROOT/fixtures}"
mkdir -p "$OUT_DIR"

VIDEO="$OUT_DIR/sample_2min.mp4"
SRT="$OUT_DIR/sample_2min.srt"

echo "==> Generating 120s 1280x720 H.264/AAC fixture at $VIDEO"

# Real video frames (SMPTE color bars) + audible stereo sine bed.
ffmpeg -y \
  -f lavfi -i "smptebars=size=1280x720:rate=30,drawtext=text='AVC Demo':x=40:y=40:fontsize=48:fontcolor=white:box=1:boxcolor=black@0.6" \
  -f lavfi -i "sine=frequency=440:sample_rate=44100:duration=120" \
  -f lavfi -i "sine=frequency=554:sample_rate=44100:duration=120" \
  -filter_complex "[1:a][2:a]amerge=inputs=2,volume=0.3[a]" \
  -map 0:v -map "[a]" \
  -t 120 \
  -c:v libx264 -pix_fmt yuv420p -profile:v high -movflags +faststart \
  -c:a aac -b:a 160k -ac 2 \
  "$VIDEO"

echo "==> Writing transcript $SRT"
cat > "$SRT" <<'EOF'
1
00:00:00,000 --> 00:00:10,000
Welcome to the Agentic Video Clipper demo. This opening settles the scene.

2
00:00:10,000 --> 00:00:20,000
We record a two-minute walkthrough so the pipeline can run completely offline.

3
00:00:20,000 --> 00:00:30,000
The first quiet beats are useful context, but they are not the highlight yet.

4
00:00:30,000 --> 00:00:40,000
Here comes the breakthrough: local agents can cut vertical highlights without cloud APIs.

5
00:00:40,000 --> 00:00:50,000
The key moment is the offline voice intro stitched to a punchy product proof.

6
00:00:50,000 --> 00:01:00,000
Captions burn in cleanly while loudness is normalized to EBU R128 loudnorm targets.

7
00:01:00,000 --> 00:01:10,000
Nine-sixteen reframing keeps the subject centered for Reels and Shorts delivery.

8
00:01:10,000 --> 00:01:20,000
Ollama scores the transcript when available; a heuristic scorer keeps CI green.

9
00:01:20,000 --> 00:01:30,000
VoiceStudio synthesizes speech when weights are present; espeak-ng is the fallback.

10
00:01:30,000 --> 00:01:40,000
Orkas VideoStudio and FFmpeg Skill wire through stdio MCP, with direct ffmpeg backup.

11
00:01:40,000 --> 00:01:50,000
Verification uses ffprobe to confirm dimensions, codecs, audible audio, and duration.

12
00:01:50,000 --> 00:02:00,000
That closes the demo fixture. Export the highlight and ship the vertical clip.
EOF

echo "==> Verifying fixture with ffprobe"
ffprobe -v error \
  -show_entries format=duration \
  -show_entries stream=codec_name,width,height,codec_type \
  -of json \
  "$VIDEO"
echo "Fixture ready:"
echo "  VIDEO=$VIDEO"
echo "  SRT=$SRT"
