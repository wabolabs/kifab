# SPDX-License-Identifier: GPL-3.0-or-later
"""Pipeline orchestrator — wires the steps a board repo configures.

A board repo provides a module exposing `pipeline() -> Pipeline`, supplying its
`BoardConfig`, a `build_schematic` callback (declarative sheets + root), a
`PlacementPlan`, and the critical `Route`s. The CLI loads that module and calls
the requested stage(s).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .config import BoardConfig


@dataclass
class Pipeline:
    cfg: BoardConfig
    build_schematic: Callable[[BoardConfig], None] | None = None
    plan: "object | None" = None          # kifab.board.placement.PlacementPlan
    routes: list = field(default_factory=list)  # list[kifab.board.route_critical.Route]

    # ---- stages ----------------------------------------------------------

    def sch(self) -> None:
        if self.build_schematic is None:
            raise RuntimeError("pipeline has no build_schematic callback")
        self.build_schematic(self.cfg)
        from .verify import run_erc
        r = run_erc(self.cfg)
        print(f"[sch] ERC: {r.violations} violations -> {r.report}")

    def board(self) -> None:
        from .board import init, populate
        init.write(self.cfg)
        res = populate.populate(self.cfg, self.plan)
        print(f"[board] placed {res['placed']} footprints; "
              f"{len(res['skipped'])} skipped, {len(res['missing_refs'])} missing sheet")
        for s in res["skipped"]:
            print(f"        SKIP {s}")

    def route(self) -> None:
        from .board import finish, route_auto, route_critical
        if self.routes:
            n, unknown = route_critical.apply_routes(self.cfg, self.routes)
            print(f"[route] {n} critical segments emitted; unknown nets: {unknown or 'none'}")
        route_auto.autoroute(self.cfg)
        print("[route] freerouting done")
        filled = finish.gap_fill(self.cfg)
        print(f"[route] gap-filled {filled} connections")
        summary = finish.pour_ground(self.cfg)
        print(f"[route] GND pour: {summary}")

    def verify(self) -> bool:
        from .verify import run_drc, run_erc
        erc = run_erc(self.cfg)
        drc = run_drc(self.cfg)
        print(f"[verify] ERC {erc.violations} violations | "
              f"DRC {drc.violations} violations, {drc.unconnected} unconnected")
        for d in drc.details[:10]:
            print(f"         DRC: {d}")
        return erc.ok and drc.ok

    def fab(self) -> None:
        from .fab import export_all
        out = export_all(self.cfg)
        print(f"[fab] gerbers -> {out['gerbers']} | cpl -> {out['cpl']}")

    def build(self) -> bool:
        self.sch()
        self.board()
        self.route()
        ok = self.verify()
        self.fab()
        return ok
