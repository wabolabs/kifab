# kifab sample board

A minimal blinky (power header → 330 Ω → LED, plus a decoupling cap) used as
kifab's end-to-end smoke test. It uses only stock KiCad symbols and footprints,
so it builds anywhere KiCad 9 + freerouting are installed.

```sh
# from this directory, with kifab installed and KiCad 9 + freerouting present:
kifab build --board kifab_board.py
# or stage-by-stage:
kifab prepare --board kifab_board.py   # sheets -> .kicad_sch -> populated board + placement
kifab route --board kifab_board.py
kifab verify --board kifab_board.py
kifab fab --board kifab_board.py
```

Outputs land under `build/` (git-ignored).

## License

**Hardware: CERN-OHL-W-2.0.** This reference design is licensed under the CERN
Open Hardware Licence Version 2 — Weakly Reciprocal. It is *not* GPL: kifab (the
GPL tool) builds it, but the GPL covers kifab's own source, not this board.

Full text: https://ohwr.org/cern_ohl_w_v2.txt
