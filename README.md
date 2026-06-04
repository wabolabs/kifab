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

If you'd rather author circuits in a dedicated HDL, [atopile](https://atopile.io),
[SKiDL](https://github.com/devbisme/skidl) and [tscircuit](https://tscircuit.com) are
worth a look — `kifab` keeps its spec format export-friendly as a future escape hatch.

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

A board repo provides declarative sheet specs plus a `BoardConfig`, then drives the
pipeline:

```sh
kifab sch      # declarative sheets -> .kicad_sch (+ ERC)
kifab board    # init board, import netlist, apply placement
kifab route    # critical pre-routes -> freerouting -> finish (pour/gap-fill)
kifab verify   # ERC + DRC, structured result for CI gating
kifab fab      # gerbers / drill / pick-and-place
kifab build    # all of the above
```

See [`tests/sample_board`](tests/sample_board) for a minimal end-to-end example.

## License

`kifab`'s code is **GPL-3.0-or-later**. This is both a deliberate choice (we want
reciprocal sharing) and a requirement: `kifab` imports KiCad's `pcbnew` Python module,
which is GPL-3.0-or-later, so the combined work must be GPL-compatible. `freerouting`
(also GPL) is invoked as a separate process and does not affect this.

**Using `kifab` does not make your board GPL.** The GPL covers `kifab`'s own source, not
the gerbers, schematics, or PCB files it generates — license your hardware however you
like. The reference board under `tests/sample_board/` is licensed **CERN-OHL-W-2.0**
(see its own README), not GPL.
