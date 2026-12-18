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
```
proeditorx doctor
proeditorx analyze ep01          # reads inbox/ep01/*.mkv|*.mp4 in filename order
```
Writes `work/ep01/` (probe, transcript, signals, candidates.json) and prints a
timing table. Re-running skips finished steps; `--force` redoes everything.

```
proeditorx select ep01 --dry-run   # cost estimate in THB, no API call
proeditorx select ep01 --target 35 # Claude picks the story -> work/ep01/edit.json
proeditorx run ep01                # analyze + select
```
Select writes `edit.json` (segments to keep, in timeline order), `cost.json`
(tokens, USD, THB) and the raw model answers `select_a.json` / `select_b.json`.
Edit `presets/keywords_th.txt` to tune which Thai words boost a segment. See CLAUDE.md and PROGRESS.md.
