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
- [x] Thai fine-tuned Whisper: see Phase 3 subtitle text pass (`proeditorx thai-model`)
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
- [x] Subtitles v2 (user: words wrong / not matching in real use): src/proeditorx/subtitles.py
      text from Whisper's sentence (no spaces inside words such as "อั นนี้"), lines cut at real Thai
      word boundaries (PyThaiNLP newmm, <= 42 chars), every word timed from the word pieces by character
      position (scaled when cleaning changed the text), never split inside one Whisper piece, readable
      minimum duration; presets/subtitle_fixes.txt ("wrong => right", applied at export, no re-analysis)
- [x] Optional Thai text pass: `proeditorx thai-model` converts Thonburian Whisper
      (biodatlab/whisper-th-large-v3-combined, WER 6.59 CV13 per its README) to CTranslate2 and sets
      thai_text_model; analyze then re-reads each speech window (<= 25 s) with it, text only (the model is
      trained without timestamps), large-v3 keeps the timing; candidates/Claude get the better text too;
      cached per file, large-v3 results reused. Not run here (huggingface.co blocked in this sandbox):
      the conversion and real Thai accuracy still need a run on the user's PC
- [x] DaVinci Resolve free: user reports the FCPXML 1.10 timeline imports and clips link normally (2026-12-19)
- [ ] Still to confirm in DaVinci: subtitle sync, EDL marker colours, audio tracks of an OBS 3-track file

## Phase 4 — Monitor — `proeditorx monitor` (or double-click ProEditorX.bat / ProEditorX.command)
- [x] FastAPI + one plain HTML/JS/CSS page, no build step (src/proeditorx/ui/), Thai, dark theme,
      http://127.0.0.1:8787, always bound to 127.0.0.1, opens the browser once the server answers;
      POSTs from another site's Origin refused; `proeditorx ui` kept as an alias
- [x] Background worker, one job at a time; status over SSE (/api/events, 1 s, only on change)
- [x] Inbox: browser polls inbox/ every 5 s; a never-started episode shows "พบไฟล์ใหม่: <ep>
      (n ไฟล์, h:mm:ss) เริ่มเลยไหม?" with Start / Later (Later remembered in work/_monitor.json);
      files still being copied (.part or changed < 10 s ago) are shown but cannot start yet;
      nothing heavy starts without a click
- [x] Run: Analyze -> Select -> Export with status, %, elapsed, ETA (expected step times from
      work/_timings.json, learnt after every run per footage hour / per Whisper model; Whisper reports
      real progress), last 20 log lines, Cancel (runctl: checked between steps, between Whisper
      segments, while ffmpeg runs (killed), between Claude calls; finished outputs kept)
- [x] Resume after a crash: work/<ep>/_run.json while a job runs; left over -> "งานค้างจากครั้งก่อน"
      card with a resume button (steps skip what is done)
- [x] Cost: tokens + THB per episode and for this month from every cost.json ("at" time per call)
- [x] Review: scenes with start on the cut, length, beat colour, title_th, note_th; keep/drop
      switch; drag to reorder (HTML5 drag and drop, saved to edit.json; chapters and clip names follow
      the new order); "+" adds back a dropped clip in time order without overlaps; total updates live,
      red outside the target; preview in an HTML5 player (mp4 direct with Range requests, .mkv or an
      undecodable file -> 480p H.264 proxy of that scene made on demand in work/<ep>/proxy/,
      preview only, never exported)
- [x] Export with the edited list -> output paths + Open folder + validate result
- [x] Tests: tests/test_monitor.py (progress/ETA, timings, cost, ffmpeg cancel, inbox, crash card,
      SSE, cancel + resume, reorder/add back/export order, preview direct + proxy + Range);
      Chromium walk-through of every screen with no JS errors (found and fixed: a sticky header
      covering rows, a fast-job race between the start reply and SSE, the player resetting on edits)
