"""The router's stages round its core, in the order engine.py runs them.

    classify    which net is what, its width, its connections
    power       vias that take supply pads down to their planes, room for a pour's spokes
    detail      each connection its own way first; pairs as one object (pairs.py)
    together    all of them planned at once (core/together.py)
    repair      the last few, by taking others up (core/ripup.py)
    room        shorter ways and more space, once everything is down
    polish      straighter tracks, fewer vias
    judge       KiCad's own check, and what it finds laid again; then pours and matched lengths (tune.py)

The core (``core/``: one connection's way, all tracks planned at once, taking up and laying again) knows nothing of KiCad or of
kinds of parts. The stages here decide what it is given and look after the rest: which net is what, supply vias,
pairs, copper areas, and KiCad's own check at the end. The one legality test for everything they emit is
``core/oracle.py``; grids are search accelerators, never the judge.
"""
