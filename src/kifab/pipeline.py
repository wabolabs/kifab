# SPDX-License-Identifier: GPL-3.0-or-later
"""Pipeline orchestrator — wires the stages a board repo configures.

A board repo provides a module exposing `pipeline() -> Pipeline` with its
`BoardConfig`, an optional `build_schematic` callback (kifab frontend), a
`PlacementPlan`, and the critical `Route`s. The capture frontend is selected
from `cfg.atopile`: set -> atopile, unset -> kifab declarative sheets.

Stages: prepare -> route -> verify -> fab (build = all four).
  prepare : frontend produces a populated board (+ kifab geometry), then the
            PlacementPlan is applied (if any).
  route   : critical pre-routes -> freerouting -> gap-fill + GND pour.
  verify  : ERC (kifab frontend only) + DRC, structured for CI gating.
  fab     : gerbers / drill / pick-and-place (KiKit or kicad-cli).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .config import BoardConfig


@dataclass
class Pipeline:
    cfg: BoardConfig
    build_schematic: Callable[[BoardConfig], None] | None = None  # kifab frontend only
    plan: "object | None" = None          # kifab.board.placement.PlacementPlan
    routes: list = field(default_factory=list)  # list[route_critical.Route]
    frontend: "object | None" = None      # resolved lazily from cfg.atopile

    def _frontend(self):
        if self.frontend is None:
            from .frontend import for_config
            self.frontend = for_config(self.cfg, self.build_schematic)
        return self.frontend

    # ---- stages ----------------------------------------------------------

    def prepare(self) -> None:
        fe = self._frontend()
        fe.prepare(self.cfg)
        msg = f"[prepare] populated board via '{fe.name}' frontend"
        if self.plan is not None:
            from .board.placement import place
            res = place(self.cfg, self.plan)
            msg += f"; placed {res['placed']} footprints across {len(res['sheets'])} sheet(s)"
        print(msg)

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
        from .verify import run_drc
        erc = self._frontend().erc(self.cfg)
        drc = run_drc(self.cfg)
        erc_str = "n/a (atopile compile-time)" if erc is None else f"{erc.violations} violations"
        print(f"[verify] ERC {erc_str} | "
              f"DRC {drc.violations} violations, {drc.unconnected} unconnected")
        for d in drc.details[:10]:
            print(f"         DRC: {d}")
        return (erc is None or erc.ok) and drc.ok

    def fab(self) -> None:
        from .fab import export_all
        out = export_all(self.cfg)
        print(f"[fab] gerbers -> {out['gerbers']} | cpl -> {out['cpl']}")

    def build(self) -> bool:
        self.prepare()
        self.route()
        ok = self.verify()
        self.fab()
        return ok
