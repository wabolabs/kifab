# SPDX-License-Identifier: GPL-3.0-or-later
"""Symbol library loader.

Pulls symbol definitions verbatim from KiCad's stock libraries plus any
project-local `*.kicad_sym` files so we can embed them in the generated
schematic's `lib_symbols` cache. Also exposes pin geometry so callers can
compute wire endpoints when placing a part.

Unlike the original (which hard-coded the project's library path), the
project libraries are supplied by the caller — usually from
`BoardConfig.project_symbol_libs`.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from ..sexp import Sym, parse


STOCK_LIB_DIRS = [
    Path("/usr/share/kicad/symbols"),
    Path("/usr/local/share/kicad/symbols"),
]


@dataclass
class PinGeom:
    number: str
    name: str
    x: float
    y: float
    rotation: float  # KiCad pin rotation: 0=right, 90=up, 180=left, 270=down

    @property
    def dx(self) -> float:
        return math.cos(math.radians(self.rotation))

    @property
    def dy(self) -> float:
        return math.sin(math.radians(self.rotation))


class SymbolLibrary:
    """Resolves `Lib:Symbol` ids to KiCad symbol definitions + pin geometry.

    Args:
        project_libs: project-local `*.kicad_sym` files. Each is registered
            under its filename stem (so a file `autofeeder.kicad_sym` is the
            library `autofeeder:`). These take priority over stock libs of
            the same stem.
        stock_dirs: override the stock KiCad symbol search dirs (defaults to
            the standard install locations).
    """

    def __init__(
        self,
        project_libs: Iterable[Path] = (),
        stock_dirs: Iterable[Path] | None = None,
    ) -> None:
        self._files: dict[str, Path] = {}
        for d in (stock_dirs if stock_dirs is not None else STOCK_LIB_DIRS):
            d = Path(d)
            if d.is_dir():
                for f in d.glob("*.kicad_sym"):
                    self._files[f.stem] = f
        for lib in project_libs:
            lib = Path(lib)
            if lib.is_file():
                self._files[lib.stem] = lib

    def libs(self) -> list[str]:
        return sorted(self._files)

    @lru_cache(maxsize=None)
    def _lib_root(self, lib: str) -> Sym:
        if lib not in self._files:
            raise KeyError(f"symbol library {lib!r} not found in: {sorted(self._files)}")
        return parse(self._files[lib].read_text())

    def lookup(self, lib_id: str) -> Sym:
        """Return a deep copy of the `(symbol "Lib:Name" ...)` definition.

        The returned Sym has its top-level name rewritten to the full
        lib_id, but unit sub-symbols keep their original un-prefixed
        names (matching KiCad's own behaviour when caching into a
        schematic's `lib_symbols` block).

        Resolves `(extends "Base")` by merging the base symbol's
        graphics + pins into the derived symbol, the way KiCad does
        when caching extended symbols.
        """
        lib, name = lib_id.split(":", 1)
        root = self._lib_root(lib)
        for sym in root.find_all("symbol"):
            if sym.children and sym.children[0] == name:
                out = copy.deepcopy(sym)
                out.children[0] = lib_id
                # If this symbol extends another, splice in the base's
                # graphics + pin sub-symbols (KiCad stores them as
                # unit sub-symbols like "Base_0_1" / "Base_1_1").
                ext = out.find("extends")
                if ext and ext.children:
                    base_name = str(ext.children[0])
                    base = self._find_symbol_in_lib(lib, base_name)
                    if base is None:
                        raise KeyError(f"{lib_id} extends {base_name!r}, not found in {lib}")
                    out = self._merge_extends(out, base)
                return out
        raise KeyError(f"symbol {lib_id!r} not found")

    # Order KiCad expects inside a lib_symbol body.
    _HEADER_FIELDS = ("pin_numbers", "pin_names", "power", "exclude_from_sim", "in_bom", "on_board")

    def _merge_extends(self, derived: Sym, base: Sym) -> Sym:
        """Splice base symbol's headers + graphics into a derived symbol.

        KiCad's expected order inside `(symbol ...)`:
            name, header fields, properties, unit sub-symbols, embedded_fonts
        We rebuild the children list in that order, preferring the
        derived symbol's values when both define the same field, and
        rewrite the inherited unit symbol names so they reference the
        derived name rather than the base name (matches KiCad's own
        caching behaviour).
        """
        derived_name = derived.children[0]
        # derived_name is "Lib:Name" — the unit symbols should use just "Name"
        local_name = derived_name.split(":", 1)[1] if ":" in derived_name else derived_name
        base_name = base.children[0]
        # Bucket the derived symbol's children
        name = derived.children[0]
        d_headers: dict[str, Sym] = {}
        d_props: list[Sym] = []
        d_units: list[Sym] = []
        d_other: list[Sym] = []
        embedded = None
        for c in derived.children[1:]:
            if not isinstance(c, Sym):
                continue
            if c.head == "extends":
                continue  # already consumed
            if c.head in self._HEADER_FIELDS:
                d_headers[c.head] = c
            elif c.head == "property":
                d_props.append(c)
            elif c.head == "symbol":
                d_units.append(c)
            elif c.head == "embedded_fonts":
                embedded = c
            else:
                d_other.append(c)

        # Pull header/unit/embedded fields from base where derived doesn't override
        b_headers: dict[str, Sym] = {}
        b_units: list[Sym] = []
        b_embedded = None
        for c in base.children[1:]:
            if not isinstance(c, Sym):
                continue
            if c.head in self._HEADER_FIELDS and c.head not in d_headers:
                b_headers[c.head] = c
            elif c.head == "symbol":
                b_units.append(c)
            elif c.head == "embedded_fonts" and embedded is None:
                b_embedded = c

        merged_headers = {**b_headers, **d_headers}

        # Rebuild the children list in the canonical KiCad order
        new_children: list = [name]
        for h in self._HEADER_FIELDS:
            if h in merged_headers:
                new_children.append(copy.deepcopy(merged_headers[h]))
        new_children.extend(copy.deepcopy(p) for p in d_props)
        # Use derived symbol's own units if it has any, else inherit base's.
        # When inheriting, rewrite unit names from "Base_0_1" to "Local_0_1".
        for unit in (d_units or b_units):
            u = copy.deepcopy(unit)
            if u.children and isinstance(u.children[0], str) and u.children[0].startswith(base_name + "_"):
                u.children[0] = local_name + u.children[0][len(base_name):]
            new_children.append(u)
        new_children.extend(copy.deepcopy(o) for o in d_other)
        final_embedded = embedded or b_embedded
        if final_embedded is not None:
            new_children.append(copy.deepcopy(final_embedded))

        derived.children = new_children
        return derived

    def _find_symbol_in_lib(self, lib: str, name: str) -> Sym | None:
        root = self._lib_root(lib)
        for sym in root.find_all("symbol"):
            if sym.children and sym.children[0] == name:
                return sym
        return None

    def pins(self, lib_id: str) -> list[PinGeom]:
        """Return all pin geometries for a symbol (across units 0/1)."""
        sym = self.lookup(lib_id)
        pins: list[PinGeom] = []
        # Pins can live on the top-level symbol or inside unit symbols.
        for container in [sym] + sym.find_all("symbol"):
            for pin in container.find_all("pin"):
                at = pin.find("at")
                if at is None or len(at.children) < 2:
                    continue
                x = float(at.children[0])
                y = float(at.children[1])
                rot = float(at.children[2]) if len(at.children) >= 3 else 0.0
                num = pin.find("number")
                name = pin.find("name")
                pins.append(PinGeom(
                    number=str(num.children[0]) if num and num.children else "?",
                    name=str(name.children[0]) if name and name.children else "~",
                    x=x,
                    y=y,
                    rotation=rot,
                ))
        return pins
