# SPDX-License-Identifier: GPL-3.0-or-later
"""Schematic-generation tests. Skipped when stock KiCad symbol libs are absent."""

from __future__ import annotations

import pytest

from kifab import BoardConfig, Root, Sheet, SymbolLibrary
from kifab.sexp import dump

_lib = SymbolLibrary()
_has_device = "Device" in _lib.libs()
needs_symbols = pytest.mark.skipif(not _has_device, reason="stock KiCad symbol libs not installed")


@needs_symbols
def test_symbol_library_resolves_stock_symbol():
    sym = _lib.lookup("Device:R")
    assert sym.children[0] == "Device:R"
    pins = _lib.pins("Device:R")
    assert {p.number for p in pins} == {"1", "2"}


@needs_symbols
def test_sheet_builds_and_balances(tmp_path):
    cfg = BoardConfig(project="demo", project_name="demo", root_uuid="root-uuid", repo_root=tmp_path)
    s = Sheet(name="power", uuid=cfg.uid("sheet/power"), page=2,
              project="demo", project_name="demo", project_uuid=cfg.root_uuid, lib=_lib)
    s.label("V3V3", "input", at=(40, 40), side="left")
    r = s.add("R1", "Device:R", "10k", at=(50, 40), rotation=90,
              footprint="Resistor_SMD:R_0603_1608Metric")
    s.wire((40, 40), r.pin_xy(1))
    s.no_connect(r.pin_xy(2))
    s.check_paren_balance()
    out = dump(s.to_sexp())
    assert '"R1"' in out and "Device:R" in out
    # ref auto-annotation: R1 already ends in digit, stays R1
    assert '"R1"' in out


@needs_symbols
def test_ref_auto_annotation_appends_digit(tmp_path):
    cfg = BoardConfig(project="demo", project_name="demo", root_uuid="u", repo_root=tmp_path)
    s = Sheet(name="t", uuid=cfg.uid("s/t"), page=1, project="demo", lib=_lib)
    c = s.add("R_PULLUP", "Device:R", "10k", at=(10, 10))
    assert c.ref == "R_PULLUP1"  # non-digit-terminated ref gets a "1" so KiCad sees it annotated


@needs_symbols
def test_root_round_trips_subsheet(tmp_path):
    cfg = BoardConfig(project="demo", project_name="demo", root_uuid="root-uuid", repo_root=tmp_path)
    sheets_dir = tmp_path / "sheets"
    sheets_dir.mkdir()
    # Build a sub-sheet that exports one hierarchical label.
    s = Sheet(name="power", uuid=cfg.uid("sheet/power"), page=2,
              project="demo", project_name="demo", project_uuid=cfg.root_uuid, lib=_lib)
    s.label("V3V3", "input", at=(40, 40), side="left")
    s.add("R1", "Device:R", "10k", at=(50, 40))
    s.write(sheets_dir / "power.kicad_sch")

    r = Root(uuid=cfg.root_uuid, sub_sheets_root=tmp_path, project="demo", project_name="demo")
    r.add_subsheet("power", "sheets/power.kicad_sch", at=(30, 30), size=(40, 40),
                   uuid="placeholder", page=2)
    r.check_paren_balance()
    out = dump(r.to_sexp())
    assert '"power"' in out and "V3V3" in out
