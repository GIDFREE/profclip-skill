#!/bin/bash
# Builds profclip.skill (a zip of the skill folder) for upload in the Claude desktop app: Customize > Plugins > Add > Upload.
set -e
cd "$(dirname "$0")/plugins/profclip/skills"
OUT="${1:-$(cd ../../.. && pwd)/profclip.skill}"
rm -f "$OUT"
zip -q -r -X "$OUT" profclip -x '*/__pycache__/*' '*.pyc' '*/.DS_Store'
echo "$OUT"
