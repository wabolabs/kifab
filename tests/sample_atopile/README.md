# kifab sample — atopile frontend

The same blinky as [`../sample_board`](../sample_board), but **captured in atopile**
(`main.ato` + `ato.yaml`) instead of kifab's sheet specs. It demonstrates the atopile
frontend: atopile compiles the `.ato` to a populated KiCad board + BOM, and kifab does
geometry, placement, freerouting, copper pour, the DRC gate, and fab export on top.

```sh
ato sync                              # resolve atopile deps for main.ato
kifab build --board kifab_board.py    # ato build -> kifab layout automation -> gerbers
```

Outputs land under `build/` (git-ignored).

## Requirements

- A working **atopile** on `PATH`. Current atopile needs **Python 3.14**, separate from
  KiCad's `pcbnew` Python — kifab runs `ato` as a subprocess, so the two interpreters
  never share an environment. (On a host where atopile is broken or absent, the
  atopile e2e test skips; the kifab-native sample still runs.)
- KiCad 9 (`kicad-cli` + `pcbnew`) and freerouting, as for any kifab board.

## Template note

atopile's `ato.yaml` schema and standard-library import paths change between releases.
`main.ato`/`ato.yaml` here target the 0.12.x line; adjust the imports/version pin for
your installed atopile. kifab is version-agnostic — it only ingests the
`layouts/<target>/<target>.kicad_pcb` atopile produces.

## License

**Hardware: CERN-OHL-W-2.0** (as for the kifab-native sample). The GPL kifab tool and the
MIT atopile compiler build it; neither makes this board their license.
