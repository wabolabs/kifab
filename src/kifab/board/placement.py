# SPDX-License-Identifier: GPL-3.0-or-later
"""Declarative placement: per-ref overrides + per-sheet tiling zones.

Generalizes sparkops' `pcb_placement.{plan,apply}`. The *engine* (tiling,
exclusion keep-outs, S-expr rewrite) lives here; the *data* (which ref goes
where) is supplied by the board repo as a `PlacementPlan`.

Strategy per component (priority order):
  1. `overrides[ref]`  -> exact (x, y, rot, layer).
  2. `sheet_zones[sheet]` -> tiled into the zone, skipping cells that fall in
     any override's exclusion box (so passives wrap around their parent IC).
  3. `default_park` -> off-board holding area.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..config import BoardConfig
from ..sexp import S, Sym, dump, parse


@dataclass
class Zone:
    x: float          # zone bottom-left x (mm)
    y: float          # zone bottom-left y (mm)
    w: float
    h: float
    pitch: float = 5.08  # spacing between tiled passives (0.2") — courtyard breathing room
    cols: int = 0        # 0 = auto from w/pitch


def default_exclusion_halfsize(ref: str) -> tuple[float, float]:
    """Generic keep-out half-extent by ref prefix. Boards may override."""
    if ref.startswith("J"):
        return (5.0, 5.0)   # connectors / FPCs
    if ref.startswith("U"):
        return (5.0, 5.0)   # ICs (conservative)
    if ref.startswith("Q"):
        return (2.5, 2.5)   # SOT-23 FETs
    if ref.startswith(("ANT", "MIC")):
        return (4.0, 4.0)
    return (2.0, 2.0)       # small passives


@dataclass
class PlacementPlan:
    """Board-supplied placement data."""

    overrides: dict[str, tuple[float, float, float, str]] = field(default_factory=dict)
    sheet_zones: dict[str, Zone] = field(default_factory=dict)
    default_park: Zone = field(default_factory=lambda: Zone(x=120, y=10, w=80, h=60))
    exclusion_halfsize: Callable[[str], tuple[float, float]] = default_exclusion_halfsize
    _exclusions: list[tuple[float, float, float, float]] | None = field(default=None, repr=False)

    def _build_exclusions(self) -> list[tuple[float, float, float, float]]:
        boxes = []
        for ref, (x, y, _, _) in self.overrides.items():
            hw, hh = self.exclusion_halfsize(ref)
            boxes.append((x - hw, y - hh, x + hw, y + hh))
        return boxes

    def _blocked(self, x: float, y: float) -> bool:
        if self._exclusions is None:
            self._exclusions = self._build_exclusions()
        for xmin, ymin, xmax, ymax in self._exclusions:
            if xmin <= x <= xmax and ymin <= y <= ymax:
                return True
        return False

    def placement_for(self, ref: str, sheet: str | None, sheet_index: int):
        """(x, y, rotation, layer) for one component."""
        if ref in self.overrides:
            return self.overrides[ref]
        zone = self.sheet_zones.get(sheet or "", self.default_park)
        cols = zone.cols or max(1, int(zone.w // zone.pitch))
        rows = max(1, int(zone.h // zone.pitch))
        slot = 0
        for row in range(rows + 2):  # +2 rows overflow
            for col in range(cols):
                x = zone.x + col * zone.pitch
                y = zone.y + row * zone.pitch
                if self._blocked(x, y):
                    continue
                if slot == sheet_index:
                    return (x, y, 0.0, "F.Cu")
                slot += 1
        park = self.default_park
        pcols = max(1, int(park.w // park.pitch))
        return (park.x + (sheet_index % pcols) * park.pitch,
                park.y + (sheet_index // pcols) * park.pitch, 0.0, "F.Cu")


# ---- netlist ref->sheet map ----------------------------------------------


def export_netlist(cfg: BoardConfig) -> Path:
    """Export the schematic netlist via kicad-cli (for the ref->sheet map)."""
    out = cfg.work_dir / f"{cfg.project_name}.net"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr",
         "--output", str(out), str(cfg.sch_path)],
        check=True, capture_output=True,
    )
    return out


_COMP_RE = re.compile(
    r'\(comp \(ref "([^"]+)"\).*?\(property \(name "Sheetname"\) \(value "([^"]+)"\)\)',
    re.DOTALL,
)


def parse_ref_to_sheet(net_path: Path) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _COMP_RE.finditer(net_path.read_text())}


# ---- S-expr rewrite on the .kicad_pcb ------------------------------------


def _find_property_value(fp: Sym, prop_name: str) -> str | None:
    for c in fp.children:
        if isinstance(c, Sym) and c.head == "property" and c.children and c.children[0] == prop_name:
            if len(c.children) >= 2 and isinstance(c.children[1], str):
                return c.children[1]
    return None


def _set_at(fp: Sym, x: float, y: float, rot: float) -> None:
    new = S("at", round(x, 4), round(y, 4))
    if rot != 0.0:
        new.children.append(round(rot, 2))
    for i, c in enumerate(fp.children):
        if isinstance(c, Sym) and c.head == "at":
            fp.children[i] = new
            return
    fp.children.insert(1, new)


def _set_layer(fp: Sym, layer: str) -> None:
    for i, c in enumerate(fp.children):
        if isinstance(c, Sym) and c.head == "layer":
            fp.children[i] = S("layer", layer)
            return


def place(cfg: BoardConfig, plan: PlacementPlan) -> dict:
    """Position/rotate/flip every footprint on cfg.pcb_path per `plan` (pcbnew).

    Frontend-agnostic: reads each footprint's reference + sheet name directly off
    the board (KiCad footprints carry a `Sheetname` set by both kifab's populate
    and atopile), so no schematic netlist is needed. Parts destined for the back
    are flipped (pads mirrored), which the sexp-only `apply_plan` cannot do.
    """
    import pcbnew

    board = pcbnew.LoadBoard(str(cfg.pcb_path))
    sheet_index: dict[str, int] = {}
    placed = 0
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if not ref or ref.startswith("#"):
            continue
        try:
            sheet = fp.GetSheetname() or ""
        except AttributeError:
            sheet = ""
        idx = sheet_index.get(sheet, 0)
        sheet_index[sheet] = idx + 1
        x, y, rot, layer = plan.placement_for(ref, sheet or None, idx)
        fp.SetPosition(pcbnew.VECTOR2I_MM(x, y))
        fp.SetOrientationDegrees(rot)
        want_back = layer == "B.Cu"
        if fp.IsFlipped() != want_back:
            fp.Flip(fp.GetPosition(), False)
        placed += 1
    board.Save(str(cfg.pcb_path))
    return {"placed": placed, "sheets": sheet_index}


def apply_plan(cfg: BoardConfig, plan: PlacementPlan) -> tuple[int, int, list[str]]:
    """Apply `plan` to cfg.pcb_path. Returns (placed, parked, missing_refs)."""
    ref_to_sheet = parse_ref_to_sheet(export_netlist(cfg))
    root = parse(cfg.pcb_path.read_text())
    footprints = [c for c in root.children if isinstance(c, Sym) and c.head == "footprint"]
    if not footprints:
        return (0, 0, [])

    sheet_index: dict[str, int] = {}
    placed = parked = 0
    missing: list[str] = []
    for fp in footprints:
        ref = _find_property_value(fp, "Reference")
        if ref is None or ref.startswith("#"):
            continue
        sheet = ref_to_sheet.get(ref)
        if sheet is None:
            missing.append(ref)
        idx = sheet_index.get(sheet or "", 0)
        sheet_index[sheet or ""] = idx + 1
        x, y, rot, layer = plan.placement_for(ref, sheet, idx)
        _set_at(fp, x, y, rot)
        _set_layer(fp, layer)
        if ref in plan.overrides or sheet in plan.sheet_zones:
            placed += 1
        else:
            parked += 1
    cfg.pcb_path.write_text(dump(root) + "\n")
    return (placed, parked, missing)
