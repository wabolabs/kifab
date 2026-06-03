# SPDX-License-Identifier: GPL-3.0-or-later
"""Layer + stackup S-expression builders, dispatched on StackupPreset.

Generalizes sparkops' hard-coded 4-layer JLC04161H stackup into named presets
so 2-layer (autofeeder, dieselfire) and 4-layer (sparkops) boards share one
generator.
"""

from __future__ import annotations

from ..config import StackupPreset
from ..sexp import Bare, S, Sym


def make_layers(preset: StackupPreset) -> Sym:
    """KiCad 9 layer-ID assignments. Inner copper only for 4-layer presets."""
    copper: list[Sym] = [S(0, "F.Cu", Bare("signal"))]
    if preset is StackupPreset.FOUR_LAYER_JLC04161H:
        copper.append(S(1, "In1.Cu", Bare("power"), "GND"))
        copper.append(S(2, "In2.Cu", Bare("power"), "PWR"))
    copper.append(S(31, "B.Cu", Bare("signal")))

    tech = [
        S(9,  "F.Adhes",   Bare("user"), "F.Adhesive"),
        S(11, "B.Adhes",   Bare("user"), "B.Adhesive"),
        S(13, "F.Paste",   Bare("user")),
        S(15, "B.Paste",   Bare("user")),
        S(5,  "F.SilkS",   Bare("user"), "F.Silkscreen"),
        S(7,  "B.SilkS",   Bare("user"), "B.Silkscreen"),
        S(33, "F.Mask",    Bare("user")),
        S(35, "B.Mask",    Bare("user")),
        S(17, "Dwgs.User", Bare("user"), "User.Drawings"),
        S(19, "Cmts.User", Bare("user"), "User.Comments"),
        S(21, "Eco1.User", Bare("user"), "User.Eco1"),
        S(23, "Eco2.User", Bare("user"), "User.Eco2"),
        S(25, "Edge.Cuts", Bare("user")),
        S(27, "Margin",    Bare("user")),
        S(37, "F.CrtYd",   Bare("user"), "F.Courtyard"),
        S(39, "B.CrtYd",   Bare("user"), "B.Courtyard"),
        S(41, "F.Fab",     Bare("user")),
        S(43, "B.Fab",     Bare("user")),
    ]
    return S("layers", *copper, *tech)


def _dielectric(name: str, dtype: str, thickness: float) -> Sym:
    return S("layer", name,
        S("type", dtype),
        S("thickness", thickness),
        S("material", "FR4"),
        S("epsilon_r", 4.5),
        S("loss_tangent", 0.02),
    )


def make_stackup(preset: StackupPreset) -> Sym:
    """Physical stackup. 1.6 mm total for both presets."""
    if preset is StackupPreset.FOUR_LAYER_JLC04161H:
        return S("stackup",
            S("layer", "F.SilkS", S("type", "Top Silk Screen"), S("color", "White")),
            S("layer", "F.Paste", S("type", "Top Solder Paste")),
            S("layer", "F.Mask", S("type", "Top Solder Mask"), S("color", "Green"), S("thickness", 0.01)),
            S("layer", "F.Cu", S("type", "copper"), S("thickness", 0.035)),
            _dielectric("dielectric 1", "prepreg", 0.2104),
            S("layer", "In1.Cu", S("type", "copper"), S("thickness", 0.0175)),
            _dielectric("dielectric 2", "core", 1.065),
            S("layer", "In2.Cu", S("type", "copper"), S("thickness", 0.0175)),
            _dielectric("dielectric 3", "prepreg", 0.2104),
            S("layer", "B.Cu", S("type", "copper"), S("thickness", 0.035)),
            S("layer", "B.Mask", S("type", "Bottom Solder Mask"), S("color", "Green"), S("thickness", 0.01)),
            S("layer", "B.Paste", S("type", "Bottom Solder Paste")),
            S("layer", "B.SilkS", S("type", "Bottom Silk Screen"), S("color", "White")),
            S("copper_finish", "ENIG"),
            S("dielectric_constraints", Bare("no")),
        )
    # Generic 2-layer 1.6 mm.
    return S("stackup",
        S("layer", "F.SilkS", S("type", "Top Silk Screen"), S("color", "White")),
        S("layer", "F.Paste", S("type", "Top Solder Paste")),
        S("layer", "F.Mask", S("type", "Top Solder Mask"), S("color", "Green"), S("thickness", 0.01)),
        S("layer", "F.Cu", S("type", "copper"), S("thickness", 0.035)),
        _dielectric("dielectric 1", "core", 1.51),
        S("layer", "B.Cu", S("type", "copper"), S("thickness", 0.035)),
        S("layer", "B.Mask", S("type", "Bottom Solder Mask"), S("color", "Green"), S("thickness", 0.01)),
        S("layer", "B.Paste", S("type", "Bottom Solder Paste")),
        S("layer", "B.SilkS", S("type", "Bottom Silk Screen"), S("color", "White")),
        S("copper_finish", "HASL"),
        S("dielectric_constraints", Bare("no")),
    )
