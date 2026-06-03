# SPDX-License-Identifier: GPL-3.0-or-later
"""Export fab artifacts (gerbers, drill, pick-and-place) via kicad-cli.

v0.1 drives kicad-cli directly (parameterized from BoardConfig). A later step
swaps the body for KiKit's fab presets (`kifab[fab]`) so fab-house specifics
(JLCPCB/PCBWay layer naming, rotation/offset corrections) come from a
maintained source rather than hand-rolled flags — the function signature stays
the same so callers don't change.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ..config import BoardConfig

# Tech layers always exported alongside the copper layers from the stackup.
_TECH_LAYERS = ("F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen",
                "F.Mask", "B.Mask", "Edge.Cuts")


def _gerber_layers(cfg: BoardConfig) -> list[str]:
    if cfg.fab.gerber_layers:
        return list(cfg.fab.gerber_layers)
    return [*cfg.stackup.copper_layers, *_TECH_LAYERS]


def _run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(result.returncode)


def export_gerbers(cfg: BoardConfig) -> Path:
    out_dir = cfg.fab_dir / "gerbers"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = ["kicad-cli", "pcb", "export", "gerbers",
           "--output", str(out_dir),
           "--layers", ",".join(_gerber_layers(cfg)),
           "--subtract-soldermask"]
    if cfg.fab.no_x2:
        cmd.append("--no-x2")
    cmd.append(str(cfg.pcb_path))
    _run(cmd)
    return out_dir


def export_drill(cfg: BoardConfig) -> Path:
    out_dir = cfg.fab_dir / "gerbers"
    out_dir.mkdir(parents=True, exist_ok=True)
    _run([
        "kicad-cli", "pcb", "export", "drill",
        "--output", str(out_dir) + "/",
        "--format", "excellon",
        "--drill-origin", "absolute",
        "--excellon-zeros-format", "decimal",
        "--excellon-units", "mm",
        "--generate-map", "--map-format", "pdf",
        "--excellon-separate-th",
        str(cfg.pcb_path),
    ])
    return out_dir


def export_position(cfg: BoardConfig) -> Path:
    out = cfg.fab_dir / f"{cfg.project_name}-cpl.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    _run([
        "kicad-cli", "pcb", "export", "pos",
        "--output", str(out),
        "--format", "csv", "--units", "mm",
        "--use-drill-file-origin",
        str(cfg.pcb_path),
    ])
    return out


def export_all(cfg: BoardConfig) -> dict:
    """Run all fab exports. Returns paths produced."""
    gdir = export_gerbers(cfg)
    export_drill(cfg)
    cpl = export_position(cfg)
    return {"gerbers": gdir, "cpl": cpl}
