# SPDX-License-Identifier: GPL-3.0-or-later
"""Export fab artifacts (gerbers, drill, pick-and-place).

Two backends behind one `export_all(cfg)` signature:

  * **KiKit** (`kifab[fab]`) — preferred. Produces a fab-house-preset gerber set
    (JLCPCB/PCBWay layer naming, drill maps) plus a ready-to-upload `gerbers.zip`,
    from a maintained source rather than hand-rolled kicad-cli flags.
  * **kicad-cli** — fallback when KiKit isn't importable. Hand-specified layer
    list + drill + pos.

`cfg.fab.backend` selects: "auto" (KiKit if importable, else kicad-cli), "kikit",
or "kicad-cli". The pick-and-place CSV is always produced via kicad-cli `pos`
(KiKit's assembly CPL needs per-part LCSC fields, which not every board carries).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

from ..config import BoardConfig


def _kikit_available() -> bool:
    return importlib.util.find_spec("kikit") is not None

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


def export_kikit(cfg: BoardConfig) -> dict:
    """Gerbers + drill via KiKit's fab-house preset. Returns {gerbers, zip}.

    Shells out to `python -m kikit.ui fab <preset>` (KiKit imports pcbnew, so a
    subprocess keeps its global state out of ours). Produces a `gerber/` dir and
    a ready-to-upload `gerbers.zip` named for the fab house.
    """
    out_dir = cfg.fab_dir / "kikit"
    if out_dir.exists():
        # KiKit refuses to write into an existing dir.
        import shutil
        shutil.rmtree(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    _run([
        sys.executable, "-m", "kikit.ui", "fab", cfg.fab.preset,
        "--no-drc", "--no-assembly",
        str(cfg.pcb_path), str(out_dir),
    ])
    return {"gerbers": out_dir / "gerber", "zip": out_dir / "gerbers.zip"}


def export_all(cfg: BoardConfig) -> dict:
    """Run all fab exports. Returns paths produced.

    Gerbers/drill come from KiKit when selected/available, else kicad-cli. The
    pick-and-place CSV always comes from kicad-cli `pos`.
    """
    backend = cfg.fab.backend
    use_kikit = backend == "kikit" or (backend == "auto" and _kikit_available())
    if backend == "kikit" and not _kikit_available():
        raise RuntimeError("fab.backend='kikit' but KiKit is not installed (pip install 'kifab[fab]')")

    if use_kikit:
        out = export_kikit(cfg)
        gdir, zip_path = out["gerbers"], out["zip"]
    else:
        gdir = export_gerbers(cfg)
        export_drill(cfg)
        zip_path = None

    cpl = export_position(cfg)
    result = {"gerbers": gdir, "cpl": cpl, "backend": "kikit" if use_kikit else "kicad-cli"}
    if zip_path is not None:
        result["zip"] = zip_path
    return result
