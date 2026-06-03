# SPDX-License-Identifier: GPL-3.0-or-later
"""Post-autoroute finishing: gap-fill, GND pour, via stitching, island bonding.

This is the most advanced piece, ported from dieselfire's `pipeline.py` and
parameterized via `BoardConfig.zone`:

  * gap_fill         — repair connections freerouting left stranded, using the
                       DRC unconnected list; same-layer track if clear, else
                       opposite layer with vias.
  * pour_ground      — define GND zones on both outer layers (thermal or full
                       pad connection), stitch with a GND via grid + per-pad
                       vias, fill if the headless ZONE_FILLER works, and bond
                       any leftover pour islands to the plane.

Headless `pcbnew.ZONE_FILLER` aborts the interpreter on some KiCad builds (the
same root cause that makes `LoadBoard` return None in those builds). We probe
that capability once in a throw-away subprocess: where it works we pour solid
planes; where it would crash we still DEFINE zones + stitch vias and leave them
unfilled for KiCad to fill on open (Edit > Fill All Zones / press B).

All geometry is in KiCad internal units (nm) via `pcbnew.FromMM`.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys

from ..config import BoardConfig


# ---- geometry helpers -----------------------------------------------------


def _net_matches(full: str, friendly: str) -> bool:
    """True if a board net name `full` denotes the `friendly` net.

    KiCad prefixes hierarchical net names with the sheet path, so "GND" may
    appear as "/GND" or "/sub/GND". Match exact, root-level, or path suffix.
    """
    return full == friendly or full == f"/{friendly}" or full.endswith(f"/{friendly}")


def _find_net(board, friendly: str):
    """Find a NETINFO_ITEM by friendly name, tolerating sheet-path prefixes."""
    net = board.FindNet(friendly) or board.FindNet(f"/{friendly}")
    if net is not None:
        return net
    for name, item in board.GetNetInfo().NetsByName().items():
        if _net_matches(str(name), friendly):
            return item
    return None


def _seg_point_dist(ax, ay, bx, by, px, py):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _seg_seg_dist(a1, a2, b1, b2):
    return min(
        _seg_point_dist(*a1, *a2, *b1), _seg_point_dist(*a1, *a2, *b2),
        _seg_point_dist(*b1, *b2, *a1), _seg_point_dist(*b1, *b2, *a2),
    )


def _layer_clear(pcbnew, board, ax, ay, bx, by, layer, code, half_w, clr, end_margin):
    em = end_margin
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetCode() == code or not pad.IsOnLayer(layer):
                continue
            pos = pad.GetPosition()
            if (math.hypot(pos.x - ax, pos.y - ay) < em
                    or math.hypot(pos.x - bx, pos.y - by) < em):
                continue
            pr = 0.5 * math.hypot(pad.GetSize().x, pad.GetSize().y)
            if _seg_point_dist(ax, ay, bx, by, pos.x, pos.y) < half_w + pr + clr:
                return False
    for t in board.GetTracks():
        if t.Type() != pcbnew.PCB_TRACE_T or t.GetLayer() != layer:
            continue
        if t.GetNetCode() == code:
            continue
        s, e = t.GetStart(), t.GetEnd()
        if _seg_seg_dist((ax, ay), (bx, by), (s.x, s.y), (e.x, e.y)) < half_w + t.GetWidth() / 2 + clr:
            return False
    return True


def _add_track(pcbnew, board, ax, ay, bx, by, layer, net, width):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(pcbnew.VECTOR2I(int(ax), int(ay)))
    t.SetEnd(pcbnew.VECTOR2I(int(bx), int(by)))
    t.SetWidth(int(width))
    t.SetLayer(layer)
    t.SetNet(net)
    board.Add(t)


def _via_clear(pcbnew, board, x, y, code, rad, clr):
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetCode() == code:
                continue
            pos = pad.GetPosition()
            pr = 0.5 * math.hypot(pad.GetSize().x, pad.GetSize().y)
            if math.hypot(pos.x - x, pos.y - y) < rad + pr + clr:
                return False
    for t in board.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            pos = t.GetPosition()
            if math.hypot(pos.x - x, pos.y - y) < rad + pcbnew.FromMM(0.4) + clr:
                return False
        elif t.GetNetCode() == code:
            continue
        elif t.Type() == pcbnew.PCB_TRACE_T:
            s, e = t.GetStart(), t.GetEnd()
            if _seg_point_dist(s.x, s.y, e.x, e.y, x, y) < rad + t.GetWidth() / 2 + clr:
                return False
    return True


def _drop_via(pcbnew, board, net, x, y, diam, drill):
    v = pcbnew.PCB_VIA(board)
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    v.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
    v.SetDrill(int(drill))
    v.SetWidth(int(diam))
    v.SetNet(net)
    board.Add(v)
    return v


# ---- DRC unconnected list -------------------------------------------------


def _drc_unconnected(pcbnew, board, cfg: BoardConfig):
    board.Save(str(cfg.pcb_path))
    drc_json = cfg.work_dir / "drc-unconnected.json"
    drc_json.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(drc_json), str(cfg.pcb_path)],
        check=False, capture_output=True,
    )
    if not drc_json.exists():
        return []
    data = json.loads(drc_json.read_text())
    out = []
    for v in data.get("unconnected_items", []):
        items = v.get("items", [])
        if len(items) != 2:
            continue
        m = (re.search(r"\[(/[^\]]+)\]", items[0].get("description", ""))
             or re.search(r"\[(/[^\]]+)\]", items[1].get("description", "")))
        net = m.group(1) if m else None
        p = [(pcbnew.FromMM(it["pos"]["x"]), pcbnew.FromMM(it["pos"]["y"])) for it in items]
        out.append((net, p[0], p[1]))
    return out


# ---- public API -----------------------------------------------------------


def gap_fill(cfg: BoardConfig, board=None) -> int:
    """Connect stranded connections reported by DRC. Returns count filled."""
    import pcbnew
    if board is None:
        board = pcbnew.LoadBoard(str(cfg.pcb_path))
    z = cfg.zone
    width = pcbnew.FromMM(z.gapfill_track)
    clr = pcbnew.FromMM(z.gapfill_clearance)
    em = pcbnew.FromMM(z.gapfill_end_margin)
    diam = pcbnew.FromMM(z.gnd_via_diam)
    drill = pcbnew.FromMM(z.gnd_via_drill)
    half = width / 2
    filled = 0
    for _ in range(z.gapfill_passes):
        pairs = [(n, a, b) for (n, a, b) in _drc_unconnected(pcbnew, board, cfg)
                 if n and not _net_matches(n, z.gnd_net) and not n.startswith("unconnected-")]
        if not pairs:
            break
        progress = False
        for net_name, (ax, ay), (bx, by) in pairs:
            net = board.FindNet(net_name)
            if net is None:
                continue
            code = net.GetNetCode()
            if _layer_clear(pcbnew, board, ax, ay, bx, by, pcbnew.F_Cu, code, half, clr, em):
                _add_track(pcbnew, board, ax, ay, bx, by, pcbnew.F_Cu, net, width)
                filled += 1
                progress = True
            elif _layer_clear(pcbnew, board, ax, ay, bx, by, pcbnew.B_Cu, code, half, clr, em):
                for x, y in ((ax, ay), (bx, by)):
                    _drop_via(pcbnew, board, net, x, y, diam, drill)
                _add_track(pcbnew, board, ax, ay, bx, by, pcbnew.B_Cu, net, width)
                filled += 1
                progress = True
        if not progress:
            break
    board.Save(str(cfg.pcb_path))
    return filled


_ZONE_FILL_SUPPORTED = None


def zone_fill_supported() -> bool:
    """True if headless pcbnew.ZONE_FILLER can fill without crashing (cached)."""
    global _ZONE_FILL_SUPPORTED
    if _ZONE_FILL_SUPPORTED is not None:
        return _ZONE_FILL_SUPPORTED
    probe = (
        "import pcbnew;"
        "b=pcbnew.BOARD();b.SetCopperLayerCount(2);"
        "el=b.GetLayerID('Edge.Cuts');"
        "pts=[(0,0),(100,0),(100,100),(0,100)];"
        "[ (lambda s:(s.SetShape(pcbnew.SHAPE_T_SEGMENT),s.SetStart(pcbnew.VECTOR2I_MM(*pts[i])),"
        "s.SetEnd(pcbnew.VECTOR2I_MM(*pts[(i+1)%4])),s.SetWidth(150000),s.SetLayer(el),b.Add(s)))"
        "(pcbnew.PCB_SHAPE(b)) for i in range(4)];"
        "n=pcbnew.NETINFO_ITEM(b,'GND');b.Add(n);"
        "z=pcbnew.ZONE(b);z.SetLayer(pcbnew.F_Cu);z.SetNetCode(n.GetNetCode());"
        "po=z.Outline();po.NewOutline();"
        "[po.Append(pcbnew.FromMM(x),pcbnew.FromMM(y)) for x,y in [(1,1),(99,1),(99,99),(1,99)]];"
        "b.Add(z);pcbnew.ZONE_FILLER(b).Fill(b.Zones());print('FILLOK')"
    )
    try:
        r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60)
        _ZONE_FILL_SUPPORTED = (r.returncode == 0 and "FILLOK" in r.stdout)
    except Exception:
        _ZONE_FILL_SUPPORTED = False
    return _ZONE_FILL_SUPPORTED


def _gnd_via_grid(pcbnew, board, cfg: BoardConfig, gnd) -> int:
    z = cfg.zone
    bb = board.GetBoardEdgesBoundingBox()
    keep = pcbnew.FromMM(z.gnd_via_keepout)
    L, R = bb.GetLeft() + keep, bb.GetRight() - keep
    T, B = bb.GetTop() + keep, bb.GetBottom() - keep
    step = pcbnew.FromMM(z.gnd_via_grid)
    rad = pcbnew.FromMM(z.gnd_via_rad)
    clr = pcbnew.FromMM(z.gnd_via_clr)
    diam = pcbnew.FromMM(z.gnd_via_diam)
    drill = pcbnew.FromMM(z.gnd_via_drill)
    code = gnd.GetNetCode()
    added = 0
    if step > 0:
        y = T
        while y <= B:
            x = L
            while x <= R:
                if _via_clear(pcbnew, board, int(x), int(y), code, rad, clr):
                    _drop_via(pcbnew, board, gnd, x, y, diam, drill)
                    added += 1
                x += step
            y += step
    # per-pad vias on interior GND SMD pads
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetCode() != code:
                continue
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH:
                continue
            pos = pad.GetPosition()
            if not (L <= pos.x <= R and T <= pos.y <= B):
                continue
            if _via_clear(pcbnew, board, pos.x, pos.y, code, rad, clr):
                _drop_via(pcbnew, board, gnd, pos.x, pos.y, diam, drill)
                added += 1
    return added


def _bond_islands(pcbnew, board, cfg: BoardConfig, gnd) -> int:
    z = cfg.zone
    bb = board.GetBoardEdgesBoundingBox()
    keep = pcbnew.FromMM(1.2)
    Lx, Rx = bb.GetLeft() + keep, bb.GetRight() - keep
    Ty, By = bb.GetTop() + keep, bb.GetBottom() - keep
    code = gnd.GetNetCode()
    rad = pcbnew.FromMM(z.gnd_via_rad)
    clr = pcbnew.FromMM(z.gnd_via_clr)
    diam = pcbnew.FromMM(z.gnd_via_diam)
    drill = pcbnew.FromMM(z.gnd_via_drill)
    added = 0
    for _ in range(6):
        via_pts = [t.GetPosition() for t in board.GetTracks()
                   if t.Type() == pcbnew.PCB_VIA_T and t.GetNetCode() == code]
        placed_here = 0
        for zone in board.Zones():
            for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
                if not zone.IsOnLayer(layer):
                    continue
                ps = zone.GetFilledPolysList(layer)
                for i in range(ps.OutlineCount()):
                    if any(ps.Contains(v, i) for v in via_pts):
                        continue
                    oc = ps.Outline(i)
                    cx = sum(oc.CPoint(j).x for j in range(oc.PointCount())) // oc.PointCount()
                    cy = sum(oc.CPoint(j).y for j in range(oc.PointCount())) // oc.PointCount()
                    cands = [(cx, cy)] + [
                        ((oc.CPoint(j).x + cx) // 2, (oc.CPoint(j).y + cy) // 2)
                        for j in range(oc.PointCount())]
                    for px, py in cands:
                        pt = pcbnew.VECTOR2I(int(px), int(py))
                        if not (Lx <= px <= Rx and Ty <= py <= By):
                            continue
                        if not ps.Contains(pt, i):
                            continue
                        if not _via_clear(pcbnew, board, int(px), int(py), code, rad, clr):
                            continue
                        _drop_via(pcbnew, board, gnd, px, py, diam, drill)
                        via_pts.append(pt)
                        added += 1
                        placed_here += 1
                        break
        if placed_here == 0:
            break
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    return added


def pour_ground(cfg: BoardConfig, board=None) -> dict:
    """Define + stitch (+ fill if supported) GND zones on both outer layers.

    Returns a summary dict: {zones, vias, islands_bonded, filled}.
    """
    import pcbnew
    if board is None:
        board = pcbnew.LoadBoard(str(cfg.pcb_path))
    z = cfg.zone
    gnd = _find_net(board, z.gnd_net)
    if gnd is None:
        raise RuntimeError(f"no {z.gnd_net} net to pour")

    bb = board.GetBoardEdgesBoundingBox()
    ins = pcbnew.FromMM(z.edge_inset)
    L, R = bb.GetLeft() + ins, bb.GetRight() - ins
    T, B = bb.GetTop() + ins, bb.GetBottom() - ins

    full = z.default_pad_connection == "full"
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.SetNetCode(gnd.GetNetCode())
        zone.SetAssignedPriority(0)
        if full:
            zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
        else:
            zone.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
            zone.SetThermalReliefGap(pcbnew.FromMM(z.thermal_gap))
            zone.SetThermalReliefSpokeWidth(pcbnew.FromMM(z.thermal_spoke))
        zone.SetLocalClearance(pcbnew.FromMM(z.local_clearance))
        zone.SetMinThickness(pcbnew.FromMM(z.min_thickness))
        zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_AREA)
        zone.SetMinIslandArea(int(z.island_area_mm2 * 1e6 * 1e6))
        poly = zone.Outline()
        poly.NewOutline()
        for x, y in ((L, T), (R, T), (R, B), (L, B)):
            poly.Append(x, y)
        board.Add(zone)

    # Force solid connection on selected refs' GND pads even under thermal default.
    if z.full_connect_refs:
        for fp in board.GetFootprints():
            if fp.GetReference() in z.full_connect_refs:
                for pad in fp.Pads():
                    if pad.GetNetCode() == gnd.GetNetCode():
                        pad.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)

    vias = _gnd_via_grid(pcbnew, board, cfg, gnd)
    bonded = 0
    filled = False
    if zone_fill_supported():
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        bonded = _bond_islands(pcbnew, board, cfg, gnd)
        filled = True
    board.Save(str(cfg.pcb_path))
    return {"zones": board.GetAreaCount(), "vias": vias, "islands_bonded": bonded, "filled": filled}
