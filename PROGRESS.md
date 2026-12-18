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

## Phase 2 — Select (Claude API) — `proeditorx select <ep> [--target 35] [--dry-run] [--force]`
- [x] prompts/select_chunk.md (Pass A) and prompts/select_story.md (Pass B, {target_min}/{target_max})
- [x] Pass A (claude_model_fast): candidates in ~10 chunks, first call alone (writes the prompt
      cache), rest in parallel, max 5 at once -> id, keep 0-10, beat, title_th (select_a.json)
- [x] Pass B (claude_model_smart, one streamed call, effort high, server-side refusal fallback):
      all Pass A ratings + full txt of keep >= 5 only -> title, summary, segments (select_b.json)
- [x] Prompt caching on system prompts; JSON forced by output_config json_schema; validated
      (jsonschema + id/range checks in code); invalid -> one retry with the error, then fail
- [x] Post-check in code: clamp to candidate, one hook_cold_open first (capped at the last pause
      before 25 s), rest chronological, cuts snapped to a speech pause within 1.5 s (word gaps
      >= 0.25 s), 0.4 s handles, overlaps merged, total forced into target (drop weakest /
      add best unused keep >= 5), warnings in edit.json
- [x] cost.json: tokens (input, output, cache write/read) and USD + THB per call; written even
      if a later call fails; `history` keeps earlier runs
- [x] --dry-run: offline token/cost estimate, no API call, no key needed
- [x] `proeditorx run <ep>` = analyze + select (export joins in Phase 3)
- [x] Resumable: edit.json reused if newer than candidates.json and same target; Pass A
      reused when only the target changes
- [x] Tests with a fake client (tests/test_select.py): parallel cap, caching/schema/fallback
      params, keep >= 5 filter, retry, chronology, no overlaps, snap + handles, target fit, dry-run
- [x] `--manual`: Claude Pro chat (claude.ai) by copy-paste, no API key, 0 THB. Writes
      work/<ep>/manual/1_pass_a_prompt.txt and 2_pass_b_prompt.txt; the pasted reply is parsed
      leniently (code fences, text around the JSON), validated, and a fix_*.txt is written for a
      bad answer; then the same post-check -> edit.json. Pass A is one message (not ~10)
- [x] First real run on ep01 (--manual, Claude Pro): 52 candidates -> Pass B 40 segments ->
      post-check 33 segments (touching clips merged), 34.8 min, 2 cuts not near a pause (needs ANTHROPIC_API_KEY): check cost vs estimate and the story
- [ ] Tune prompts after reviewing the first edit.json

## Phase 3 — Export — `proeditorx export <ep> [--force]`, `proeditorx validate <ep>`; `run` = analyze + select + export
- [x] output/<ep>.fcpxml: project "<ep>_cut", format = source fps as a rational (60, 59.94 = 60000/1001,
      30, 29.97 = 30000/1001; odd ffprobe values snapped), every time on a frame, 1-3 source files as
      assets with absolute file URLs (media-rep), all audio tracks kept (audioSources = streams);
      nothing rendered/re-encoded
- [x] FCPXML 1.10 (default, `export.fcpxml_version`) + the same timeline as 1.9 in <ep>_fcpxml1.9.fcpxml.
      Both validated against Apple's FCPXML 1.9/1.10 DTDs (from the CommandPost project) with
      29.97 + 59.94 fps sources and a 3-track OBS file. Which one DaVinci imports cleanly: not yet
      confirmed on a real DaVinci (docs/davinci_import.md has a place to note it)
- [x] Markers at each scene start: FCPXML marker name = beat + title_th, note = note_th (FCPXML has
      no colour attribute) + <ep>_markers.edl with Resolve colours from marker_color: use the EDL
- [x] <ep>.srt: word timestamps re-timed to the cut, text outside kept scenes dropped, every line
      <= 42 characters (split at a space or a safe Thai position, time shared by length), no line
      across a cut, Thai words kept whole, 6 s cap, UTF-8 BOM
- [x] <ep>_youtube.txt: title, thumbnail idea, chapters re-timed to the real cut (00:00 first, >= 10 s)
- [x] `validate`: re-parses the fcpxml independently: total = clips = sequence duration, no gaps or
      overlaps, no clip past its source, frames, markers inside clips, audio tracks vs probe,
      scenes vs edit.json, files exist, SRT times/42 chars; export runs it too; exit 1 on problems
- [x] docs/davinci_import.md: import timeline, relink media, subtitles (+ Thai font), markers, fixes
- [x] Earlier: first real export (ep 01, mkv + mp4, 31 clips, 38.2 min); IndexError on a mid-word
      scene start fixed; Pass B story prompt output (colours, chapters, structure warnings)
- [ ] Verify in DaVinci Resolve free on ep 01: which FCPXML version imports cleanly, media links,
      cut points, audio tracks (1-track mixed + OBS 3-track), subtitle sync, EDL marker colours,
      timeline start 00:00:00:00

## Phase 4 — UI — `proeditorx ui` (or double-click ProEditorX.bat / ProEditorX.command)
- [x] FastAPI + one plain HTML/JS page (src/proeditorx/ui/), Thai labels, localhost only
      (POSTs from another site's Origin refused), opens the browser
- [x] Episodes list with stage dots; new episode; add videos by drag-drop/upload (streamed to
      inbox/<ep>/) or "open folder"; file list with durations
- [x] Analyze with a confirm dialog (GPU minutes estimate from the RTX 3070 timings, optional redo)
- [x] Select: API mode (cost estimate in THB + confirm) or Claude Pro mode (copy prompt, open
      claude.ai, paste answer, validated in place, fix message on a bad answer, reset); export
      starts by itself after the last answer
- [x] Review: title, summary, warnings, segment table; untick = skip (edit.json "skip"; export
      leaves it out); live total
- [x] Export + Resolve import steps + open output folder; "Run all" = analyze -> select -> export
- [x] One job at a time, live log + step table (polling); settings (target length, whisper model,
      select mode) saved into config.yaml keeping its comments
- [x] Tests: tests/test_ui.py (API, full Claude Pro flow, upload, skip, origin check); checked in
      Chromium (Playwright) end to end, no JS errors
- [x] Redesign: modern dark UI (stepper, stat tiles, episode composition bar by role, toggle
      switches, guided 4-step Claude Pro card, toasts, floating job dock, settings sheet)
- [x] Scene selection defaults to Claude Pro (select_mode: manual) in the UI and the CLI;
      `--api` or select_mode: api for the Claude API
- [x] Step 3 has a Claude Pro | Claude API switch (both modes usable; Pro is the default);
      API mode without a key shows how to set it and keeps the start button off
- [x] Claude Pro step 1 in rounds of <= select.manual_batch (50) clips; a partial answer is
      kept and the next text asks only for the missing clips (fixes "78 clips, JSON had 52");
      ratings tied to the candidates' signature, so a new analysis starts step 1 over
- [x] Refresh / "start step 1 over" buttons; analyzed clip list in step 2 (time, length, sound
      score, tags, transcript, Claude keep/title, "in episode"), with filters
- [ ] Cancel a running job; video preview of a segment in the browser

## Phase 5 — Excitement
- [ ] Better excitement scoring (laughs, shouts, game events, co-op reactions)

## Phase 6 — Learning
- [ ] Learn from my final Resolve edits (compare exported vs. kept clips)
