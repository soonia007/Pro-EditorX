#!/bin/bash
# Double-click (macOS) to open the Pro-EditorX UI. Close this window to stop it.
cd "$(dirname "$0")"
[ -f config.yaml ] || cp config.example.yaml config.yaml
proeditorx ui || { echo; echo 'First time? Run here: pip install -e ".[dev,mac]"'; read -r -p "Press Enter"; }
