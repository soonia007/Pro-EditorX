"""Built-in exporter: FCPXML timeline + subtitles + coloured markers for DaVinci Resolve FREE."""
from __future__ import annotations

from pathlib import Path

from . import Exporter, register


@register
class FcpxmlExporter(Exporter):
    name = "fcpxml"
    description = "DaVinci Resolve (free): .fcpxml 1.10/1.9 + .srt + _emphasis.srt + _markers.edl + _youtube.txt"

    def export(self, ep: str, cfg: dict, force: bool = False):
        from ..export import export
        return export(ep, cfg, force=force)

    def outputs(self, ep: str, cfg: dict) -> list[Path]:
        out = cfg["paths"]["output"]
        files = [out / f"{ep}.fcpxml", out / f"{ep}.srt", out / f"{ep}_emphasis.srt", out / f"{ep}_markers.edl",
                 out / f"{ep}_youtube.txt", *sorted(out.glob(f"{ep}_fcpxml*.fcpxml"))[:1]]
        return [p for p in files if p.exists()]
