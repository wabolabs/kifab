# SPDX-License-Identifier: GPL-3.0-or-later
"""Sheet builder: declarative API → valid KiCad 9 .kicad_sch file.

Coordinate system note: KiCad schematic uses mm with +Y downward
(screen coordinates). All positions are in mm. Pin geometries come
from the library, transformed by component placement (position +
rotation + mirror).
"""

from __future__ import annotations

import math
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..sexp import Bare, S, Sym, dump
from .symlib import PinGeom, SymbolLibrary


PAPER_SIZES = {
    "A4": (297, 210),
    "A3": (420, 297),
    "A2": (594, 420),
}

GRID = 1.27  # KiCad schematic connection grid (mm)

GENERATOR = "kifab"
GENERATOR_VERSION = "9.0"
SCH_VERSION = 20250114


def snap(v: float, grid: float = GRID) -> float:
    """Round to the nearest grid multiple."""
    return round(v / grid) * grid


def snap_xy(xy: tuple[float, float], grid: float = GRID) -> tuple[float, float]:
    return (snap(xy[0], grid), snap(xy[1], grid))


def det_uuid(project: str, seed: str | None = None) -> str:
    """Deterministic UUID from (project, seed) for reproducible diffs, else random."""
    if seed:
        return str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"{project}/{seed}"))
    return str(_uuid.uuid4())


@dataclass
class Placed:
    """A placed component instance."""

    ref: str
    lib_id: str
    value: str
    footprint: str
    at: tuple[float, float]
    rotation: float = 0.0
    mirror: str = ""  # "", "x", or "y"
    unit: int = 1
    uuid: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    _pin_cache: dict[str, PinGeom] = field(default_factory=dict)

    def pin_xy(self, number: str | int) -> tuple[float, float]:
        """World coordinates of a pin (by pin number).

        Transform order: rotate the pin in its native symbol frame
        (where +Y is up), then negate Y for the world frame (+Y down),
        apply any mirror, finally translate to the component position.
        Rotating before the Y-flip matches KiCad's own rendering — the
        opposite order rotates in the wrong direction.
        """
        num = str(number)
        if num not in self._pin_cache:
            raise KeyError(f"{self.ref}: no pin {num} in library symbol {self.lib_id}")
        p = self._pin_cache[num]
        rad = math.radians(self.rotation)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        rx = p.x * cos_r - p.y * sin_r
        ry = p.x * sin_r + p.y * cos_r
        # symbol-local +Y up → world +Y down
        ry = -ry
        if self.mirror == "x":
            ry = -ry
        elif self.mirror == "y":
            rx = -rx
        return (self.at[0] + rx, self.at[1] + ry)


@dataclass
class HLabel:
    """A hierarchical label at a sheet edge."""

    name: str
    shape: str  # input | output | bidirectional | passive
    at: tuple[float, float]
    rotation: float  # 0 = points right, 180 = points left
    justify: str  # "left" | "right"
    uuid: str = ""


@dataclass
class Wire:
    a: tuple[float, float]
    b: tuple[float, float]
    uuid: str = ""


