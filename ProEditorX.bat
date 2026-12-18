@echo off
rem Double-click to open the Pro-EditorX UI in your browser. Close this window to stop it.
cd /d "%~dp0"
if not exist config.yaml copy config.example.yaml config.yaml >nul
proeditorx ui
if errorlevel 1 (
  echo.
  echo Pro-EditorX did not start. First time? Run in this folder:  pip install -e ".[dev,cuda]"
  pause
)
