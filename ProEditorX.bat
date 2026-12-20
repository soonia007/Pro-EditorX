@echo off
rem Double-click to open the Pro-EditorX Monitor in your browser. Keep this window open; close it to stop.
title Pro-EditorX
cd /d "%~dp0"
echo Pro-EditorX: starting in %cd% ...
if not exist config.yaml copy config.example.yaml config.yaml >nul
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import os,sys,proeditorx.ui.server as m; p=os.path.normcase(os.path.abspath(m.__file__)); h=os.path.normcase(os.path.abspath('src')); print('   installed from: '+os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(m.__file__))))) if not p.startswith(h) else None; sys.exit(0 if p.startswith(h) else 3)" 2>nul
if errorlevel 1 (
  echo.
  echo Pro-EditorX is not installed from THIS folder yet ^(or the install is old^).
  echo Run this once here, then double-click ProEditorX.bat again:
  echo     powershell -ExecutionPolicy Bypass -File install.ps1
  echo.
  pause
  exit /b 1
)
"%PY%" -m proeditorx monitor
echo.
echo Pro-EditorX stopped. If you see an error above, send it to Claude.
pause
