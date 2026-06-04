# SPDX-License-Identifier: GPL-3.0-or-later
"""BoardConfig — per-board configuration.

Everything the three source pipelines used to hard-code (board size, layer
count, stackup, net classes, file paths, freerouting args, fab preset) lives
here so the generic pipeline stays board-agnostic. A board repo constructs one
`BoardConfig` and hands it to the pipeline.
"""

from __future__ import annotations

import uuid as _uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class StackupPreset(Enum):
    """Named PCB stackups understood by `kifab.board.init`."""

    TWO_LAYER_1MM6 = "two_layer_1mm6"          # generic 2-layer 1.6 mm
    FOUR_LAYER_JLC04161H = "four_layer_jlc04161h"  # JLC04161H-3313 4-layer 1.6 mm

    @property
    def copper_layers(self) -> list[str]:
        if self is StackupPreset.TWO_LAYER_1MM6:
            return ["F.Cu", "B.Cu"]
        return ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


@dataclass
class NetClass:
    """A KiCad net class. Widths/clearances in mm."""

    name: str
    clearance: float = 0.15
    track_width: float = 0.2
    via_dia: float = 0.6
    via_drill: float = 0.3
    diff_pair_width: float = 0.0   # 0 = not a diff-pair class
    diff_pair_gap: float = 0.0
    nets: tuple[str, ...] = ()


DEFAULT_NETCLASSES: tuple[NetClass, ...] = (
    NetClass("Default", clearance=0.15, track_width=0.2, via_dia=0.6, via_drill=0.3),
)


@dataclass
class FreeroutingConfig:
    passes: int = 15
    threads: int = 0           # 0 = auto
    jar: Path | None = None    # explicit JAR; else `freerouting` on PATH or $KIFAB_FREEROUTING_JAR
    timeout_s: int = 300


@dataclass
class FabConfig:
    preset: str = "jlcpcb"     # fab-house preset; KiKit subcommand name (jlcpcb, pcbway, ...)
    backend: str = "auto"      # "auto" (KiKit if importable, else kicad-cli) | "kikit" | "kicad-cli"
    gerber_layers: tuple[str, ...] = ()   # kicad-cli backend only; empty -> stackup copper + tech
    no_x2: bool = True         # JLCPCB wants classic RS-274X


@dataclass
class AtopileConfig:
    """Use atopile as the capture frontend instead of kifab's sheet specs.

    kifab runs `ato build -b <target>` in `project_dir`, ingests the populated
    `layouts/<target>/<target>.kicad_pcb`, then stamps geometry + runs its own
    placement/routing/finish/fab. atopile owns capture + footprints + BOM.
    """

    project_dir: Path                 # dir containing ato.yaml
    target: str = "default"           # ato build target (-b)
    ato_bin: str = "ato"              # atopile CLI on PATH
    build_args: tuple[str, ...] = ()  # extra args appended to `ato build`

    def __post_init__(self) -> None:
        self.project_dir = Path(self.project_dir)


@dataclass
class ZoneConfig:
    """Copper-pour / thermal-relief + GND-stitch + gap-fill parameters.

    Consolidates the magic numbers the three boards hard-coded into one place.
    """

    # Pour / thermal relief
    min_thickness: float = 0.2
    local_clearance: float = 0.25
    thermal_gap: float = 0.3
    thermal_spoke: float = 0.4
    gnd_net: str = "GND"
    default_pad_connection: str = "thermal"           # "thermal" | "full" — zone-wide default
    full_connect_refs: frozenset[str] = frozenset()   # refs forced to solid even if default is thermal
    edge_inset: float = 0.3                            # pour inset from board edge
    island_area_mm2: float = 4.0                       # min retained GND island

    # GND stitching vias
    gnd_via_grid: float = 0.0                          # 0 = no stitch grid; else pitch (mm)
    gnd_via_diam: float = 0.6
    gnd_via_drill: float = 0.3
    gnd_via_rad: float = 0.3                            # clearance-check radius
    gnd_via_clr: float = 0.2
    gnd_via_keepout: float = 2.0                        # inset from edge for the via grid

    # Gap-fill (post-autoroute repair of stranded connections)
    gapfill_track: float = 0.3
    gapfill_clearance: float = 0.15
    gapfill_end_margin: float = 0.2                    # ignore obstacles within this of an endpoint
    gapfill_passes: int = 6


@dataclass
class BoardConfig:
    """Single source of truth for one board."""

    # Identity --------------------------------------------------------------
    project: str                     # slug for deterministic UUIDs, e.g. "autofeeder"
    project_name: str                # KiCad project name (matches .kicad_pro stem)
    root_uuid: str                   # stable root-schematic UUID
    company: str = ""
    rev: str = "0.1"
    date: str = "2026-01-01"

    # Geometry --------------------------------------------------------------
    board_w: float = 100.0
    board_h: float = 100.0
    stackup: StackupPreset = StackupPreset.TWO_LAYER_1MM6
    board_thickness: float = 1.6

    # Electrical ------------------------------------------------------------
    netclasses: tuple[NetClass, ...] = DEFAULT_NETCLASSES
    zone: ZoneConfig = field(default_factory=ZoneConfig)

    # Tooling ---------------------------------------------------------------
    freerouting: FreeroutingConfig = field(default_factory=FreeroutingConfig)
    fab: FabConfig = field(default_factory=FabConfig)
    # Capture frontend: None -> kifab declarative sheets; set -> atopile.
    atopile: "AtopileConfig | None" = None

    # Paths -----------------------------------------------------------------
    repo_root: Path = field(default_factory=Path.cwd)
    sch_path: Path | None = None     # generated .kicad_sch (root)
    pcb_path: Path | None = None     # generated .kicad_pcb
    fab_dir: Path | None = None      # fabrication output dir
    work_dir: Path | None = None     # scratch (dsn/ses)
    project_symbol_libs: tuple[Path, ...] = ()   # project-local *.kicad_sym
    footprint_dirs: tuple[Path, ...] = ()        # project *.pretty dirs (searched before stock)

    def __post_init__(self) -> None:
        self.repo_root = Path(self.repo_root)
        if self.sch_path is None:
            self.sch_path = self.repo_root / f"hardware/kicad/{self.project_name}.kicad_sch"
        if self.pcb_path is None:
            self.pcb_path = self.repo_root / f"hardware/kicad/{self.project_name}.kicad_pcb"
        if self.fab_dir is None:
            self.fab_dir = self.repo_root / "fabrication"
        if self.work_dir is None:
            self.work_dir = self.fab_dir
        self.sch_path = Path(self.sch_path)
        self.pcb_path = Path(self.pcb_path)
        self.fab_dir = Path(self.fab_dir)
        self.work_dir = Path(self.work_dir)
        self.project_symbol_libs = tuple(Path(p) for p in self.project_symbol_libs)
        self.footprint_dirs = tuple(Path(p) for p in self.footprint_dirs)

    # ----------------------------------------------------------------------
    def uid(self, seed: str) -> str:
        """Deterministic UUID namespaced by project slug (reproducible regen)."""
        return str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"{self.project}/{seed}"))
