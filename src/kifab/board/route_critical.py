# SPDX-License-Identifier: GPL-3.0-or-later
"""Pre-route the load-bearing impedance/power traces before autorouting.

Generalizes sparkops' `pcb_routing.critical`. The board repo supplies a list of
`Route`s (waypoints + width + layer + net name); this module emits `(segment ...)`
entries into the .kicad_pcb.

Improvement over the seed implementation: the seed emitted net number 0 and
required the user to re-bind each segment's net by hand in pcbnew. Here we read
the board's `(net N "name")` table and emit the correct net number directly, so
pre-routes are connected immediately and survive the DSN export with the right
net identity.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import BoardConfig
from ..sexp import S, Sym, dump, parse


@dataclass
class Route:
    name: str
    net: str
    points: list[tuple[float, float]]
    width: float
    layer: str = "F.Cu"


def _net_table(root: Sym) -> dict[str, int]:
    """Map net name -> net code from the board's (net N "name") entries."""
    table: dict[str, int] = {}
    for c in root.children:
        if isinstance(c, Sym) and c.head == "net" and len(c.children) >= 2:
            code, name = c.children[0], c.children[1]
            if isinstance(code, int) and isinstance(name, str):
                table[name] = code
    return table


def _resolve_net(table: dict[str, int], name: str) -> int | None:
    """Resolve a friendly net name to a net code.

    KiCad prefixes hierarchical net names with the sheet path ("+5V" -> "/+5V",
    a label inside sheet `main` -> "/main/LED_A"), so a board author's plain name
    rarely matches the board's table verbatim. Try, in order: exact match, the
    root-level "/name" form, then a unique net whose path ends in "/name".
    """
    if name in table:
        return table[name]
    if f"/{name}" in table:
        return table[f"/{name}"]
    suffix = f"/{name}"
    matches = [code for net, code in table.items() if net.endswith(suffix)]
    if len(matches) == 1:
        return matches[0]
    return None


def apply_routes(cfg: BoardConfig, routes: list[Route]) -> tuple[int, list[str]]:
    """Emit segments for each route into cfg.pcb_path.

    Returns (segments_written, unknown_nets). Routes whose net name isn't in the
    board's net table are skipped and reported (usually means the netlist hasn't
    been imported yet, or a typo in the net name).
    """
    root = parse(cfg.pcb_path.read_text())
    nets = _net_table(root)
    written = 0
    unknown: list[str] = []
    for route in routes:
        code = _resolve_net(nets, route.net)
        if code is None:
            unknown.append(route.net)
            continue
        for i in range(len(route.points) - 1):
            p1, p2 = route.points[i], route.points[i + 1]
            root.children.append(S("segment",
                S("start", p1[0], p1[1]),
                S("end", p2[0], p2[1]),
                S("width", route.width),
                S("layer", route.layer),
                S("net", code),
                S("uuid", cfg.uid(f"pcb/route/{route.name}/{i}")),
            ))
            written += 1
    cfg.pcb_path.write_text(dump(root) + "\n")
    return written, unknown
