# kifab

**Code-to-PCB pipeline for KiCad.** Generate a hierarchical KiCad 9 schematic from
declarative Python, build and place the board, auto-route with
[freerouting](https://github.com/freerouting/freerouting), pour copper, run DRC, and
export fabrication outputs (gerbers / drill / pick-and-place) — all headless and
reproducible.

`kifab` is the shared library extracted from three boards that had each grown a
copy-pasted, drifting version of the same pipeline (autofeeder, dieselfire,
sparkops-communicator). One versioned package now drives them all.

## Why

- **One source of truth.** Bug fixes and accuracy improvements land once, not three times.
- **Reviewable diffs.** Your design is Python + a generated `.kicad_sch`/`.kicad_pcb`,
  so every change is a readable git diff instead of a binary blob.
- **Reproducible.** Deterministic UUIDs and a pinned toolchain mean regenerating the
  board byte-for-byte in CI is the norm, not a surprise.

## What it is (and isn't)

`kifab` is a **hybrid**: it owns the parts that are genuinely bespoke — the declarative
schematic generator (correct hierarchical instance paths, grid snapping) and the
freerouting glue + post-route finishing (gap-fill, GND via-grid, island bonding) — and
**leans on mature OSS for the commodity parts**:

| Concern | Backend |
| --- | --- |
| KiCad S-expression read/write | [kiutils](https://pypi.org/project/kiutils/) / [kicad-skip](https://github.com/psychogenic/kicad-skip) (behind `kifab.sexp`) |
| Fab export / panelization / DRC presets | [KiKit](https://github.com/yaqwsx/KiKit) (`kifab[fab]`) |
| Headless KiCad ops (ERC, netlist, gerbers) | `kicad-cli` |
| Autorouting | `freerouting` |

## Frontends — kifab sheets or atopile

The *capture* step (circuit → populated KiCad board) is pluggable. Everything
downstream — placement, freerouting, copper pour/finishing, the DRC gate, fab export —
is the same regardless of how the board was captured.

| Frontend | Capture | When |
| --- | --- | --- |
| **kifab** (default) | Declarative Python sheet specs → reviewable `.kicad_sch` → netlist | You want a real KiCad schematic and ERC, no extra toolchain |
| **[atopile](https://atopile.io)** | `.ato` DSL → `ato build` → populated `.kicad_pcb` + BOM | You want atopile's typed modules, validation, and package reuse |

With the atopile frontend, **atopile owns capture** (types, validation, footprint
selection, BOM) and **kifab owns layout automation** (placement, autorouting, pour,
DRC gate, fab) — the two things atopile leaves to the KiCad GUI. Select it by setting
`BoardConfig(atopile=AtopileConfig(project_dir=..., target="default"))`; kifab runs
`ato build`, ingests `layouts/<target>/<target>.kicad_pcb`, and stamps its own
outline/stackup/net classes. See [`tests/sample_atopile`](tests/sample_atopile).

> **Note:** kifab calls `ato` as a *subprocess*, so atopile lives in its own Python
> environment — which is necessary because current atopile needs Python 3.14 while
> KiCad's `pcbnew` is tied to its own (3.13) Python. Put `ato` on `PATH`; the two
> interpreters never have to meet.

For other code-first EDA, [SKiDL](https://github.com/devbisme/skidl) and
[tscircuit](https://tscircuit.com) are also worth a look.

## System requirements

These are **not** pip-installable and must be on the host:

- **KiCad 9+** — provides `kicad-cli` and the `pcbnew` Python module
  (GPL-3.0-or-later; this is why `kifab` is GPL — see [License](#license)).
- **freerouting** — on `PATH` as `freerouting`, or set `$KIFAB_FREEROUTING_JAR`.
- **Java 17+** — only if you use the freerouting JAR rather than the native binary.

## Install

```sh
uv add "kifab @ git+https://github.com/wabolabs/kifab@v0.1.0"
# or
pip install "kifab[fab] @ git+https://github.com/wabolabs/kifab@v0.1.0"
```

## Usage

A board repo provides a `BoardConfig` plus a capture frontend (kifab sheet specs or
atopile) and drives the pipeline:

```sh
kifab prepare  # frontend -> populated board (+ kifab geometry), then placement
kifab route    # critical pre-routes -> freerouting -> finish (pour/gap-fill)
kifab verify   # ERC (kifab frontend) + DRC, structured result for CI gating
kifab fab      # gerbers / drill / pick-and-place
kifab build    # all of the above
```

See [`tests/sample_board`](tests/sample_board) (kifab frontend) and
[`tests/sample_atopile`](tests/sample_atopile) (atopile frontend) for end-to-end examples.

## License

`kifab`'s code is **GPL-3.0-or-later**. This is both a deliberate choice (we want
reciprocal sharing) and a requirement: `kifab` imports KiCad's `pcbnew` Python module,
which is GPL-3.0-or-later, so the combined work must be GPL-compatible. `freerouting`
(also GPL) is invoked as a separate process and does not affect this.

**Using `kifab` does not make your board GPL.** The GPL covers `kifab`'s own source, not
the gerbers, schematics, or PCB files it generates — license your hardware however you
like. The reference board under `tests/sample_board/` is licensed **CERN-OHL-W-2.0**
(see its own README), not GPL.
