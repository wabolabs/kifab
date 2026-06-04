# SPDX-License-Identifier: CERN-OHL-W-2.0
"""kifab board spec using the **atopile frontend**.

atopile (the `.ato` + `ato.yaml` next to this file) captures the circuit and
produces a populated KiCad board; kifab stamps geometry, places, routes, pours,
gates on DRC, and exports fab data. The only difference from a kifab-native
board spec is `BoardConfig(atopile=AtopileConfig(...))` and the absence of a
`build_schematic` callback.

Requires a working atopile on PATH (atopile >= 0.14 needs Python 3.14, separate
from KiCad's pcbnew Python — kifab runs `ato` as a subprocess so they don't share
an interpreter).
"""

from __future__ import annotations

from pathlib import Path

from kifab import AtopileConfig, BoardConfig, FreeroutingConfig, NetClass, Pipeline, StackupPreset
from kifab.board.placement import PlacementPlan, Zone
from kifab.board.route_critical import Route

HERE = Path(__file__).resolve().parent


def config() -> BoardConfig:
    return BoardConfig(
        project="kifab-atosample",
        project_name="atosample",
        root_uuid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        company="kifab",
        date="2026-06-03",
        board_w=20.0,
        board_h=15.0,
        stackup=StackupPreset.TWO_LAYER_1MM6,
        # DRC mins kept below what freerouting reliably produces (see sample_board).
        netclasses=(
            NetClass("Default", clearance=0.15, track_width=0.2),
            NetClass("POWER", clearance=0.15, track_width=0.5, nets=("vcc", "gnd")),
        ),
        repo_root=HERE,
        pcb_path=HERE / "build/atosample.kicad_pcb",
        fab_dir=HERE / "build/fabrication",
        work_dir=HERE / "build/work",
        # Capture frontend = atopile. ato.yaml + main.ato are in this dir.
        atopile=AtopileConfig(project_dir=HERE, target="default"),
        freerouting=FreeroutingConfig(
            jar=Path("/opt/freerouting.jar") if Path("/opt/freerouting.jar").exists() else None,
            passes=12,
        ),
    )


def placement_plan() -> PlacementPlan:
    # atopile boards have no KiCad "sheets", so placement is overrides + a default
    # zone for the rest. Net/ref names come from atopile's capture.
    return PlacementPlan(
        overrides={"R1": (10.0, 7.5, 0, "F.Cu")},
        sheet_zones={"": Zone(x=4.0, y=4.0, w=12.0, h=8.0, pitch=3.0)},
    )


def critical_routes() -> list[Route]:
    return [Route("pwr", "vcc", [(4.0, 7.5), (10.0, 7.5)], width=0.5)]


def pipeline() -> Pipeline:
    return Pipeline(
        cfg=config(),
        plan=placement_plan(),
        routes=critical_routes(),
    )