- [ ] Safari (WebKit) not tested here (only Chromium available); standard APIs only (EventSource,
      HTML5 drag and drop, <video>, fetch)
- [x] Preview of clips that were cut out (Review > add-back list > play), proxy for .mkv

## Phase 5 — Excitement layer (src/proeditorx/excite.py; config `excitement:`, per-episode switches in Review)
- [x] Zoom punch-in 110-120 % at voice peaks / bursts inside kept scenes (bursts first, >= 8 s apart):
      FCPXML scale keyframes (0.2 s in, hold, ease out, clip-local times) and/or "ZOOM" markers
      (`zoom.mode`: transform | markers | both, default both). DTD-valid in 1.9 and 1.10
- [ ] Zoom in DaVinci free: keyframes kept or dropped? -> then set zoom.mode (docs/davinci_import.md §6)
- [x] SFX: presets/sfx_map.yaml (scare->boom, fail->bruh, funny->laugh, Thai fail words); one per scene,
      >= 15 s apart; "SFX: <name>" markers; sound placed on audio lane -1 (-6 dB) when presets/sfx/<name>.*
      exists (sound/music files are git-ignored)
- [x] Emphasis subtitles: Select asks Claude for up to 4 key words per scene (`emphasis_th`, optional field,
      request appended by code, user prompt untouched); export writes <ep>_emphasis.srt with max 2 words
      per line in [brackets]; fallback words from keywords_th.txt
- [x] Music mood per chapter (calm/tense/epic/funny, from the beats' durations) as "MUSIC" markers;
      `place_tracks: true` puts presets/music/<mood>/ tracks on lane -2 at -20 dB, cut to the chapter
- [x] Pacing: > 20 s with no speech (word timestamps) and no peak/burst on the cut -> "JUMP CUT?" markers,
      listed in Review with a preview button
- [x] Toggles: config.yaml defaults + edit.json `excitement` per episode (Monitor Review panel with counts);
      excitement.json written at export; EDL colours: ZOOM pink, SFX lemon, MUSIC sky, JUMP CUT rose
- [x] validate also checks the extra audio lane clips; tests/test_excite.py + Monitor toggle API test

## Phase 6 — Learning loop, game presets, packaging
- [ ] `proeditorx learn <ep> --retention <file.csv>`: waiting for a sample YouTube Studio
      audience-retention export to confirm its columns (asked the user before coding the parser)
- [x] presets/learnings.md (learnings.py): "- [topic] rule (ep, date)", newest first, max 40, a new rule
      replaces one with the same topic or the same text (numbers ignored); appended by code to the
      story prompt (user prompt untouched); merge tested
- [x] Game presets presets/games/<game>.yaml (games.py): title, description, target_minutes, keywords,
      beat meanings, marker colours; subnautica2.yaml + minecraft_horror.yaml; `--game` on analyze /
      select / export / run (kept in work/<ep>/episode.json, config `game:` default); Monitor dropdown;
      effects: game keywords in the analysis score, beat meanings appended to both Claude prompts,
      game target length (unless --target), marker colours at export; presets validated
- [x] install.ps1 (Windows, UTF-8 BOM for PowerShell 5.1) / install.sh (Mac): Python 3.11+ in .venv,
      `.[dev,cuda]` when nvidia-smi finds a GPU / `.[dev,mac]` on Apple Silicon, config.yaml, ffmpeg check
      (offers winget / brew), doctor. install.sh run end to end in a fresh clone here; install.ps1
      parsed with PowerShell 7.4 (Windows-only steps not run here). Launchers use .venv when present.
      README quick start in Thai. doctor: API key not needed in Claude Pro mode
- [x] Pluggable exporters (exporters/): Exporter interface (available / export / outputs), registry,
      config `export.exporter` (built-in "fcpxml" or a plugin "module:Class"); CLI, `run` and Monitor
      go through get_exporter; contract in docs/exporters.md; no Resolve Studio exporter built
- [ ] Learn from my final Resolve edits (compare exported vs. kept clips)
