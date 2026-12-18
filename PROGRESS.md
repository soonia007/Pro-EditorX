# PROGRESS

## Phase 0 — Setup
- [x] Folder layout, CLAUDE.md, README, config.example.yaml, .gitignore, pyproject
- [x] `proeditorx doctor`
- [x] Config loader (config.yaml merged over defaults) + StepTimer

## Phase 1 — Analyze (local)  — `proeditorx analyze <ep> [--force] [--no-transcript]`
- [x] Inputs: inbox/<ep>/*.mkv|*.mp4, natural filename order = one episode
- [x] probe.json: duration, fps (rational), audio tracks per file, global offsets
- [x] Audio: one ffmpeg pass per file, files in parallel; video never mapped/decoded.
      OBS mode (mic_track/partner_track present): game + mic + partner tracks,
      whisper input = mic+partner mix. Else: track 1. Raw s16le mono in work/<ep>/audio/<i>/
- [x] transcript.json: faster-whisper batched + VAD (CUDA fp16 / CPU int8), mlx-whisper
      on Apple Silicon; per-file cache transcript.<i>.json; global + local time + file idx
- [x] signals.json: per-second RMS dB per track, voice peaks, bursts, long silences
- [x] candidates.json: 20–90 s chunks cut at speech pauses, score 0–1, keyword bonus
      (presets/keywords_th.txt), keeps ~33% (25–40%) of runtime, compact JSON
- [x] Timing table per step; every step cached (mtime-aware) unless --force
- [x] Tests: synthetic 2-min, 2-file, 3-track sample (tests/test_analyze.py)
- [x] Benchmark here (4-core CPU, no GPU): 1 h file -> audio 31 s, signals 0.2 s
- [x] Windows CUDA libs: `.[cuda]` extra + auto DLL path (cudalibs.py); doctor checks them
- [x] Real GPU: RTX 3070 Laptop 8 GB, 2.5 h file (1 track) -> total 1:39 (audio 9 s, whisper 1:29).
      4 h ~ 3 min: target (20 min) met
- [x] Fix: batched whisper gave ~30 s segments (without_timestamps default) -> now real timestamps
- [x] Quality profile (8 GB GPU): large-v3 (not turbo), beam 5, word timestamps, Thai prompt,
      VAD threshold 0.35, batch 8 with auto-halving on CUDA OOM; transcript cache keyed by model
- [x] Scoring: speech from word spans, talking speed (fast-talk), stricter bursts on 1-track files
- [x] large-v3 on RTX 3070 Laptop: 2.5 h file -> total 8:53 (whisper 8:42), 671 segs, 21.5k words.
      4 h ~ 14 min: within 20 min target. Stricter 1-track bursts: 1073 -> 149
- [x] User review of ep01 text found: prompt text leaking into transcript ("คุยกันเป็นกันเอง
      หัวเราะ 555"), repetition loops ("ความความ…", "โทษ โทษ…"), same sentence in 2 chunks.
      Fixed: no prompt (old one ignored), repetition_penalty 1.1, drop segments by Whisper's
      no_speech/logprob/compression rules, collapse loops (textclean.py), chunk text by word midpoint
- [x] Re-check ep01: prompt leak + loops gone, words clearly better (user: OK-ish)
- [x] Fix: Thai syllables cut at chunk edges (group sub-word tokens into phrases, never start
      on a vowel/tone mark), spaces between segments, collapse a long phrase said twice in a row.
      TEXT_VERSION in transcript/candidates: rule changes rebuild without re-transcribing
- [ ] Option: Thai fine-tuned Whisper (e.g. Thonburian) converted to CTranslate2 for better accuracy: 4 h episode end-to-end in ~20 min (whisper not benchmarked yet)
- [ ] Tune thresholds/keywords on a real episode: 1-track 'mixed' file gave 1073 bursts / 2.5 h (too many)
- [ ] Ask user to record OBS with separate tracks (1 all, 2 mic, 3 partner)
- [ ] mlx-whisper has no VAD: check hallucinations on long silences (Mac)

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
