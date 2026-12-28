"""Copper router v2: a staged pipeline on top of the guided router's model.

Design: ``docs/internal/ROUTER_V2_DESIGN.md`` (the single source of truth for the shared
types in ``core/types.py`` and the module interfaces).

    extract -> classify -> power -> fanout -> global -> detail -> together -> repair -> room -> polish -> judge

The core (``core/``: one connection's way, all tracks planned at once, taking up and laying again) knows nothing of KiCad or of
kinds of parts. The stages here decide what it is given and look after the rest: which net is what, supply vias, ways out of
fine-pitch parts, pairs, copper areas, and KiCad's own check at the end. The one legality test for everything they emit is
``core/oracle.py``; grids are search accelerators, never the judge.

This package imports nothing at import time (``engine.available_stages()`` decides what runs).
"""
