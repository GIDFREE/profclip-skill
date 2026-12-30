#!/bin/bash
# The ProfClip app: one window for the whole work. The setup puts a copy of this on the desktop.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
nohup python3 "$HOME/.claude/skills/profclip/scripts/project.py" app >/dev/null 2>&1 &
osascript -e 'tell application "Terminal" to close front window' >/dev/null 2>&1 &
