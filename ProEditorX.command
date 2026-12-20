#!/bin/bash
# Double-click (macOS) to open the Pro-EditorX Monitor. Keep this window open; close it to stop.
cd "$(dirname "$0")" || exit 1
echo "Pro-EditorX: starting in $(pwd) ..."
[ -f config.yaml ] || cp config.example.yaml config.yaml
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
if ! "$PY" -c "import os,sys,proeditorx.ui.server as m; p=os.path.normcase(os.path.abspath(m.__file__)); h=os.path.normcase(os.path.abspath('src')); print('   installed from: '+os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(m.__file__))))) if not p.startswith(h) else None; sys.exit(0 if p.startswith(h) else 3)" 2>/dev/null; then
  echo 'Not installed from THIS folder yet (or old). Run once here: bash install.sh'
  read -r -p "Press Enter"; exit 1
fi
"$PY" -m proeditorx monitor
read -r -p "Pro-EditorX stopped. Press Enter"
