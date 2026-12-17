# PROGRESS

## Phase 0 — Setup
- [x] Folder layout, CLAUDE.md, README, config.example.yaml, .gitignore, pyproject
- [x] `proeditorx doctor`
- [ ] Config loader (config.yaml -> dataclass) + logging/timing helper

## Phase 1 — Analyze (local)
- [ ] Probe inputs (ffprobe), list audio tracks
- [ ] Extract mic/partner tracks (stream copy / no video re-encode)
- [ ] Thai transcript (faster-whisper; mlx-whisper on Mac if faster)
- [ ] Loudness peaks + silence detection (numpy)
- [ ] Prefilter -> work/<ep>/candidates.json (small)

## Phase 2 — Select (Claude API)
- [ ] Prompt template in prompts/
- [ ] One call per episode -> work/<ep>/edit.json; cost in THB
- [ ] Validate edit.json against target_minutes

## Phase 3 — Export
- [ ] edit.json -> output/<ep>.fcpxml (multi-file sources, no re-encode)
- [ ] output/<ep>.srt
- [ ] Verify import in DaVinci Resolve free (File > Import > Timeline)

## Phase 4 — Monitor
- [ ] FastAPI + plain HTML/JS UI; confirm before heavy jobs; progress view

## Phase 5 — Excitement
- [ ] Better excitement scoring (laughs, shouts, game events, co-op reactions)

## Phase 6 — Learning
- [ ] Learn from my final Resolve edits (compare exported vs. kept clips)
