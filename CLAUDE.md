# Pro-EditorX

**Read PROGRESS.md first.** Update it when a task is done.

## Goal
Local tool: auto-cut long gameplay recordings (3–4 h, 1–3 files per episode,
Thai speech, 2-player co-op) into an exciting 30–40 min YouTube episode, then
export a timeline (.fcpxml + .srt) that DaVinci Resolve FREE imports via
File > Import > Timeline. Resolve free has no scripting: NEVER use the Resolve API.

## Pipeline (one folder per episode: work/<ep>/)
1. Analyze (local, free): ffprobe -> one audio-only ffmpeg pass per file
   (OBS mic/partner tracks if present) -> whisper Thai transcript -> loudness
   peaks/bursts/silence -> prefilter -> work/<ep>/candidates.json
   Code: src/proeditorx/{media,transcribe,signals,candidates,analyze}.py
2. Select (Claude Pro chat by default, select_mode: manual; or Claude API): candidates.json -> edit.json
3. Export: edit.json -> output/<ep>.fcpxml + .srt + _markers.edl (coloured) + _youtube.txt;
   excitement layer (zoom/SFX/emphasis/music/pacing): excite.py, toggles in config `excitement:`
4. Monitor: `proeditorx monitor` (src/proeditorx/ui/): the user does everything from the browser

## Folders
- inbox/    raw recordings (input, never modified)
- work/     per-episode intermediates (audio, transcript, candidates, edit)
- output/   final .fcpxml + .srt for Resolve
- presets/  games/<game>.yaml, learnings.md (injected into the story prompt), sfx, music, fixes
- prompts/  Claude prompt templates
- docs/     design notes, formats (fcpxml, edit.json schema)
- src/proeditorx/  package code; tests/ pytest

## Stack
Python 3.11+, ffmpeg/ffprobe, faster-whisper (CUDA on Windows; on Mac use
mlx-whisper if faster than CPU), numpy, anthropic SDK, FastAPI + plain HTML/JS.
Must run on Windows (NVIDIA) AND macOS (Apple Silicon).

## Rules
- pathlib only; no hard-coded paths; no OS-specific shell tricks.
- All settings in config.yaml (copy from config.example.yaml). Never commit it.
- API key only from env ANTHROPIC_API_KEY.
- Every step is resumable: skip if its output exists, unless --force.
- Log elapsed time per step.
- Never re-encode video (exception: 480p preview proxies in work/<ep>/proxy, never exported).
  Audio: stream-copy or extract track only. Long steps call runctl.check() (Cancel).
- Keep files Claude reads small (compact JSON, trimmed text, no raw transcripts
  in prompts beyond what selection needs).
- Select: Pass A rates chunks with claude_model_fast; ONE claude_model_smart call per episode
  builds the story. Code (not Claude) enforces timing rules.
- Show cost estimate in THB (thb_per_usd) for API steps.
- prompts/select_chunk.md and select_story.md are the user's own text: keep them verbatim;
  schemas (SCHEMA_A/B, BEATS) in select.py must match their output formats.

## Commands
- `pip install -e ".[dev,cuda]"` (Win/NVIDIA) or `".[dev,mac]"` (Mac), then `proeditorx doctor`
- `proeditorx analyze <ep> [--force] [--no-transcript]`
- `proeditorx select <ep> [--target 35] [--dry-run] [--force] [--manual|--api]`; `proeditorx run <ep>`
  (default from select_mode = manual: copy-paste through a Claude Pro chat; the user has no API key)
- `proeditorx export <ep>` -> output/ (.fcpxml 1.10 + _fcpxml1.9, .srt, _markers.edl, _youtube.txt);
  `proeditorx validate <ep>`; `run` = analyze + select + export. DaVinci steps: docs/davinci_import.md
- `proeditorx monitor` (ProEditorX.bat/.command): 127.0.0.1:8787 · `thai-model` · `--game <preset>`
- install.ps1 / install.sh (.venv); exporters are pluggable (docs/exporters.md)
- `pytest` (needs ffmpeg; builds a synthetic sample; Claude calls use a fake client)
