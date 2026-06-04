# SPDX-License-Identifier: GPL-3.0-or-later
"""kifab — code-to-PCB pipeline for KiCad.

Public API:
    BoardConfig         — per-board configuration (size, layers, stackup, paths, …)
    SymbolLibrary       — resolve `Lib:Symbol` ids to KiCad symbol defs + pin geometry
    Sheet               — declarative sub-sheet builder -> .kicad_sch
    Root                — top-level hierarchical sheet builder -> .kicad_sch
"""
from __future__ import annotations

from .config import (
    AtopileConfig,
    BoardConfig,
    FabConfig,
    FreeroutingConfig,
    NetClass,
    StackupPreset,
    ZoneConfig,
)
from .pipeline import Pipeline
from .sch import Root, Sheet, SymbolLibrary

__all__ = [
    "AtopileConfig",
    "BoardConfig",
    "NetClass",
    "StackupPreset",
    "ZoneConfig",
    "FabConfig",
    "FreeroutingConfig",
    "Pipeline",
    "Root",
    "Sheet",
    "SymbolLibrary",
]

__version__ = "0.1.0"
