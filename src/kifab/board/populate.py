# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless footprint population + placement via pcbnew.

The three source pipelines diverged here: autofeeder loaded footprints in Python
(`FootprintLoad` + place + connect nets), sparkops relied on the pcbnew GUI's
"Update PCB from Schematic (F8)", and dieselfire built footprints inline. KiCad 9
still has no `kicad-cli` command to update a PCB from a schematic, so for a fully
headless / CI pipeline we do it in Python here — and fold placement in, so a part
destined for the back side is *flipped* with `pcbnew.Flip` (mirroring pads), not
merely relabelled `(layer "B.Cu")` (which the sexp-only `placement.apply_plan`
does and which is only safe to fix up later in the GUI).

Footprint resolution searches `cfg.footprint_dirs` (project `*.pretty`) first,
then the stock KiCad library, mirroring autofeeder's `FP_DIRS` precedence.
"""

from __future__ import annotations

from pathlib import Path

from ..config import BoardConfig
from ..sexp import Sym, parse
from .placement import PlacementPlan, export_netlist, parse_ref_to_sheet

STOCK_FP_DIR = Path("/usr/share/kicad/footprints")


def _resolve_fp(cfg: BoardConfig, lib_id: str):
    """Return (lib_dir, fp_name) for a "Lib:Name" footprint id, or None."""
    if ":" not in lib_id:
        return None
    lib, name = lib_id.split(":", 1)
    for base in [*cfg.footprint_dirs, STOCK_FP_DIR]:
        cand = base / f"{lib}.pretty" / f"{name}.kicad_mod"
        if cand.exists():
            return base / f"{lib}.pretty", name
    return None


def _child_value(node: Sym, head: str) -> str:
    c = node.find(head)
    if c and c.children:
        return str(c.children[0]).strip('"')
    return ""


def _comp_footprint(comp: Sym) -> str:
    """Extract the footprint id from a netlist (comp ...) node."""
    fp = comp.find("footprint")
    if fp and fp.children:
        return str(fp.children[0]).strip('"')
    # Some netlists carry it as a property.
    for p in comp.find_all("property"):
        if p.children and str(p.children[0]).strip('"').lower() == "footprint":
            if len(p.children) >= 2:
                return str(p.children[1]).strip('"')
    return ""


def _pin_net_map(root: Sym) -> dict[tuple[str, str], str]:
    pin_to_net: dict[tuple[str, str], str] = {}
    nets = root.find("nets")
    if nets is None:
        return pin_to_net
    for net in nets.find_all("net"):
        name = _child_value(net, "name")
        for node in net.find_all("node"):
            ref = _child_value(node, "ref")
            pin = _child_value(node, "pin")
            if ref and pin:
                pin_to_net[(ref, pin)] = name
    return pin_to_net


def populate(cfg: BoardConfig, plan: PlacementPlan | None = None) -> dict:
    """Load footprints from the schematic netlist into cfg.pcb_path.

    Places each part per `plan` (if given) — overrides, then sheet-zone tiling,
    flipping to the back when the plan layer is B.Cu — and binds pads to nets.
    Returns {placed, skipped, missing_refs}.
    """
    import pcbnew

    net_path = export_netlist(cfg)
    root = parse(net_path.read_text())
    pin_to_net = _pin_net_map(root)
    ref_to_sheet = parse_ref_to_sheet(net_path) if plan else {}

    comps_node = root.find("components")
    comps: list[tuple[str, str]] = []
    if comps_node:
        for c in comps_node.find_all("comp"):
            ref = _child_value(c, "ref")
            fp_id = _comp_footprint(c)
            if ref and fp_id:
                comps.append((ref, fp_id))

    board = pcbnew.LoadBoard(str(cfg.pcb_path))
    board.DeleteAllFootprints()

    for name in sorted({n for n in pin_to_net.values() if n}):
        if board.FindNet(name) is None:
            board.Add(pcbnew.NETINFO_ITEM(board, name))

    sheet_index: dict[str, int] = {}
    placed = 0
    skipped: list[str] = []
    missing: list[str] = []
    for ref, fp_id in comps:
        res = _resolve_fp(cfg, fp_id)
        if res is None:
            skipped.append(f"{ref}: footprint {fp_id} not found")
            continue
        lib_dir, fp_name = res
        fp = pcbnew.FootprintLoad(str(lib_dir), fp_name)
        if fp is None:
            skipped.append(f"{ref}: FootprintLoad returned None for {fp_id}")
            continue
        fp.SetReference(ref)

        layer = "F.Cu"
        if plan is not None:
            sheet = ref_to_sheet.get(ref)
            if sheet is None and ref in plan.overrides:
                sheet = None
            elif sheet is None:
                missing.append(ref)
            idx = sheet_index.get(sheet or "", 0)
            sheet_index[sheet or ""] = idx + 1
            x, y, rot, layer = plan.placement_for(ref, sheet, idx)
            fp.SetPosition(pcbnew.VECTOR2I_MM(x, y))
            if rot:
                fp.SetOrientationDegrees(rot)

        for pad in fp.Pads():
            nn = pin_to_net.get((ref, pad.GetNumber()))
            if nn:
                net = board.FindNet(nn)
                if net is not None:
                    pad.SetNet(net)
        board.Add(fp)
        if layer == "B.Cu":
            fp.Flip(fp.GetPosition(), False)  # mirror to back AFTER Add
        placed += 1

    board.Save(str(cfg.pcb_path))
    return {"placed": placed, "skipped": skipped, "missing_refs": missing}
