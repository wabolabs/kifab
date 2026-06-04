# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture frontends — how a board's circuit becomes a populated KiCad board.

Two are provided:

  * **KifabFrontend** — kifab's declarative Python sheet specs -> `.kicad_sch` ->
    fresh board + netlist-driven footprint population. Supports ERC.
  * **AtopileFrontend** — runs `ato build` and ingests atopile's populated
    `layouts/<target>/<target>.kicad_pcb`, then stamps kifab geometry. atopile
    validates at compile time, so there is no separate ERC step.

Both leave a populated board (footprints + nets, kifab geometry) at
`cfg.pcb_path`; everything downstream (placement, routing, finishing, DRC, fab)
is frontend-agnostic.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable, Protocol

from .config import AtopileConfig, BoardConfig


class Frontend(Protocol):
    name: str

    def prepare(self, cfg: BoardConfig) -> None:
        """Produce a populated board (+ kifab geometry) at cfg.pcb_path."""

    def erc(self, cfg: BoardConfig):
        """Return a verify.CheckResult, or None if the frontend has no ERC."""


class KifabFrontend:
    name = "kifab"

    def __init__(self, build_schematic: Callable[[BoardConfig], None] | None) -> None:
        self.build_schematic = build_schematic

    def prepare(self, cfg: BoardConfig) -> None:
        if self.build_schematic is None:
            raise RuntimeError("KifabFrontend needs a build_schematic callback")
        from .board import init, populate
        self.build_schematic(cfg)        # -> .kicad_sch
        init.write(cfg)                  # fresh board + geometry + .kicad_pro
        populate.populate(cfg)           # load footprints + bind nets (no placement)

    def erc(self, cfg: BoardConfig):
        from .verify import run_erc
        return run_erc(cfg)


class AtopileFrontend:
    name = "atopile"

    def __init__(self, ato: AtopileConfig) -> None:
        self.ato = ato

    def prepare(self, cfg: BoardConfig) -> None:
        from .board import init
        ato = self.ato
        subprocess.run(
            [ato.ato_bin, "build", "-b", ato.target, *ato.build_args],
            cwd=str(ato.project_dir), check=True,
        )
        src = self._find_pcb()
        cfg.pcb_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, cfg.pcb_path)
        init.apply_setup(cfg)            # stamp kifab outline/stackup/netclasses
        self._copy_bom(cfg)

    def _find_pcb(self) -> Path:
        ato = self.ato
        cand = ato.project_dir / "layouts" / ato.target / f"{ato.target}.kicad_pcb"
        if cand.exists():
            return cand
        hits = (list(ato.project_dir.glob(f"layouts/{ato.target}/*.kicad_pcb"))
                or list(ato.project_dir.glob("**/*.kicad_pcb")))
        if not hits:
            raise RuntimeError(
                f"atopile produced no .kicad_pcb under {ato.project_dir}/layouts/{ato.target}/"
            )
        return hits[0]

    def _copy_bom(self, cfg: BoardConfig) -> None:
        """Best-effort: surface atopile's BOM next to kifab's fab outputs."""
        ato = self.ato
        for bom in ato.project_dir.glob(f"**/{ato.target}*.csv"):
            cfg.fab_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bom, cfg.fab_dir / f"{cfg.project_name}-bom.csv")
            return

    def erc(self, cfg: BoardConfig):
        return None  # atopile validates at compile time


def for_config(
    cfg: BoardConfig, build_schematic: Callable[[BoardConfig], None] | None = None
) -> Frontend:
    """Select the frontend: atopile if cfg.atopile is set, else kifab sheets."""
    if cfg.atopile is not None:
        return AtopileFrontend(cfg.atopile)
    return KifabFrontend(build_schematic)
