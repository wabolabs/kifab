# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto-route via freerouting (Specctra DSN/SES round-trip through pcbnew).

    .kicad_pcb  -> ExportSpecctraDSN -> .dsn
    .dsn        -> freerouting        -> .ses
    .ses        -> ImportSpecctraSES  -> .kicad_pcb (tracks added)

Unifies the three boards' divergent invocations (autofeeder used
`java -jar /opt/freerouting.jar -mp 15`, dieselfire a bundled binary `-mp 12`,
sparkops a JAR `-mp 25`) behind one resolver and one config knob
(`BoardConfig.freerouting`).

freerouting is GPL-3.0 but runs as a separate process (arm's-length), so it does
not affect kifab's own licensing.

Resolution order for the router:
  1. `cfg.freerouting.jar` if set.
  2. `freerouting` on PATH (native binary).
  3. `$KIFAB_FREEROUTING_JAR` (run via `java -jar`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from ..config import BoardConfig


def _resolve_router(cfg: BoardConfig) -> list[str]:
    """Return the base argv for invoking freerouting."""
    jar = cfg.freerouting.jar
    if jar:
        return _java_jar(Path(jar))
    binary = shutil.which("freerouting")
    if binary:
        return [binary]
    env_jar = os.environ.get("KIFAB_FREEROUTING_JAR")
    if env_jar and Path(env_jar).exists():
        return _java_jar(Path(env_jar))
    raise RuntimeError(
        "freerouting not found. Install it so `freerouting` is on PATH, set "
        "BoardConfig.freerouting.jar, or export KIFAB_FREEROUTING_JAR=/path/to/freerouting.jar"
    )


def _java_jar(jar: Path) -> list[str]:
    if not jar.exists():
        raise RuntimeError(f"freerouting JAR not found: {jar}")
    if not shutil.which("java"):
        raise RuntimeError("java not on PATH; install OpenJDK 17+ to use the freerouting JAR")
    return ["java", "-jar", str(jar)]


def export_dsn(cfg: BoardConfig, dsn: Path) -> None:
    import pcbnew  # lazy: only needed when actually routing
    board = pcbnew.LoadBoard(str(cfg.pcb_path))
    if not pcbnew.ExportSpecctraDSN(board, str(dsn)):
        raise RuntimeError("ExportSpecctraDSN returned False")


def run_freerouting(cfg: BoardConfig, dsn: Path, ses: Path) -> None:
    base = _resolve_router(cfg)
    cmd = base + ["-de", str(dsn), "-do", str(ses), "-mp", str(cfg.freerouting.passes)]
    if cfg.freerouting.threads:
        cmd += ["-mt", str(cfg.freerouting.threads)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=cfg.freerouting.timeout_s)
    if not ses.exists():
        raise RuntimeError(
            f"freerouting produced no SES.\nCMD: {' '.join(cmd)}\n"
            + (proc.stdout + proc.stderr)[-2000:]
        )


def import_ses(cfg: BoardConfig, ses: Path) -> None:
    import pcbnew
    board = pcbnew.LoadBoard(str(cfg.pcb_path))
    if not pcbnew.ImportSpecctraSES(board, str(ses)):
        raise RuntimeError("ImportSpecctraSES returned False")
    board.Save(str(cfg.pcb_path))


def autoroute(cfg: BoardConfig) -> None:
    """Full DSN -> freerouting -> SES round-trip on cfg.pcb_path."""
    cfg.work_dir.mkdir(parents=True, exist_ok=True)
    dsn = cfg.work_dir / f"{cfg.project_name}.dsn"
    ses = cfg.work_dir / f"{cfg.project_name}.ses"
    export_dsn(cfg, dsn)
    run_freerouting(cfg, dsn, ses)
    import_ses(cfg, ses)
