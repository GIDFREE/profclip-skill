#!/bin/bash
# ProfClip one-time setup (Linux, including the Cowork workspace in the Claude desktop app).
# Needs no administrator rights: Python packages go to the user, ffmpeg comes as a ready-made build.
# The model folder can be moved with PROFCLIP_MODELS_DIR (default: ~/profclip-models).
set -e
echo "=== ProfClip one-time setup (Linux) ==="
PY=$(command -v python3 || true)
[ -z "$PY" ] && { echo "Python 3 is missing on this computer."; exit 1; }
pipi() { "$PY" -m pip install --user --quiet "$@" --break-system-packages 2>/dev/null || "$PY" -m pip install --user --quiet "$@" || "$PY" -m pip install --quiet "$@"; }
echo "Installing Python packages..."
pipi numpy opencv-python-headless pillow python-pptx sherpa-onnx pymupdf python-bidi static-ffmpeg playwright truststore
echo "Getting a browser for the card designer (about 150 MB)..."
"$PY" -m playwright install chromium || echo "The card browser could not be installed: cards will not be drawn on this computer."
BIN="$HOME/.local/bin"; mkdir -p "$BIN"
if ! command -v ffmpeg >/dev/null 2>&1 || ! ffmpeg -hide_banner -filters 2>/dev/null | grep -q ' subtitles '; then
  echo "Getting ffmpeg..."
  "$PY" - "$BIN" <<'PYEOF'
import os, sys, static_ffmpeg.run as r
ff, fp = r.get_or_fetch_platform_executables_else_raise()
for src, name in ((ff, 'ffmpeg'), (fp, 'ffprobe')):
    dst = os.path.join(sys.argv[1], name)
    if os.path.lexists(dst): os.remove(dst)
    os.symlink(src, dst)
PYEOF
fi
echo "Installing the Hebrew transcription model (about 75 MB, one time)..."
"$PY" "$(cd "$(dirname "$0")" && pwd)/../scripts/asr.py" --install
echo "=== Setup finished ==="
