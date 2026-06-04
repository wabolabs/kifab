# SPDX-License-Identifier: GPL-3.0-or-later
"""Initialize a board: empty-but-configured .kicad_pcb + matching .kicad_pro.

Generalizes sparkops' `pcb_init.init` (which hard-coded a 105x75 4-layer board)
to any `BoardConfig`. The generated PCB has the stackup, layer set, design-rule
defaults, plot params and board outline. The companion project file carries the
net classes (KiCad stores those in `.kicad_pro`, not the board), so routing uses
the right widths immediately.

After running, the user opens the PCB in KiCad and does
Tools -> Update PCB from Schematic (F8) to import footprints + netlist; or the
`kifab board` command drives netlist import + placement headlessly.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..config import BoardConfig
from ..sexp import Bare, S, Sym, dump, parse
from .stackup import make_layers, make_stackup

GENERATOR = "kifab"
PCB_VERSION = 20241229


def _edge_cuts(cfg: BoardConfig) -> list[Sym]:
    w, h = cfg.board_w, cfg.board_h
    corners = [((0.0, 0.0), (w, 0.0)), ((w, 0.0), (w, h)),
               ((w, h), (0.0, h)), ((0.0, h), (0.0, 0.0))]
    out = []
    for i, (a, b) in enumerate(corners):
        out.append(S("gr_line",
            S("start", a[0], a[1]),
            S("end", b[0], b[1]),
            S("stroke", S("width", 0.1), S("type", Bare("default"))),
            S("layer", "Edge.Cuts"),
            S("uuid", cfg.uid(f"pcb/edge/{i}")),
        ))
    return out


def _plot_params(cfg: BoardConfig) -> Sym:
    # Relative path from the PCB file's dir to fabrication/gerbers/.
    try:
        rel = os.path.relpath(cfg.fab_dir / "gerbers", cfg.pcb_path.parent)
    except ValueError:
        rel = "fabrication/gerbers"
    return S("pcbplotparams",
        S("layerselection", Bare("0x00000000_00000000_000010fc_ffffffff")),
        S("plot_on_all_layers_selection", Bare("0x00000000_00000000_00000000_00000000")),
        S("disableapertmacros", Bare("no")),
        S("usegerberextensions", Bare("no")),
        S("usegerberattributes", Bare("yes")),
        S("usegerberadvancedattributes", Bare("yes")),
        S("creategerberjobfile", Bare("yes")),
        S("svgprecision", 4),
        S("plotframeref", Bare("no")),
        S("mode", 1),
        S("useauxorigin", Bare("no")),
        S("plotpadnumbers", Bare("no")),
        S("subtractmaskfromsilk", Bare("no")),
        S("outputformat", 1),
        S("mirror", Bare("no")),
        S("drillshape", 1),
        S("scaleselection", 1),
        S("outputdirectory", str(rel).replace(os.sep, "/") + "/"),
    )


def make_setup(cfg: BoardConfig) -> Sym:
    return S("setup",
        make_stackup(cfg.stackup),
        S("pad_to_mask_clearance", 0),
        S("allow_soldermask_bridges_in_footprints", Bare("no")),
        S("tenting", Bare("front"), Bare("back")),
        _plot_params(cfg),
    )


def make_pcb(cfg: BoardConfig) -> Sym:
    pcb = S("kicad_pcb")
    pcb.children.extend([
        S("version", PCB_VERSION),
        S("generator", GENERATOR),
        S("generator_version", "9.0"),
        S("general",
            S("thickness", cfg.board_thickness),
            S("legacy_teardrops", Bare("no")),
        ),
        S("paper", "A3"),
        S("title_block",
            S("title", cfg.project_name),
            S("date", cfg.date),
            S("rev", cfg.rev),
            S("company", cfg.company),
        ),
        make_layers(cfg.stackup),
        make_setup(cfg),
        S("net", 0, ""),  # net 0 = unconnected; required.
    ])
    pcb.children.extend(_edge_cuts(cfg))
    return pcb


def make_project(cfg: BoardConfig) -> dict:
    """Minimal .kicad_pro carrying net classes + design-rule defaults.

    KiCad reads net classes from the project file, so emitting them here means
    freerouting / interactive routing pick up per-class widths without manual
    setup. Only the fields KiCad needs are populated; it backfills the rest on
    first open.
    """
    default = next((nc for nc in cfg.netclasses if nc.name == "Default"), cfg.netclasses[0])
    classes = []
    net_to_class = []
    for nc in cfg.netclasses:
        entry = {
            "name": nc.name,
            "clearance": nc.clearance,
            "track_width": nc.track_width,
            "via_diameter": nc.via_dia,
            "via_drill": nc.via_drill,
        }
        if nc.diff_pair_width:
            entry["diff_pair_width"] = nc.diff_pair_width
            entry["diff_pair_gap"] = nc.diff_pair_gap
        classes.append(entry)
        for net in nc.nets:
            net_to_class.append([net, nc.name])
    return {
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": default.clearance,
                    "min_track_width": default.track_width,
                },
            },
        },
        "net_settings": {
            "classes": classes,
            "netclass_assignments": dict(net_to_class),
        },
        "meta": {"filename": cfg.pcb_path.with_suffix(".kicad_pro").name, "version": 1},
    }


def write(cfg: BoardConfig) -> tuple[Path, Path]:
    """Write a fresh empty .kicad_pcb + .kicad_pro. Returns (pcb_path, pro_path)."""
    cfg.pcb_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.pcb_path.write_text(dump(make_pcb(cfg)) + "\n")
    pro_path = cfg.pcb_path.with_suffix(".kicad_pro")
    pro_path.write_text(json.dumps(make_project(cfg), indent=2) + "\n")
    return cfg.pcb_path, pro_path


# ---- stamping geometry onto an existing (e.g. atopile) board --------------


def _replace_or_append(root: Sym, head: str, new: Sym) -> None:
    """Replace the first child named `head` in place; append if absent."""
    for i, c in enumerate(root.children):
        if isinstance(c, Sym) and c.head == head:
            root.children[i] = new
            return
    root.children.append(new)


def _is_edge_cuts_shape(node) -> bool:
    if not isinstance(node, Sym) or not node.head.startswith("gr_"):
        return False
    layer = node.find("layer")
    return bool(layer and layer.children and str(layer.children[0]) == "Edge.Cuts")


def apply_setup(cfg: BoardConfig) -> tuple[Path, Path]:
    """Stamp kifab geometry onto an existing populated board (atopile frontend).

    Replaces the board's `layers` + `setup` (stackup, plot params) with kifab's
    from `BoardConfig`, swaps any existing Edge.Cuts outline for kifab's
    rectangle, and writes the sibling `.kicad_pro` net classes. Standard KiCad
    layer IDs are used, so footprint layer references on atopile's board still
    resolve. Returns (pcb_path, pro_path).
    """
    root = parse(cfg.pcb_path.read_text())

    general = root.find("general")
    if general is not None:
        _replace_or_append(general, "thickness", S("thickness", cfg.board_thickness))

    _replace_or_append(root, "layers", make_layers(cfg.stackup))
    _replace_or_append(root, "setup", make_setup(cfg))

    # Drop the existing outline, then add kifab's rectangle.
    root.children = [c for c in root.children if not _is_edge_cuts_shape(c)]
    root.children.extend(_edge_cuts(cfg))

    cfg.pcb_path.write_text(dump(root) + "\n")
    pro_path = cfg.pcb_path.with_suffix(".kicad_pro")
    pro_path.write_text(json.dumps(make_project(cfg), indent=2) + "\n")
    return cfg.pcb_path, pro_path
