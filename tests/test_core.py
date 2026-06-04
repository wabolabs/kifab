# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for kifab's pure-Python core (no pcbnew / freerouting needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kifab import AtopileConfig, BoardConfig, NetClass, StackupPreset
from kifab.board import init, placement, route_critical
from kifab.frontend import AtopileFrontend, KifabFrontend, for_config
from kifab.sexp import Bare, S, dump, parse


# ---- sexp ----------------------------------------------------------------


def test_sexp_round_trip_preserves_structure_and_escapes():
    src = '(kicad_sch (version 20250114) (name "a\\"b") (flag yes) (n 3.5))'
    tree = parse(src)
    assert tree.head == "kicad_sch"
    assert tree.find("version").children[0] == 20250114
    assert tree.find("name").children[0] == 'a"b'
    assert str(tree.find("flag").children[0]) == "yes"
    assert tree.find("n").children[0] == 3.5


def test_sexp_dump_is_stable():
    tree = S("root", S("a", 1), S("b", Bare("yes")))
    assert dump(parse(dump(tree))) == dump(tree)


def test_sexp_bare_vs_quoted():
    out = dump(S("x", Bare("yes"), "hello"))
    assert "yes" in out and '"hello"' in out


# ---- config --------------------------------------------------------------


def test_config_path_derivation_and_determinism(tmp_path: Path):
    cfg = BoardConfig(project="demo", project_name="demo", root_uuid="u", repo_root=tmp_path)
    assert cfg.sch_path == tmp_path / "hardware/kicad/demo.kicad_sch"
    assert cfg.pcb_path == tmp_path / "hardware/kicad/demo.kicad_pcb"
    assert cfg.fab_dir == tmp_path / "fabrication"
    # deterministic, project-namespaced
    again = BoardConfig(project="demo", project_name="demo", root_uuid="u", repo_root=tmp_path)
    assert cfg.uid("seed") == again.uid("seed")
    other = BoardConfig(project="other", project_name="o", root_uuid="u", repo_root=tmp_path)
    assert cfg.uid("seed") != other.uid("seed")


def test_stackup_copper_layers():
    assert StackupPreset.TWO_LAYER_1MM6.copper_layers == ["F.Cu", "B.Cu"]
    assert StackupPreset.FOUR_LAYER_JLC04161H.copper_layers == \
        ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


# ---- board init ----------------------------------------------------------


def test_make_pcb_two_layer(tmp_path: Path):
    cfg = BoardConfig(project="demo", project_name="demo", root_uuid="u",
                      repo_root=tmp_path, board_w=30, board_h=20)
    pcb = init.make_pcb(cfg)
    layers = pcb.find("layers")
    # each layer node: head=<int id>, children=[name, type, (alias?)]
    copper = {str(c.children[0]) for c in layers.children
              if c.children and str(c.children[0]).endswith(".Cu")}
    assert copper == {"F.Cu", "B.Cu"}
    # outline has 4 edges
    assert len([c for c in pcb.children if c.head == "gr_line"]) == 4


def test_make_pcb_four_layer(tmp_path: Path):
    cfg = BoardConfig(project="d", project_name="d", root_uuid="u", repo_root=tmp_path,
                      stackup=StackupPreset.FOUR_LAYER_JLC04161H)
    pcb = init.make_pcb(cfg)
    layers = pcb.find("layers")
    names = {str(c.children[0]) for c in layers.children
             if c.children and str(c.children[0]).endswith(".Cu")}
    assert names == {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}


def test_make_project_net_classes(tmp_path: Path):
    nc = (NetClass("Default"), NetClass("POWER", track_width=0.5, nets=("VBUS", "V5V")))
    cfg = BoardConfig(project="d", project_name="d", root_uuid="u", repo_root=tmp_path, netclasses=nc)
    pro = init.make_project(cfg)
    classes = {c["name"] for c in pro["net_settings"]["classes"]}
    assert classes == {"Default", "POWER"}
    assert pro["net_settings"]["netclass_assignments"]["VBUS"] == "POWER"


# ---- placement -----------------------------------------------------------


def test_placement_override_wins():
    plan = placement.PlacementPlan(overrides={"U1": (10, 20, 90, "B.Cu")})
    assert plan.placement_for("U1", "mcu", 0) == (10, 20, 90, "B.Cu")


def test_placement_tiles_and_avoids_exclusions():
    plan = placement.PlacementPlan(
        overrides={"U1": (10, 10, 0, "F.Cu")},
        sheet_zones={"mcu": placement.Zone(x=0, y=0, w=20, h=20, pitch=5)},
    )
    seen = set()
    for i in range(6):
        x, y, rot, layer = plan.placement_for(f"R{i}", "mcu", i)
        assert (x, y) not in seen
        seen.add((x, y))
        # none should land inside U1's exclusion box (10±5, 10±5)
        assert not (5 <= x <= 15 and 5 <= y <= 15)