class Sheet:
    """Declarative sheet builder.

    Example:
        s = Sheet(name="storage", uuid="aaaa-...", page=3, paper="A4",
                  project="autofeeder", project_name="autofeeder")
        s.label("VDD3V3", "input",  at=(50, 30), side="left")
        r3 = s.add("R3", "Device:R", value="10", at=(100, 50), rotation=90)
        s.wire((50, 50), r3.pin_xy(1))
        s.write("hardware/kicad/autofeeder/sheets/storage.kicad_sch")
    """

    def __init__(
        self,
        name: str,
        uuid: str,
        page: int,
        paper: str = "A4",
        title: str | None = None,
        rev: str = "0.1",
        date: str = "2026-01-01",
        company: str = "",
        comments: tuple[str, ...] = (),
        lib: SymbolLibrary | None = None,
        project_uuid: str | None = None,
        project_name: str = "kifab",
        project: str = "kifab",
    ) -> None:
        self.name = name
        self.uuid = uuid
        self.page = page
        self.paper = paper
        self.title = title or name
        self.rev = rev
        self.date = date
        self.company = company
        self.comments = comments
        self.lib = lib or SymbolLibrary()
        # When set, instance paths use the hierarchical form
        # "/{project_uuid}/{self.uuid}" — required for KiCad to recognize
        # refs as annotated when the sub-sheet is under a root. Otherwise
        # KiCad shows R_CC? / J? placeholders for every component.
        self.project_uuid = project_uuid
        # Project name embedded in each symbol's instances block. Must match
        # the .kicad_pro filename (without extension) for KiCad to recognize
        # refs as annotated.
        self.project_name = project_name
        # Slug used to namespace deterministic UUIDs (keeps regen stable and
        # avoids cross-board collisions).
        self.project = project
        self.components: list[Placed] = []
        self.labels: dict[str, HLabel] = {}
        # Local net labels — same-name labels are the same net. Unlike
        # `self.labels` (hierarchical), duplicates are allowed and expected.
        self.local_labels: list[tuple[str, tuple[float, float], float]] = []
        self.wires: list[Wire] = []
        self.junctions: list[tuple[float, float]] = []
        self.no_connects: list[tuple[float, float]] = []
        self.notes: list[tuple[tuple[float, float], str]] = []
        self._uuid_counter = 0

    def _u(self, seed: str | None = None) -> str:
        return det_uuid(self.project, seed)

    # ---- Construction API ------------------------------------------------

    def label(
        self,
        name: str,
        shape: str,
        at: tuple[float, float],
        side: str = "left",
    ) -> HLabel:
        """Place a hierarchical label. `side` is which edge it sits on."""
        if side == "left":
            rotation = 180.0
            justify = "right"
        elif side == "right":
            rotation = 0.0
            justify = "left"
        else:
            raise ValueError(f"unknown side {side!r}")
        h = HLabel(
            name=name,
            shape=shape,
            at=snap_xy(at),
            rotation=rotation,
            justify=justify,
            uuid=self._u(f"{self.name}/label/{name}"),
        )
        if name in self.labels:
            raise ValueError(f"duplicate hierarchical label {name!r}")
        self.labels[name] = h
        return h

    def label_xy(self, name: str) -> tuple[float, float]:
        return self.labels[name].at

    def add(
        self,
        ref: str,
        lib_id: str,
        value: str,
        at: tuple[float, float],
        rotation: float = 0.0,
        mirror: str = "",
        footprint: str = "",
        unit: int = 1,
        fields: dict[str, str] | None = None,
    ) -> Placed:
        # KiCad treats refs not ending in a digit as un-annotated ("R?", "U?"),
        # which triggers duplicate_reference + cascading pin_not_connected errors
        # in the GUI's ERC even when each ref is locally unique. Append "1" so
        # KiCad sees the ref as annotated (e.g., "R_BOOST_EN" → "R_BOOST_EN1").
        # Refs already ending in a digit (R1, R_CC1) are kept as-is.
        if ref and not ref[-1].isdigit():
            # Treat #PWR / #FLG style refs as already-annotated (the digit suffix
            # is added by KiCad's annotator from the global pool).
            if not ref.startswith("#"):
                ref = ref + "1"
        # Pre-resolve the symbol so we fail fast on typos.
        pins = self.lib.pins(lib_id)
        p = Placed(
            ref=ref,
            lib_id=lib_id,
            value=value,
            footprint=footprint,
            at=snap_xy(at),
            rotation=rotation,
            mirror=mirror,
            unit=unit,
            uuid=self._u(f"{self.name}/cmp/{ref}"),
            fields=dict(fields or {}),
            _pin_cache={pg.number: pg for pg in pins},
        )
        self.components.append(p)
        return p

    def wire(self, a: tuple[float, float], b: tuple[float, float]) -> list[Wire]:
        """Wire two points with an L-shape when they aren't collinear.

        Deduplicates: a wire connecting the same two coords (in either order)
        as one already in the sheet is silently dropped. This matters for
        loops over symbol pins that are stacked at the same coord (USB-C
        VBUS A4/A9/B4/B9, GND A1/A12/B1/B12, etc.) — emitting four identical
        wires makes KiCad flag three of them as wire_dangling.
        """
        a = snap_xy(a)
        b = snap_xy(b)
        added: list[Wire] = []
        if a == b:
            return added
        existing = {(w.a, w.b) for w in self.wires}
        existing.update((w.b, w.a) for w in self.wires)

        def _add(p1, p2):
            if (p1, p2) in existing:
                return
            w = Wire(a=p1, b=p2, uuid=self._u(f"{self.name}/wire/{len(self.wires)}"))
            self.wires.append(w)
            existing.add((p1, p2))
            existing.add((p2, p1))
            added.append(w)

        if a[0] == b[0] or a[1] == b[1]:
            _add(a, b)
            return added
        # L-shape: horizontal first, then vertical.
        mid = (b[0], a[1])
        _add(a, mid)
        _add(mid, b)
        return added

    def junction(self, at: tuple[float, float]) -> None:
        self.junctions.append(snap_xy(at))

    def no_connect(self, at: tuple[float, float]) -> None:
        """Place a no-connect flag — silences ERC pin_not_connected at this pin."""
        self.no_connects.append(snap_xy(at))

    def local_label(self, name: str, at: tuple[float, float], rotation: float = 0.0) -> None:
        """Place a local (sheet-scope) net label. Same-name labels are one net."""
        self.local_labels.append((name, snap_xy(at), rotation))

    def note(self, at: tuple[float, float], text: str) -> None:
        self.notes.append((snap_xy(at), text))

    # ---- Emission --------------------------------------------------------

    def to_sexp(self) -> Sym:
        root = S("kicad_sch")
        root.children.extend([
            S("version", SCH_VERSION),
            S("generator", GENERATOR),
            S("generator_version", GENERATOR_VERSION),
            S("uuid", self.uuid),
            S("paper", self.paper),
        ])

        title_block = S("title_block",
            S("title", self.title),
            S("date", self.date),
            S("rev", self.rev),
            S("company", self.company),
        )
        for i, comment in enumerate(self.comments, start=1):
            title_block.children.append(S("comment", i, comment))
        root.children.append(title_block)

        # lib_symbols cache — one entry per distinct lib_id used.
        lib_symbols = S("lib_symbols")
        seen: set[str] = set()
        for c in self.components:
            if c.lib_id in seen:
                continue
            seen.add(c.lib_id)
            lib_symbols.children.append(self.lib.lookup(c.lib_id))
        root.children.append(lib_symbols)

        # Junctions
        for j in self.junctions:
            root.children.append(S("junction",
                S("at", j[0], j[1]),
                S("diameter", 0),
                S("color", 0, 0, 0, 0),
                S("uuid", self._u(f"{self.name}/junction/{j[0]},{j[1]}")),
            ))

        # No-connect flags
        for nc in self.no_connects:
            root.children.append(S("no_connect",
                S("at", nc[0], nc[1]),
                S("uuid", self._u(f"{self.name}/nc/{nc[0]},{nc[1]}")),
            ))

        # Wires
        for w in self.wires:
            root.children.append(S("wire",
                S("pts", S("xy", w.a[0], w.a[1]), S("xy", w.b[0], w.b[1])),
                S("stroke", S("width", 0), S("type", Bare("solid"))),
                S("uuid", w.uuid),
            ))

        # Hierarchical labels
        for lbl in self.labels.values():
            root.children.append(S("hierarchical_label", lbl.name,
                S("shape", Bare(lbl.shape)),
                S("at", lbl.at[0], lbl.at[1], lbl.rotation),
                S("effects",
                    S("font", S("size", 1.27, 1.27)),
                    S("justify", Bare(lbl.justify)),
                ),
                S("uuid", lbl.uuid),
            ))

        # Local labels — multiple labels with the same name share a net.
        for i, (lbl_name, lbl_at, lbl_rot) in enumerate(self.local_labels):
            root.children.append(S("label", lbl_name,
                S("at", lbl_at[0], lbl_at[1], lbl_rot),
                S("effects",
                    S("font", S("size", 1.27, 1.27)),
                    S("justify", Bare("left"), Bare("bottom")),
                ),
                S("uuid", self._u(f"{self.name}/local_label/{i}/{lbl_name}/{lbl_at[0]},{lbl_at[1]}")),
            ))

        # Components (symbol instances)
        for c in self.components:
            sym = S("symbol")
            sym.children.append(S("lib_id", c.lib_id))
            sym.children.append(S("at", c.at[0], c.at[1], c.rotation))
            if c.mirror:
                sym.children.append(S("mirror", Bare(c.mirror)))
            sym.children.append(S("unit", c.unit))
            sym.children.append(S("exclude_from_sim", Bare("no")))
            sym.children.append(S("in_bom", Bare("yes")))
            sym.children.append(S("on_board", Bare("yes")))
            sym.children.append(S("dnp", Bare("no")))
            sym.children.append(S("uuid", c.uuid))
            # Reference, Value, Footprint, Datasheet, Description as Properties
            field_specs = [
                ("Reference", c.ref, 0),
                ("Value", c.value, 1),
                ("Footprint", c.footprint, 2),
                ("Datasheet", c.fields.get("Datasheet", ""), 3),
                ("Description", c.fields.get("Description", ""), 4),
            ]
            for name, val, idx in field_specs:
                ox = 2.54
                oy = -2.54 if idx == 0 else (2.54 if idx == 1 else 0)
                hide = idx >= 2
                effects_children = [S("font", S("size", 1.27, 1.27))]
                if hide:
                    effects_children.append(S("hide", Bare("yes")))
                prop = S("property", name, val,
                    S("at", c.at[0] + ox, c.at[1] + oy, 0),
                    S("effects", *effects_children),
                )
                sym.children.append(prop)
            # Pin UUIDs
            for num in sorted(c._pin_cache):
                sym.children.append(S("pin", num,
                    S("uuid", self._u(f"{self.name}/cmp/{c.ref}/pin/{num}")),
                ))
            # Instances block (mandatory in KiCad 9)
            inst_path = f"/{self.project_uuid}/{self.uuid}" if self.project_uuid else f"/{self.uuid}"
            sym.children.append(S("instances",
                S("project", self.project_name,
                    S("path", inst_path,
                        S("reference", c.ref),
                        S("unit", c.unit),
                    ),
                ),
            ))
            root.children.append(sym)

        # Text notes
        for at, text in self.notes:
            root.children.append(S("text", text,
                S("exclude_from_sim", Bare("no")),
                S("at", at[0], at[1], 0),
                S("effects",
                    S("font", S("size", 1.27, 1.27)),
                    S("justify", Bare("left"), Bare("top")),
                ),
                S("uuid", self._u(f"{self.name}/note/{at[0]},{at[1]}")),
            ))

        # sheet_instances — required for KiCad to find the page number
        sheet_inst_path = f"/{self.project_uuid}/{self.uuid}" if self.project_uuid else f"/{self.uuid}"
        root.children.append(S("sheet_instances",
            S("path", sheet_inst_path,
                S("page", str(self.page)),
            ),
        ))
        root.children.append(S("embedded_fonts", Bare("no")))
        return root

    def _auto_junctions(self) -> None:
        """Add a junction wherever 3+ wire endpoints meet.

        KiCad treats two collinear wires that share an endpoint as one
        continuous net (no marker needed). But at a T-junction or 4-way
        intersection (3+ wire endpoints at a point), KiCad needs an
        explicit junction dot — otherwise it splits the wires into
        separate nets and ERC reports the downstream pins as
        pin_not_connected.

        Idempotent: skips points that already have an explicit junction.
        """
        from collections import Counter
        endpoints: Counter = Counter()
        for w in self.wires:
            endpoints[w.a] += 1
            endpoints[w.b] += 1
        existing = {snap_xy(j) for j in self.junctions}
        for pt, n in endpoints.items():
            if n >= 3 and pt not in existing:
                self.junctions.append(pt)
                existing.add(pt)

    def write(self, path: str | Path) -> None:
        self._auto_junctions()
        text = dump(self.to_sexp()) + "\n"
        Path(path).write_text(text)

    # ---- Validation ------------------------------------------------------

    def check_paren_balance(self) -> None:
        text = dump(self.to_sexp())
        depth = 0
        for ch in text:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError(f"sheet {self.name}: extra closing paren")
        if depth != 0:
            raise ValueError(f"sheet {self.name}: unbalanced parens (depth={depth})")
