#!/bin/bash
# ProfClip - lecture video editing for Claude. Double-click to install.
cd "$(dirname "$0")"
echo; echo "  ProfClip - lecture video editing for Claude"; echo "  ==========================================="; echo
echo "  1/3  Claude Code"
export PATH="$HOME/.local/bin:$PATH"
if command -v claude >/dev/null 2>&1; then echo "       already installed"; else echo "       installing..."; curl -fsSL https://claude.ai/install.sh | bash; fi
echo; echo "  2/3  The ProfClip skill"
DEST="$HOME/.claude/skills/profclip"
SRC="files/plugins/profclip/skills/profclip"; [ -d "$SRC" ] || SRC="../plugins/profclip/skills/profclip"   # the package, or the repository
rm -rf "$DEST"; mkdir -p "$HOME/.claude/skills"; cp -R "$SRC" "$DEST"
echo "       installed in $DEST"
echo; echo "  3/3  Video tools and the transcription model (one time, a few hundred MB)"
if ! bash "$DEST/setup/setup_mac.sh"; then echo; echo "  Setup stopped - see the message above."; read -n1 -p "  Press any key"; exit 1; fi
cp "$DEST/setup/ProfClip.command" "$HOME/Desktop/ProfClip.command" && chmod +x "$HOME/Desktop/ProfClip.command"
echo; echo "  Done. To edit a lecture: double-click ProfClip on the desktop,"
echo "  choose the folder from the studio and write what to do."
echo "  The first time, sign in to your Claude account when asked."
echo "  Opening ProfClip now..."; (nohup python3 "$DEST/scripts/project.py" app >/dev/null 2>&1 &)
echo; read -n1 -p "  Press any key to close"
