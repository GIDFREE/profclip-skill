#!/bin/bash
# Prints the version; fails if the skill and the plugin manifest do not carry the same one.
set -e
cd "$(dirname "$0")"
A=$(sed -n "s/^VERSION = '\(.*\)'.*/\1/p" plugins/profclip/skills/profclip/scripts/project.py)
B=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' plugins/profclip/.claude-plugin/plugin.json)
[ -n "$A" ] && [ "$A" = "$B" ] || { echo "version mismatch: project.py $A, plugin.json $B" >&2; exit 1; }
echo "$A"
