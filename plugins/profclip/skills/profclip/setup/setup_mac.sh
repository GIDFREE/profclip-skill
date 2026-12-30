#!/bin/bash
# ProfClip one-time setup (Mac). Uses Homebrew for Python and ffmpeg.
set -e
# the ProfClip window shows the setup while it runs, before there is Python; Claude follows it with: setup_mac.sh wait
PCS="$HOME/.profclip/status"; STEP=1; WIN=$RANDOM$RANDOM; HERE="$(cd "$(dirname "$0")" && pwd)"; mkdir -p "$PCS"
if [ "$1" = wait ]; then                                       # until the step changes or the setup ends, three minutes at most
  OLD=$(cat "$PCS/setup.txt" 2>/dev/null || true); NOW=$OLD
  for _ in $(seq 36); do case "$NOW" in "setup "*) ;; *) break;; esac; [ "$NOW" = "$OLD" ] || break; sleep 5; NOW=$(cat "$PCS/setup.txt" 2>/dev/null || true); done
  echo "SETUP=$NOW of 5"; exit 0
fi
status() { echo "profclip({\"kind\":\"$1\",\"step\":$STEP,\"window\":1$WIN})" > "$PCS/status.tmp"; mv -f "$PCS/status.tmp" "$PCS/status.js"; echo "$1 $STEP" > "$PCS/setup.txt"; }
step() { STEP=$1; status setup; }
trap 'if [ $? = 0 ]; then status ready; else status setup_failed; fi' EXIT
cp "$HERE/../assets/status/status.html" "$PCS/"; status setup; open "$PCS/status.html" >/dev/null 2>&1 || true
echo "=== ProfClip one-time setup (Mac) ==="
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is needed: install it from https://brew.sh (one command), then run this again."; exit 1
fi
command -v python3 >/dev/null 2>&1 || brew install python
step 2
command -v ffmpeg >/dev/null 2>&1 || brew install ffmpeg
PY=$(command -v python3)
step 3
echo "Installing Python packages..."
"$PY" -m pip install --upgrade pip --break-system-packages 2>/dev/null || "$PY" -m pip install --upgrade pip
"$PY" -m pip install numpy opencv-python-headless pillow python-pptx sherpa-onnx pymupdf python-bidi playwright truststore --break-system-packages 2>/dev/null \
  || "$PY" -m pip install numpy opencv-python-headless pillow python-pptx sherpa-onnx pymupdf python-bidi playwright truststore
step 4
# the card designer uses Chrome if it is on the Mac, else its own browser (about 150 MB)
[ -d "/Applications/Google Chrome.app" ] || "$PY" -m playwright install chromium
step 5
echo "Installing the Hebrew transcription model (about 75 MB, one time)..."
"$PY" "$HERE/../scripts/asr.py" --install
echo "Optional: for .pptx slides install LibreOffice (brew install --cask libreoffice), or export the slides as PDF."
echo "=== Setup finished ==="
