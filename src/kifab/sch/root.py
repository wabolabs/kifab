# SPDX-License-Identifier: GPL-3.0-or-later
"""Root sheet builder — emits the top-level .kicad_sch with sheet symbols + same-name labels.

For each sub-sheet, parses its .kicad_sch for hierarchical_label entries and auto-derives
the sheet symbol's pin set. Matching local labels are placed at each pin coordinate so
same-name pins across sheets unify by net (KiCad treats two labels with the same name as
the same net).

If a root spec declares a sub-sheet pin via `pin_order` that the corresponding sub-sheet
does not export, raises ValueError — catches hier-label mismatches up-front rather than
during ERC.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..sexp import Bare, S, Sym, dump, parse
from .sheet import GENERATOR, GENERATOR_VERSION, SCH_VERSION, det_uuid, snap, snap_xy


@dataclass
class SubSheetPin:
    name: str
    direction: str  # input | output | bidirectional | passive
    side: str       # "left" | "right" — which edge of the sheet symbol the pin sits on
    at: tuple[float, float]
    label_at: tuple[float, float] = (0.0, 0.0)  # end of stub wire, where the label sits
    uuid: str = ""


@dataclass
class HierLabelInfo:
    direction: str
    side: str  # derived from the hier label's rotation in the sub-sheet


@dataclass
class SubSheetRef:
    name: str
    sch_file: str
    at: tuple[float, float]
    size: tuple[float, float]
    uuid: str
    page: int
    pin_order: list[str] | None = None
    side_override: dict[str, str] | None = None  # per-pin side override
    pins: list[SubSheetPin] = field(default_factory=list)


def parse_sheet_uuid(sch_path: Path) -> str:
    """Extract the (uuid X) at the top of a generated sub-sheet .kicad_sch.

    KiCad requires the sheet symbol's UUID in root to match the sub-sheet's
    own file UUID for hierarchical instance paths to resolve correctly. If
    they don't match, components show as `R?` and ERC floods with
    duplicate_reference + pin_not_connected.
    """
    text = sch_path.read_text()
    root = parse(text)
    u = root.find("uuid")
    if u is None or not u.children:
        raise ValueError(f"sub-sheet {sch_path} has no top-level (uuid ...)")
    return str(u.children[0])


def parse_hier_labels(sch_path: Path) -> dict[str, HierLabelInfo]:
    """Extract hier label name → {direction, side} from a sub-sheet .kicad_sch.

    Side is derived from the hier label's rotation: rotation=180 (the convention
    Sheet.label sets when called with side='left') maps to "left"; everything
    else maps to "right".
    """
    text = sch_path.read_text()
    root = parse(text)
    out: dict[str, HierLabelInfo] = {}
    for child in root.children:
        if not isinstance(child, Sym) or child.head != "hierarchical_label":
            continue
        name: str | None = None
        for c in child.children:
            if isinstance(c, str) and not isinstance(c, Bare) and name is None:
                name = c
                break
        shape = child.find("shape")
        at = child.find("at")
        if name is None or shape is None or not shape.children:
            continue
        direction = str(shape.children[0])
        rotation = 0.0
        if at is not None and len(at.children) >= 3:
            try:
                rotation = float(at.children[2])
            except (TypeError, ValueError):
                rotation = 0.0
        side = "left" if abs(rotation - 180.0) < 1.0 else "right"
        out[name] = HierLabelInfo(direction=direction, side=side)
    return out


class Root:
    """Root sheet builder. Generates the top-level KiCad-9 hierarchical schematic.

    Example:
        r = Root(
            uuid="85f2dcbb-d267-41d2-b366-8c7fe44646a3",
            sub_sheets_root=Path("hardware/kicad/autofeeder"),
            project="autofeeder", project_name="autofeeder",
        )
        r.add_subsheet("power", "sheets/power.kicad_sch",
                       at=(30, 30), size=(60, 130),
                       uuid="11111111-1111-1111-1111-111111111111", page=2)
        r.check_paren_balance()
        r.write("hardware/kicad/autofeeder/autofeeder.kicad_sch")
    """

    def __init__(
        self,
        uuid: str,
        sub_sheets_root: Path | str,
        project: str = "kifab",
        project_name: str = "kifab",
        title: str = "root",
        rev: str = "0.1",
        date: str = "2026-01-01",
        company: str = "",
        paper: str = "A2",
        comments: tuple[str, ...] = (),
    ) -> None:
        self.uuid = uuid
        self.sub_sheets_root = Path(sub_sheets_root)
        self.project = project
        self.project_name = project_name
        self.title = title
        self.rev = rev
        self.date = date
        self.company = company
        self.paper = paper
        self.comments = comments
        self.sub_sheets: list[SubSheetRef] = []

    def _u(self, seed: str) -> str:
        return det_uuid(self.project, seed)

    def add_subsheet(
        self,
        name: str,
        sch_file: str,
        at: tuple[float, float],
        size: tuple[float, float],
        uuid: str,
        page: int,
        pin_order: list[str] | None = None,
        side_override: dict[str, str] | None = None,
    ) -> SubSheetRef:
        # KiCad requires the sheet symbol UUID at root to match the
        # sub-sheet's own file UUID — otherwise hierarchical instance paths
        # don't resolve and every component shows as "R?" in ERC. Read the
        # sub-sheet's actual UUID and override whatever the spec passed.
        actual_uuid = parse_sheet_uuid(self.sub_sheets_root / sch_file)
        if uuid != actual_uuid:
            # Spec's uuid was a placeholder/hint — use the file's real UUID.
            uuid = actual_uuid
        sub = SubSheetRef(
            name=name,
            sch_file=sch_file,
            at=snap_xy(at),
            size=size,
            uuid=uuid,
            page=page,
            pin_order=list(pin_order) if pin_order is not None else None,
            side_override=dict(side_override) if side_override is not None else None,
        )
        self.sub_sheets.append(sub)
        return sub

    def _resolve_pins(self) -> None:
        for sub in self.sub_sheets:
            sch_path = self.sub_sheets_root / sub.sch_file
            label_info = parse_hier_labels(sch_path)
            if not label_info:
                raise ValueError(
                    f"sub-sheet {sub.name!r} at {sch_path}: no hierarchical_label entries found"
                )
            if sub.pin_order is not None:
                missing = [p for p in sub.pin_order if p not in label_info]
                if missing:
                    raise ValueError(
                        f"sub-sheet {sub.name!r}: pin(s) declared in root spec but not exported by "
                        f"{sub.sch_file}: {missing}. Either remove from the root spec or add a "
                        f"matching hierarchical_label in the sub-sheet's sheet_specs file."
                    )
                names = sub.pin_order
            else:
                names = sorted(label_info.keys())

            # Snap everything to the 1.27mm grid so pins, wire stubs, and labels
            # all land on KiCad's connection grid (otherwise ERC flags
            # endpoint_off_grid). Snapping `at` AND `size` ensures the right
            # edge x = at_x + size_w is also on grid.
            override = sub.side_override or {}
            at_x = snap(sub.at[0])
            at_y = snap(sub.at[1])
            size_w = snap(sub.size[0])
            size_h = snap(sub.size[1])
            x_left = at_x
            x_right = at_x + size_w
            y_top = at_y + 10.16  # 8 grid units below the top edge
            spacing = 7.62        # 6 grid units between pins
            stub_len = 2.54       # 2 grid units — short enough that adjacent
                                  # sheets' labels don't collide in narrow gaps

            left_count = 0
            right_count = 0
            pins: list[SubSheetPin] = []
            for name in names:
                info = label_info[name]
                side = override.get(name, info.side)
                if side == "left":
                    x = x_left
                    y = y_top + left_count * spacing
                    label_at = (x - stub_len, y)
                    left_count += 1
                else:
                    x = x_right
                    y = y_top + right_count * spacing
                    label_at = (x + stub_len, y)
                    right_count += 1
                pins.append(SubSheetPin(
                    name=name,
                    direction=info.direction,
                    side=side,
                    at=(x, y),
                    label_at=label_at,
                    uuid=self._u(f"root/sheet/{sub.name}/pin/{name}"),
                ))
            max_pin_y = y_top + max(left_count, right_count) * spacing
            if max_pin_y > at_y + size_h:
                raise ValueError(
                    f"sub-sheet {sub.name!r}: sheet size {sub.size} too small for "
                    f"max({left_count}, {right_count}) pins at {spacing}mm spacing — "
                    f"increase size[1] to >= {(max_pin_y - at_y):.2f}"
                )
            # Cache the snapped sheet position+size so the sexp emitter uses
            # the same values as the pin computations.
            sub.at = (at_x, at_y)
            sub.size = (size_w, size_h)
            sub.pins = pins

    def to_sexp(self) -> Sym:
        self._resolve_pins()

        root = S("kicad_sch")
        root.children.extend([
            S("version", SCH_VERSION),
            S("generator", GENERATOR),
            S("generator_version", GENERATOR_VERSION),
            S("uuid", self.uuid),
            S("paper", self.paper),
        ])

        title_block = S("title_block",
            S("title", self.title),
            S("date", self.date),
            S("rev", self.rev),
            S("company", self.company),
        )
        for i, comment in enumerate(self.comments, start=1):
            title_block.children.append(S("comment", i, comment))
        root.children.append(title_block)

        root.children.append(S("lib_symbols"))

        for sub in self.sub_sheets:
            sheet = S("sheet")
            sheet.children.extend([
                S("at", sub.at[0], sub.at[1]),
                S("size", sub.size[0], sub.size[1]),
                S("exclude_from_sim", Bare("no")),
                S("in_bom", Bare("yes")),
                S("on_board", Bare("yes")),
                S("dnp", Bare("no")),
                S("fields_autoplaced", Bare("yes")),
                S("stroke", S("width", 0.1524), S("type", Bare("solid"))),
                S("fill", S("color", 0, 0, 0, 0.0)),
                S("uuid", sub.uuid),
                S("property", "Sheetname", sub.name,
                    S("at", sub.at[0], sub.at[1] - 0.8, 0),
                    S("effects",
                        S("font", S("size", 1.524, 1.524)),
                        S("justify", Bare("left"), Bare("bottom")),
                    ),
                ),
                S("property", "Sheetfile", sub.sch_file,
                    S("at", sub.at[0], sub.at[1] + sub.size[1] + 0.8, 0),
                    S("effects",
                        S("font", S("size", 1.27, 1.27)),
                        S("justify", Bare("left"), Bare("top")),
                    ),
                ),
            ])
            for pin in sub.pins:
                # Pin rotation: 0=points right (text reads inward from right edge),
                # 180=points left (text reads inward from left edge).
                pin_rot = 180 if pin.side == "left" else 0
                pin_justify = "left" if pin.side == "left" else "right"
                sheet.children.append(S("pin", pin.name, Bare(pin.direction),
                    S("at", pin.at[0], pin.at[1], pin_rot),
                    S("effects",
                        S("font", S("size", 1.27, 1.27)),
                        S("justify", Bare(pin_justify)),
                    ),
                    S("uuid", pin.uuid),
                ))
            sheet.children.append(S("instances",
                S("project", self.project_name,
                    S("path", f"/{self.uuid}",
                        S("page", str(sub.page)),
                    ),
                ),
            ))
            root.children.append(sheet)

            # For each pin: a short wire stub from the pin outward, with a local
            # label at the wire's far end. Labels with matching names across all
            # sheet symbols unify the nets. KiCad will NOT auto-connect a label
            # placed exactly on top of a sheet pin — a wire (even 5mm) is needed.
            for pin in sub.pins:
                root.children.append(S("wire",
                    S("pts",
                        S("xy", pin.at[0], pin.at[1]),
                        S("xy", pin.label_at[0], pin.label_at[1]),
                    ),
                    S("stroke", S("width", 0), S("type", Bare("solid"))),
                    S("uuid", self._u(f"root/stub/{sub.name}/{pin.name}")),
                ))
                lbl_justify = "right" if pin.side == "left" else "left"
                root.children.append(S("label", pin.name,
                    S("at", pin.label_at[0], pin.label_at[1], 0),
                    S("effects",
                        S("font", S("size", 1.27, 1.27)),
                        S("justify", Bare(lbl_justify)),
                    ),
                    S("uuid", self._u(f"root/label/{sub.name}/{pin.name}")),
                ))

        root.children.append(S("sheet_instances",
            S("path", "/",
                S("page", "1"),
            ),
        ))
        root.children.append(S("embedded_fonts", Bare("no")))
        return root

    def write(self, path: str | Path) -> None:
        Path(path).write_text(dump(self.to_sexp()) + "\n")

    def check_paren_balance(self) -> None:
        text = dump(self.to_sexp())
        depth = 0
        for ch in text:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError("root: extra closing paren")
        if depth != 0:
            raise ValueError(f"root: unbalanced parens (depth={depth})")
