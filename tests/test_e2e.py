# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end pipeline test on the sample board.

Skipped unless the full toolchain is present: kicad-cli, the pcbnew Python
module, and a freerouting (PATH binary or $KIFAB_FREEROUTING_JAR / /opt JAR).
This is the test the CI container is built to run green.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parent / "sample_board"


def _have_pcbnew() -> bool:
    return importlib.util.find_spec("pcbnew") is not None


def _have_freerouting() -> bool:
    return bool(
        shutil.which("freerouting")
        or os.environ.get("KIFAB_FREEROUTING_JAR")
        or Path("/opt/freerouting.jar").exists()
    )


pytestmark = pytest.mark.skipif(
    not (shutil.which("kicad-cli") and _have_pcbnew() and _have_freerouting()),
    reason="needs kicad-cli + pcbnew + freerouting",
)


def _load_sample_pipeline():
    spec = importlib.util.spec_from_file_location("kifab_sample", SAMPLE / "kifab_board.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kifab_sample"] = mod
    spec.loader.exec_module(mod)
    return mod.pipeline()


def test_sample_board_builds_clean(tmp_path):
    pl = _load_sample_pipeline()
    # Redirect outputs into tmp so the test is hermetic.
    cfg = pl.cfg
    cfg.sch_path = tmp_path / "sample.kicad_sch"
    cfg.pcb_path = tmp_path / "sample.kicad_pcb"
    cfg.fab_dir = tmp_path / "fab"
    cfg.work_dir = tmp_path / "work"

    ok = pl.build()
    assert ok, "pipeline reported ERC/DRC failures"

    gerbers = cfg.fab_dir / "gerbers"
    assert (gerbers / "sample-F_Cu.gtl").exists()
    assert (gerbers / "sample-Edge_Cuts.gm1").exists()
    assert (cfg.fab_dir / "sample-cpl.csv").exists()
