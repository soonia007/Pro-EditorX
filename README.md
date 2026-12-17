# Pro-EditorX

Auto-cut 3–4 h Thai co-op gameplay recordings into a 30–40 min YouTube episode,
exported as `.fcpxml` + `.srt` for DaVinci Resolve (free) via
File > Import > Timeline.

## Install
Requires Python 3.11+ and ffmpeg/ffprobe on PATH.

```
pip install -e .[dev]          # Windows + NVIDIA: CUDA via faster-whisper
pip install -e .[dev,mac]      # macOS Apple Silicon: adds mlx-whisper
cp config.example.yaml config.yaml
```
Set `ANTHROPIC_API_KEY` in your environment.

## Use
```
proeditorx doctor
```
Put recordings in `inbox/`; results land in `output/`. See CLAUDE.md and PROGRESS.md.
