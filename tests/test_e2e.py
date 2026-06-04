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

import subprocess

SAMPLE = Path(__file__).resolve().parent / "sample_board"
SAMPLE_ATO = Path(__file__).resolve().parent / "sample_atopile"


def _have_pcbnew() -> bool:
    return importlib.util.find_spec("pcbnew") is not None


def _have_freerouting() -> bool:
    return bool(
        shutil.which("freerouting")
        or os.environ.get("KIFAB_FREEROUTING_JAR")
        or Path("/opt/freerouting.jar").exists()
    )


def _ato_usable() -> bool:
    """A real `ato` subcommand runs cleanly (not just `ato --version`).

    atopile 0.12.x on Python 3.13 prints a version but crashes on every
    subcommand (kipy/protobuf import in configure.setup), and >=0.14 requires
    Python 3.14 — so guard on a subcommand actually succeeding.
    """
    if not shutil.which("ato"):
        return False
    try:
        r = subprocess.run(["ato", "build", "--help"], capture_output=True, text=True, timeout=60)
    except Exception:
        return False
    return r.returncode == 0 and "Uncaught" not in (r.stdout + r.stderr)


pytestmark = pytest.mark.skipif(
    not (shutil.which("kicad-cli") and _have_pcbnew() and _have_freerouting()),
    reason="needs kicad-cli + pcbnew + freerouting",
)


def _load_pipeline(sample_dir: Path):
    spec = importlib.util.spec_from_file_location("kifab_sample", sample_dir / "kifab_board.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kifab_sample"] = mod
    spec.loader.exec_module(mod)
    return mod.pipeline()


def _load_sample_pipeline():
    return _load_pipeline(SAMPLE)


def test_sample_board_builds_clean(tmp_path):
    pl = _load_sample_pipeline()
    # Redirect outputs into tmp so the test is hermetic.
    cfg = pl.cfg
    cfg.sch_path = tmp_path / "sample.kicad_sch"
    cfg.pcb_path = tmp_path / "sample.kicad_pcb"
    cfg.fab_dir = tmp_path / "fab"
    cfg.work_dir = tmp_path / "work"

    # freerouting is a stochastic autorouter — on this deliberately cramped
    # 20x15 sample it can occasionally leave copper a hair under the clearance
    # min. Re-running the route is the standard remedy; allow one retry.
    ok = pl.build()
    if not ok:
        pl.route()
        ok = pl.verify()
        pl.fab()
    assert ok, "pipeline reported ERC/DRC failures after a route retry"

    # Backend-agnostic: a top-copper gerber + an edge-cuts layer exist somewhere
    # under the fab dir (kicad-cli names F_Cu/Edge_Cuts; KiKit names CuTop/EdgeCuts).
    top_cu = list(cfg.fab_dir.glob("**/*Cu*Top*.g*")) + list(cfg.fab_dir.glob("**/*F_Cu*.g*"))
    edge = list(cfg.fab_dir.glob("**/*Edge*Cuts*.g*")) + list(cfg.fab_dir.glob("**/*EdgeCuts*.g*"))
    assert top_cu, "no top-copper gerber produced"
    assert edge, "no edge-cuts gerber produced"
    assert (cfg.fab_dir / "sample-cpl.csv").exists()


@pytest.mark.skipif(not _ato_usable(), reason="needs a working atopile (>=0.14 -> Python 3.14)")
def test_atopile_frontend_builds_clean(tmp_path):
    # Resolve dependencies for the .ato sample, then build the whole board via
    # kifab using the atopile frontend (ato build -> kifab geometry/place/route/
    # finish/DRC/fab).
    subprocess.run(["ato", "sync"], cwd=str(SAMPLE_ATO), capture_output=True, text=True)
    pl = _load_pipeline(SAMPLE_ATO)
    cfg = pl.cfg
    cfg.pcb_path = tmp_path / "atosample.kicad_pcb"
    cfg.fab_dir = tmp_path / "fab"
    cfg.work_dir = tmp_path / "work"

    ok = pl.build()
    if not ok:                       # stochastic freerouting — one retry
        pl.route()
        ok = pl.verify()
        pl.fab()
    assert ok, "atopile-frontend pipeline reported DRC failures after a route retry"
    # kifab stamped its outline (edge-cuts present) and produced gerbers + BOM.
    assert list(cfg.fab_dir.glob("**/*Edge*Cuts*.g*")) + list(cfg.fab_dir.glob("**/*EdgeCuts*.g*"))
    assert list(cfg.fab_dir.glob("**/*Cu*Top*.g*")) + list(cfg.fab_dir.glob("**/*F_Cu*.g*"))
