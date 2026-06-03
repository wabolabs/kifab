# SPDX-License-Identifier: GPL-3.0-or-later
"""ERC + DRC via kicad-cli, parsed into a structured result for CI gating."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import BoardConfig


@dataclass
class CheckResult:
    kind: str                       # "erc" | "drc"
    violations: int = 0
    unconnected: int = 0
    report: Path | None = None
    details: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.violations == 0 and self.unconnected == 0


def _run_json(cmd: list[str], out: Path) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmd, check=False, capture_output=True, text=True)
    if not out.exists():
        return {}
    try:
        return json.loads(out.read_text())
    except json.JSONDecodeError:
        return {}


def run_erc(cfg: BoardConfig) -> CheckResult:
    out = cfg.fab_dir / f"{cfg.project_name}-erc.json"
    data = _run_json(
        ["kicad-cli", "sch", "erc", "--format", "json", "--severity-error",
         "-o", str(out), str(cfg.sch_path)],
        out,
    )
    sheets = data.get("sheets", [])
    details: list[str] = []
    n = 0
    for sh in sheets:
        for v in sh.get("violations", []):
            n += 1
            if len(details) < 40:
                details.append(v.get("description", v.get("type", "?")))
    return CheckResult("erc", violations=n, report=out, details=details)


def run_drc(cfg: BoardConfig) -> CheckResult:
    out = cfg.fab_dir / f"{cfg.project_name}-drc.json"
    data = _run_json(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
         "-o", str(out), str(cfg.pcb_path)],
        out,
    )
    violations = data.get("violations", [])
    unconnected = data.get("unconnected_items", [])
    details = [v.get("description", v.get("type", "?")) for v in violations[:40]]
    return CheckResult(
        "drc",
        violations=len(violations),
        unconnected=len(unconnected),
        report=out,
        details=details,
    )
