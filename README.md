# Pro-EditorX

Auto-cut 3–4 h Thai co-op gameplay recordings into a 30–40 min YouTube episode,
exported as `.fcpxml` + `.srt` for DaVinci Resolve (free) via
File > Import > Timeline.

## Install
Requires Python 3.11+ and ffmpeg/ffprobe on PATH.

```
pip install -e ".[dev,cuda]"   # Windows + NVIDIA: adds cuBLAS 12 + cuDNN 9
pip install -e ".[dev,mac]"    # macOS Apple Silicon: adds mlx-whisper
cp config.example.yaml config.yaml
```
Set `ANTHROPIC_API_KEY` in your environment.

## Use
Easiest: double-click **ProEditorX.bat** (Windows) or **ProEditorX.command** (Mac), or run
`proeditorx monitor`. The browser opens on http://127.0.0.1:8787 and everything is done there:
copy a folder of recordings into `inbox/`, click Start on the card that appears, follow the
progress, pick scenes with Claude, review (drag, drop, preview) and export for DaVinci.

Command line, same steps:
```
proeditorx doctor
proeditorx analyze ep01          # reads inbox/ep01/*.mkv|*.mp4 in filename order
```
Writes `work/ep01/` (probe, transcript, signals, candidates.json) and prints a
timing table. Re-running skips finished steps; `--force` redoes everything.

```
proeditorx select ep01 --dry-run   # cost estimate in THB, no API call
proeditorx select ep01 --target 35 # Claude picks the story -> work/ep01/edit.json
proeditorx run ep01                # analyze + select + export
```
No API key? Use a Claude Pro chat instead (copy-paste, 0 THB):
```
proeditorx select ep01 --manual    # run again after each pasted answer
```
It writes `work/ep01/manual/1_pass_a_prompt.txt`: paste it into claude.ai, save the
reply in `1_pass_a_answer.txt`, run again; same for `2_pass_b_*`.

Export the timeline for DaVinci Resolve (free):
```
proeditorx export ep01             # -> output/ep01.fcpxml + output/ep01.srt
```
In Resolve: File > Import > Timeline... > `ep01.fcpxml` (the recordings stay in
`inbox/ep01/`; nothing is re-encoded). Subtitles: File > Import > Subtitle... >
`ep01.srt`, then drag it onto the timeline at the start.

Select writes `edit.json` (segments to keep, in timeline order), `cost.json`
(tokens, USD, THB) and the raw model answers `select_a.json` / `select_b.json`.
Edit `presets/keywords_th.txt` to tune which Thai words boost a segment. See CLAUDE.md and PROGRESS.md.
