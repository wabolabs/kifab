# SPDX-License-Identifier: GPL-3.0-or-later
"""kifab command-line entry point.

Usage:
    kifab <stage> [--board MODULE]

Stages: sch | board | route | verify | fab | build

The board repo supplies a module exposing `pipeline() -> kifab.Pipeline`. It is
located via, in order: `--board MODULE`, the `$KIFAB_BOARD` env var, or a
`kifab_board` module importable from the current directory.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import sys
from pathlib import Path

from .pipeline import Pipeline

STAGES = ("sch", "board", "route", "verify", "fab", "build")


def _load_pipeline(spec: str | None) -> Pipeline:
    spec = spec or os.environ.get("KIFAB_BOARD") or "kifab_board"
    mod = None
    # Allow "path/to/file.py" as well as a dotted module name.
    if spec.endswith(".py") or "/" in spec:
        path = Path(spec).resolve()
        if not path.exists():
            sys.exit(f"kifab: board spec file not found: {path}")
        msp = importlib.util.spec_from_file_location("kifab_board", path)
        mod = importlib.util.module_from_spec(msp)
        msp.loader.exec_module(mod)  # type: ignore[union-attr]
    else:
        sys.path.insert(0, str(Path.cwd()))
        try:
            mod = importlib.import_module(spec)
        except ModuleNotFoundError:
            sys.exit(
                f"kifab: could not import board module {spec!r}. Pass --board, set "
                "$KIFAB_BOARD, or add a kifab_board.py exposing pipeline()."
            )
    if not hasattr(mod, "pipeline"):
        sys.exit(f"kifab: board module {spec!r} has no pipeline() function")
    pl = mod.pipeline()
    if not isinstance(pl, Pipeline):
        sys.exit("kifab: pipeline() must return a kifab.Pipeline")
    return pl


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kifab", description="Code-to-PCB pipeline for KiCad.")
    parser.add_argument("stage", choices=STAGES, help="pipeline stage to run")
    parser.add_argument("--board", help="board spec module or path/to/kifab_board.py")
    args = parser.parse_args(argv)

    pl = _load_pipeline(args.board)
    if args.stage == "verify":
        return 0 if pl.verify() else 1
    if args.stage == "build":
        return 0 if pl.build() else 1
    getattr(pl, args.stage)()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
