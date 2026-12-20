# Exporters (pluggable)

Analyze and Select only write `work/<ep>/edit.json`. Everything after that goes through one interface,
`proeditorx.exporters.Exporter`, chosen in `config.yaml`:

```yaml
export:
  exporter: fcpxml                          # built in
  # exporter: my_package.resolve:StudioExporter   # a plugin, loaded by import path
```

## Contract

```python
from proeditorx.exporters import Exporter, register

@register                       # only needed for exporters inside this package
class StudioExporter(Exporter):
    name = "resolve_studio"
    description = "Builds the timeline in DaVinci Resolve Studio through its API"

    def available(self, cfg):    # (ok, why): e.g. Resolve Studio running, scripting enabled
        return True, ""

    def export(self, ep, cfg, force=False):
        # read cfg["paths"]["work"] / ep / "edit.json" (+ probe.json, transcript.json, signals.json)
        # deliver the cut; return (StepTimer, info); info["validate"] = {"ok", "errors", "notes"} is optional
        ...

    def outputs(self, ep, cfg):  # files to list in Monitor's Export tab ([] for an app-driving exporter)
        return []
```

Inputs an exporter can rely on (all JSON in `work/<ep>/`):
- `edit.json`: `segments` in playback order (`f` file index, `ls`/`le` seconds in that file, `skip`,
  `beat`, `marker_color`, `title_th`, `reason`, `emphasis`), `title_th`, `thumbnail_idea_th`, `chapters`,
  `excitement` (per-episode switches)
- `probe.json`: source files (`name`, `dur`, `fps`, `w`, `h`, `audio`), the files are in `inbox/<ep>/`
- `transcript.json`, `signals.json`: for subtitles and the excitement layer
- Shared helpers: `export.timeline()` (frame-exact clips), `excite.plan()` (zoom/SFX/music/pacing),
  `subtitles.build()` (Thai SRT)

Used by: `proeditorx export`, `proeditorx run`, Monitor's Export button. Built in: `fcpxml`
(`exporters/fcpxml.py`, DaVinci Resolve FREE through File > Import > Timeline). The Resolve Studio
API/MCP exporter is not built: Resolve FREE has no scripting (CLAUDE.md).