def test_placement_parks_unknown_sheet():
    plan = placement.PlacementPlan()
    x, y, _, _ = plan.placement_for("R1", "no_such_sheet", 0)
    assert x >= plan.default_park.x and y >= plan.default_park.y


# ---- critical routes resolve real net numbers ----------------------------


def test_route_critical_resolves_net_numbers(tmp_path: Path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 0 "") (net 1 "GND") (net 2 "VBUS"))\n')
    cfg = BoardConfig(project="d", project_name="d", root_uuid="u",
                      repo_root=tmp_path, pcb_path=pcb)
    routes = [route_critical.Route("v", "VBUS", [(0, 0), (5, 0), (5, 5)], width=1.0)]
    n, unknown = route_critical.apply_routes(cfg, routes)
    assert n == 2 and unknown == []
    tree = parse(pcb.read_text())
    segs = [c for c in tree.children if c.head == "segment"]
    assert len(segs) == 2
    assert all(s.find("net").children[0] == 2 for s in segs)


def test_route_critical_reports_unknown_net(tmp_path: Path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 0 "") (net 1 "GND"))\n')
    cfg = BoardConfig(project="d", project_name="d", root_uuid="u",
                      repo_root=tmp_path, pcb_path=pcb)
    routes = [route_critical.Route("x", "NOPE", [(0, 0), (1, 1)], width=0.2)]
    n, unknown = route_critical.apply_routes(cfg, routes)
    assert n == 0 and unknown == ["NOPE"]


# ---- frontend selection --------------------------------------------------


def test_frontend_selection(tmp_path: Path):
    kifab_cfg = BoardConfig(project="d", project_name="d", root_uuid="u", repo_root=tmp_path)
    assert isinstance(for_config(kifab_cfg, build_schematic=lambda c: None), KifabFrontend)

    ato_cfg = BoardConfig(project="d", project_name="d", root_uuid="u", repo_root=tmp_path,
                          atopile=AtopileConfig(project_dir=tmp_path))
    fe = for_config(ato_cfg)
    assert isinstance(fe, AtopileFrontend)
    assert fe.erc(ato_cfg) is None  # atopile validates at compile time


# ---- atopile geometry stamping (apply_setup, pure sexp) ------------------

# A bare "atopile-style" populated board: footprints + nets + a wrong outline
# + minimal setup, and NO kifab geometry. apply_setup must overwrite geometry
# while preserving footprints + nets.
_ATOPILE_PCB = """(kicad_pcb
\t(version 20241229)
\t(generator "atopile")
\t(general (thickness 1.0))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(setup (pad_to_mask_clearance 0))
\t(net 0 "")
\t(net 1 "vcc")
\t(net 2 "gnd")
\t(gr_line (start 0 0) (end 5 0) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid old))
\t(footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid r1)
\t\t(property "Reference" "R1" (at 0 0 0))
\t\t(pad "1" smd roundrect (at -0.8 0) (size 0.9 0.95) (layers "F.Cu") (net 1 "vcc"))
\t\t(pad "2" smd roundrect (at 0.8 0) (size 0.9 0.95) (layers "F.Cu") (net 2 "gnd"))
\t)
)
"""


def test_apply_setup_stamps_geometry_preserves_components(tmp_path: Path):
    pcb = tmp_path / "ato.kicad_pcb"
    pcb.write_text(_ATOPILE_PCB)
    cfg = BoardConfig(
        project="ato", project_name="ato", root_uuid="u", repo_root=tmp_path,
        pcb_path=pcb, board_w=30, board_h=20,
        netclasses=(NetClass("Default"), NetClass("POWER", track_width=0.5, nets=("vcc",))),
    )
    init.apply_setup(cfg)

    root = parse(pcb.read_text())
    # kifab layers stamped (full standard set, copper F/B)
    layers = root.find("layers")
    copper = {str(c.children[0]) for c in layers.children
              if c.children and str(c.children[0]).endswith(".Cu")}
    assert copper == {"F.Cu", "B.Cu"}
    # outline replaced: exactly kifab's 4 edges, old 1-segment outline gone
    edges = [c for c in root.children if c.head == "gr_line"]
    assert len(edges) == 4
    xs = {c.find("end").children[0] for c in edges} | {c.find("start").children[0] for c in edges}
    assert 30 in xs  # board_w used
    # components + nets preserved
    fps = [c for c in root.children if c.head == "footprint"]
    assert len(fps) == 1
    assert {str(c.children[1]) for c in root.find_all("net")} >= {"vcc", "gnd"}
    # .kicad_pro netclasses written
    import json
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    assert {c["name"] for c in pro["net_settings"]["classes"]} == {"Default", "POWER"}
