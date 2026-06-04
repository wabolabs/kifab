# SPDX-License-Identifier: CERN-OHL-W-2.0
"""kifab reference board — a minimal blinky used to exercise the whole pipeline.

Power header -> series resistor -> LED, with a decoupling cap. Uses only stock
KiCad symbols + footprints so it is self-contained (no project libraries). This
file is the canonical example of what a board repo provides to kifab: a
`pipeline()` function returning a configured `kifab.Pipeline`.

This board's *hardware* is licensed CERN-OHL-W-2.0 (see README), not GPL — using
the GPL `kifab` tool to build it does not change that.
"""

from __future__ import annotations

from pathlib import Path

from kifab import BoardConfig, FreeroutingConfig, NetClass, Pipeline, Root, Sheet, StackupPreset, SymbolLibrary
from kifab.board.placement import PlacementPlan, Zone
from kifab.board.route_critical import Route

HERE = Path(__file__).resolve().parent

# Stock footprints (present in /usr/share/kicad/footprints).
FP_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
FP_R = "Resistor_SMD:R_0603_1608Metric"
FP_C = "Capacitor_SMD:C_0603_1608Metric"
FP_LED = "LED_SMD:LED_0603_1608Metric"


def config() -> BoardConfig:
    return BoardConfig(
        project="kifab-sample",
        project_name="sample",
        root_uuid="11111111-2222-3333-4444-555555555555",
        company="kifab",
        date="2026-06-03",
        board_w=20.0,
        board_h=15.0,
        stackup=StackupPreset.TWO_LAYER_1MM6,
        # NOTE: freerouting routes at its own default width/clearance (it doesn't
        # see kifab's netclass via the DSN), so keep the DRC mins at/below what it
        # reliably produces — 0.2 mm track, 0.15 mm clearance — until kifab feeds
        # netclass rules into the DSN. 0.15 mm clearance is well within fab limits
        # and avoids a ~25% freerouting-nondeterminism flake right at the 0.2 line.
        netclasses=(
            NetClass("Default", clearance=0.15, track_width=0.2),
            NetClass("POWER", clearance=0.15, track_width=0.5, nets=("+5V", "GND")),
        ),
        repo_root=HERE,
        sch_path=HERE / "build/sample.kicad_sch",
        pcb_path=HERE / "build/sample.kicad_pcb",
        fab_dir=HERE / "build/fabrication",
        work_dir=HERE / "build/work",
        # Headless distro `freerouting` binaries are often broken/GUI-only; the
        # official JAR is the reliable path. Prefer it when present, else fall
        # back to whatever the resolver finds on PATH / $KIFAB_FREEROUTING_JAR.
        freerouting=FreeroutingConfig(
            jar=Path("/opt/freerouting.jar") if Path("/opt/freerouting.jar").exists() else None,
            passes=12,
        ),
    )


def build_schematic(cfg: BoardConfig) -> None:
    """Emit one sub-sheet + a root that references it."""
    lib = SymbolLibrary()
    sheets_dir = cfg.sch_path.parent / "sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)

    s = Sheet(
        name="main", uuid=cfg.uid("sheet/main"), page=2,
        project=cfg.project, project_name=cfg.project_name,
        project_uuid=cfg.root_uuid, lib=lib, company=cfg.company, date=cfg.date,
    )
    # Hierarchical labels so the root can wire this sheet by name.
    s.label("+5V", "input", at=(30, 30), side="left")
    s.label("GND", "input", at=(30, 50), side="left")

    j1 = s.add("J1", "Connector:Conn_01x02_Pin", "PWR", at=(40, 40), footprint=FP_HDR)
    r1 = s.add("R1", "Device:R", "330", at=(60, 35), rotation=90, footprint=FP_R)
    d1 = s.add("D1", "Device:LED", "RED", at=(60, 50), rotation=90, footprint=FP_LED)
    c1 = s.add("C1", "Device:C", "100n", at=(75, 42), rotation=90, footprint=FP_C)

    # Connectivity by same-name local labels (KiCad unifies them into one net).
    def net(name, *pins):
        for xy in pins:
            stub = (xy[0] + 2.54, xy[1])
            s.wire(xy, stub)
            s.local_label(name, stub)

    net("+5V", j1.pin_xy(1), r1.pin_xy(1), c1.pin_xy(1))
    net("LED_A", r1.pin_xy(2), d1.pin_xy(2))   # anode side
    net("GND", j1.pin_xy(2), d1.pin_xy(1), c1.pin_xy(2))

    # Tie the hierarchical labels into their nets (a hier label must sit on a
    # wire; pair each with a same-name local label so KiCad unifies them).
    for name, at in (("+5V", (30, 30)), ("GND", (30, 50))):
        stub = (at[0] + 2.54, at[1])
        s.wire(at, stub)
        s.local_label(name, stub)

    s.write(sheets_dir / "main.kicad_sch")

    root = Root(
        uuid=cfg.root_uuid, sub_sheets_root=cfg.sch_path.parent,
        project=cfg.project, project_name=cfg.project_name,
        company=cfg.company, date=cfg.date, paper="A4", title="kifab sample",
    )
    root.add_subsheet("main", "sheets/main.kicad_sch", at=(30, 30), size=(40, 40),
                      uuid="placeholder", page=2)
    root.check_paren_balance()
    root.write(cfg.sch_path)


def placement_plan() -> PlacementPlan:
    return PlacementPlan(
        overrides={
            "J1": (4.0, 7.5, 0, "F.Cu"),
            "D1": (16.0, 7.5, 0, "F.Cu"),
        },
        sheet_zones={"main": Zone(x=7.0, y=4.0, w=8.0, h=8.0, pitch=3.0)},
    )


def critical_routes() -> list[Route]:
    # Thicker power feed from the header to the resistor zone.
    return [Route("pwr", "+5V", [(4.0, 7.5), (10.0, 7.5)], width=0.5)]


def pipeline() -> Pipeline:
    cfg = config()
    return Pipeline(
        cfg=cfg,
        build_schematic=build_schematic,
        plan=placement_plan(),
        routes=critical_routes(),
    )
