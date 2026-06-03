# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal S-expression reader/writer for KiCad 9 files.

KiCad uses a Lisp-style dialect with quoted strings, bare atoms, and
nested lists. We need both directions: parse stock `.kicad_sym` files
so we can copy symbol definitions verbatim, and emit `.kicad_sch` /
`.kicad_pcb` files from in-memory trees.

This is the in-house reference implementation. It is deliberately small
and is the designated shim point: `kifab` may swap the internals to
`kiutils` / `kicad-skip` while keeping this module's public surface
(`Sym`, `Bare`, `S`, `parse`, `dump`) stable so callers don't churn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Union


@dataclass
class Sym:
    """A list S-expression: head atom + child nodes."""

    head: str
    children: list["Node"] = field(default_factory=list)

    def find(self, head: str) -> "Sym | None":
        for c in self.children:
            if isinstance(c, Sym) and c.head == head:
                return c
        return None

    def find_all(self, head: str) -> list["Sym"]:
        return [c for c in self.children if isinstance(c, Sym) and c.head == head]


Atom = Union[str, int, float, bool]
Node = Union[Sym, Atom]


def _escape(s: str) -> str:
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        else:
            out.append(ch)
    return "".join(out)


class Bare(str):
    """A string atom that should be emitted without quotes (KiCad keyword)."""

    __slots__ = ()


# KiCad keywords that always appear unquoted in valid output. Anything not
# in this set is quoted by default — safer than trying to detect bareness
# from the character set, since "Reference", "MISO" etc. are all valid
# bare identifiers but KiCad still quotes them as property names/values.
_BARE_KEYWORDS = frozenset({
    "yes", "no", "default", "none",
    "left", "right", "top", "bottom", "center", "inline",
    "input", "output", "bidirectional", "passive", "tri_state",
    "free", "unspecified", "power_in", "power_out",
    "open_collector", "open_emitter", "no_connect",
    "line", "inverted", "clock", "inverted_clock",
    "input_low", "clock_low", "output_low",
    "edge_clock_high", "non_logic",
    "background", "outline", "filled",
    "solid", "dash", "dot", "dash_dot", "dash_dot_dot",
    "horizontal", "vertical", "diagonal",
    "italic", "bold",
    "x", "y",
})


def _format_atom(a: Atom) -> str:
    if isinstance(a, bool):
        return "yes" if a else "no"
    if isinstance(a, (int, float)):
        if isinstance(a, float):
            if a == int(a):
                return str(int(a))
            return f"{a:g}"
        return str(a)
    if isinstance(a, Bare):
        return str(a)
    if isinstance(a, str):
        return f'"{_escape(a)}"'
    raise TypeError(f"unsupported atom: {a!r}")


def dump(node: Node, indent: int = 0) -> str:
    """Pretty-print a node tree.

    Format matches KiCad's own: leading atom children sit on the same
    line as the head; nested Sym children are indented below.
    """
    if not isinstance(node, Sym):
        return _format_atom(node)
    pad = "\t" * indent
    if not node.children:
        return f"{pad}({node.head})"
    # Split into leading atoms and trailing Sym children (most KiCad nodes
    # have all atoms first, then all lists — emit accordingly).
    leading: list[Atom] = []
    rest: list[Node] = []
    for c in node.children:
        if not isinstance(c, Sym) and not rest:
            leading.append(c)
        else:
            rest.append(c)
    head_line = f"{pad}({node.head}"
    if leading:
        head_line += " " + " ".join(_format_atom(a) for a in leading)
    if not rest:
        return head_line + ")"
    # If the only children are atoms (rest is empty) we returned above.
    # If rest contains only short atomic-only Syms and the total line
    # would be short, emit inline. Otherwise block form.
    if all(isinstance(c, Sym) and not any(isinstance(cc, Sym) for cc in c.children) for c in rest):
        inline = head_line + " " + " ".join(dump(c, 0).strip() for c in rest) + ")"
        if len(inline) - len(pad) <= 100:
            return inline
    parts = [head_line]
    for c in rest:
        parts.append(dump(c, indent + 1))
    parts.append(f"{pad})")
    return "\n".join(parts)


# ---- Reader ---------------------------------------------------------------


class ParseError(Exception):
    pass


def parse(src: str) -> Sym:
    """Parse a complete S-expression file. Returns the top-level Sym."""
    tokens = _tokenize(src)
    it = iter(tokens)
    tok = next(it, None)
    if tok != "(":
        raise ParseError(f"expected '(', got {tok!r}")
    return _parse_list(it)


def _parse_list(it: Iterator[str]) -> Sym:
    head_tok = next(it)
    if head_tok in ("(", ")"):
        raise ParseError(f"unexpected {head_tok!r} as list head")
    sym = Sym(head=_unquote(head_tok))
    for tok in it:
        if tok == ")":
            return sym
        if tok == "(":
            sym.children.append(_parse_list(it))
        else:
            sym.children.append(_atomize(tok))
    raise ParseError("unexpected EOF")


def _tokenize(src: str) -> list[str]:
    tokens: list[str] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n:
                c = src[j]
                if c == "\\" and j + 1 < n:
                    nxt = src[j + 1]
                    buf.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}.get(nxt, nxt))
                    j += 2
                elif c == '"':
                    j += 1
                    break
                else:
                    buf.append(c)
                    j += 1
            else:
                raise ParseError("unterminated string")
            tokens.append('"' + "".join(buf) + '"')
            i = j
        else:
            j = i
            while j < n and not src[j].isspace() and src[j] not in "()":
                j += 1
            tokens.append(src[i:j])
            i = j
    return tokens


def _unquote(tok: str) -> str:
    if tok.startswith('"') and tok.endswith('"'):
        return tok[1:-1]
    return tok


def _atomize(tok: str) -> Atom:
    if tok.startswith('"'):
        return tok[1:-1]
    # Try int then float; otherwise wrap as Bare so re-emission preserves
    # the un-quoted form the source file used.
    try:
        return int(tok)
    except ValueError:
        pass
    try:
        return float(tok)
    except ValueError:
        pass
    return Bare(tok)


# ---- Construction helpers -------------------------------------------------


def S(head: str, *children: Node) -> Sym:
    return Sym(head=head, children=list(children))
