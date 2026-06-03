# SPDX-License-Identifier: GPL-3.0-or-later
"""Board generation: init, placement, routing, finishing.

Modules that touch `pcbnew` (route_auto, finish) import it lazily so the
pure-sexp parts (init, placement, route_critical) can be used without a KiCad
Python environment.
"""
