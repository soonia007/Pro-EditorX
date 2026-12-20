"""Pluggable exporters: turn work/<ep>/edit.json into something an editor opens.

Built in: "fcpxml" (DaVinci Resolve FREE via File > Import > Timeline). Choose with config
`export: {exporter: <name>}`; a plugin outside this package is named "package.module:ClassName".
Analyze and Select never import an exporter; everything goes through get_exporter(cfg).
See docs/exporters.md for the contract (inputs, outputs, how to add one).
"""
from __future__ import annotations

import importlib
from abc import ABC, abstractmethod
from pathlib import Path

REGISTRY: dict[str, type["Exporter"]] = {}


class Exporter(ABC):
    name: str = ""
    description: str = ""

    def available(self, cfg: dict) -> tuple[bool, str]:
        """Can it run on this machine now? (e.g. an API exporter needs the editor running)."""
        return True, ""

    @abstractmethod
    def export(self, ep: str, cfg: dict, force: bool = False):
        """Read work/<ep>/edit.json (+ probe.json, transcript.json, signals.json) and deliver the cut.
        Returns (StepTimer, info dict). info may hold "validate" = {"ok", "errors", "notes"}."""

    def outputs(self, ep: str, cfg: dict) -> list[Path]:
        """Files the user should see (Monitor's Export tab); none for an exporter that drives an app."""
        return []


def register(cls: type[Exporter]) -> type[Exporter]:
    REGISTRY[cls.name] = cls
    return cls


def get_exporter(cfg: dict) -> Exporter:
    name = str((cfg.get("export") or {}).get("exporter") or "fcpxml")
    if ":" in name:                                    # plugin: "package.module:ClassName"
        mod, cls = name.split(":", 1)
        obj = getattr(importlib.import_module(mod), cls)
        if not (isinstance(obj, type) and issubclass(obj, Exporter)):
            raise ValueError(f"{name} is not an Exporter subclass")
        return obj()
    from . import fcpxml  # noqa: F401  (registers the built-in exporter)
    if name not in REGISTRY:
        raise ValueError(f"unknown exporter {name!r} (available: {', '.join(sorted(REGISTRY))})")
    return REGISTRY[name]()
