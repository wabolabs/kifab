# Migrating a board onto kifab

This is the recipe for moving one of the existing boards (autofeeder,
dieselfire, sparkops-communicator) off its private copy of the pipeline and onto
the shared `kifab` package. Do **one board at a time** and validate against its
committed fabrication output before deleting the old code — these are working
boards.

Recommended order (lowest risk first):
1. **sparkops-communicator** — kifab was seeded from it, so the schematic
   generator is byte-for-byte the same code; migration is mostly import-path
   swaps + deleting the vendored `tools/`.
2. **autofeeder** — single sheet, 2-layer; small surface area.
3. **dieselfire** — has no schematic today; gains one (author sheet specs), and
   its finishing functions become the shared `kifab.board.finish`.

## What a migrated board repo looks like

```
hardware/kicad/
  kifab_board.py          # config() + build_schematic() + placement_plan() + critical_routes() + pipeline()
  sheet_specs/*.py        # declarative sheets (import kifab.sch)  [hierarchical boards]
  symbols/  *.pretty/     # project-local libs only
pyproject.toml            # depends on a pinned kifab
.github/workflows/board.yml  # 10 lines calling wabolabs/kifab board.yml
```

`tests/sample_board/kifab_board.py` in this repo is the canonical template.

## Steps

1. **Add the dependency.** Pin kifab in the board repo's `pyproject.toml`:
   `kifab[fab] @ git+https://github.com/wabolabs/kifab@v0.1.0`.

2. **Write `kifab_board.py`.** Port the board's constants into a `BoardConfig`
   (size, `StackupPreset`, `netclasses`, `zone`, paths, `project_symbol_libs`,
   `footprint_dirs`). Map the old per-board specifics:
   | old (per board) | new (kifab) |
   | --- | --- |
   | board W×H, layer count | `BoardConfig.board_w/h`, `.stackup` |
   | `PLACEMENT` / `OVERRIDES` dict | `PlacementPlan.overrides` |
   | `SHEET_ZONES` | `PlacementPlan.sheet_zones` (`Zone`) |
   | critical routes | `route_critical.Route` list |
   | `FULL_GND_REFS` | `ZoneConfig.full_connect_refs` |
   | thermal default (full vs relief) | `ZoneConfig.default_pad_connection` |
   | freerouting passes / jar | `FreeroutingConfig` |

3. **Port the schematic.** Point each `sheet_specs/*.py` at `kifab.sch`
   (`from kifab import Sheet, Root, SymbolLibrary`). Pass `project=`,
   `project_name=`, `project_uuid=` from the config. Keep the board's existing
   sheet UUIDs and `root_uuid` so KiCad annotation/instance paths are unchanged.
   dieselfire: author sheet specs for its 44 components; drop the hand-listed
   `NET_NAMES` (nets now derive from the schematic netlist).

4. **Regenerate and diff.** Run `kifab build --board hardware/kicad/kifab_board.py`
   and compare against the committed baseline:
   - ERC clean; DRC no *new* violations (autofeeder keeps its known
     1×`/CC2` unconnected, no regressions).
   - net/geometry equivalence on gerbers (tolerate cosmetic ordering diffs).
   - open the regenerated `.kicad_pcb` once in the KiCad GUI to eyeball
     placement/routing/zones vs. pre-migration.

5. **Delete the old pipeline.** Remove the vendored `tools/sch_gen`,
   `pcb_*`, and the monolith (`autofeeder_pcb.py` / `pipeline.py`). Wire the
   repo's CI to the reusable workflow:
   ```yaml
   jobs:
     build:
       uses: wabolabs/kifab/.github/workflows/board.yml@v0.1.0
       with:
         board: hardware/kicad/kifab_board.py
   ```

## Notes / gotchas

- **Hierarchical net names** are sheet-path-prefixed (`+5V` → `/+5V`,
  a sub-sheet label → `/sheet/NAME`). kifab's `route_critical` and `finish`
  already normalize friendly names; if you reference a net by string elsewhere,
  expect the prefix.
- **Width-critical nets** (power/RF) get their width from `route_critical`
  pre-routes, not from freerouting (which routes bulk digital at the DSN default
  width — see README). This matches the original boards' hybrid strategy.
- **Headless zone fill**: on some KiCad builds `ZONE_FILLER` can't run headless;
  `finish.pour_ground` then defines + stitches zones but leaves them unfilled
  (KiCad fills on open). DRC stays clean because the via grid carries GND.
- **freerouting**: prefer the official JAR (`FreeroutingConfig.jar` /
  `$KIFAB_FREEROUTING_JAR`); distro `freerouting` binaries are often broken
  headless.
