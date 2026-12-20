#!/usr/bin/env bash
# Pro-EditorX installer for macOS (Apple Silicon) and Linux. Run in this folder:  bash install.sh
# Sets up Python 3.11+ in .venv, installs Pro-EditorX (+ mlx-whisper on Apple Silicon),
# creates config.yaml, checks ffmpeg, runs `proeditorx doctor`. Safe to run again (updates).
set -euo pipefail
cd "$(dirname "$0")"
echo "== Pro-EditorX: ติดตั้ง / อัปเดต =="

# 1. Python 3.11+
PY=""
for c in python3.12 python3.13 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "ไม่พบ Python 3.11 ขึ้นไป: ติดตั้งด้วย  brew install python@3.12  แล้วรันสคริปต์นี้อีกครั้ง"
  exit 1
fi
echo "Python: $(command -v "$PY")"

# 2. .venv + packages
if [ ! -x .venv/bin/python ]; then
  echo "สร้าง .venv ..."
  "$PY" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
EXTRA="dev"
if [ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ]; then EXTRA="dev,mac"; fi
.venv/bin/python -m pip install -e ".[$EXTRA]"

# 3. config.yaml
if [ ! -f config.yaml ]; then cp config.example.yaml config.yaml; echo "สร้าง config.yaml แล้ว"; fi

# 4. ffmpeg
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    read -r -p "ไม่พบ ffmpeg: ติดตั้งด้วย Homebrew เลยไหม? (y/N) " ans
    if [ "${ans:-n}" = "y" ]; then brew install ffmpeg; fi
  else
    echo "ต้องมี ffmpeg ก่อนใช้งาน: ติดตั้ง Homebrew (https://brew.sh) แล้ว  brew install ffmpeg"
  fi
fi

# 5. doctor
echo
.venv/bin/proeditorx doctor || true
echo
echo "เสร็จแล้ว: ดับเบิลคลิก ProEditorX.command (หรือรัน  .venv/bin/proeditorx monitor)"
