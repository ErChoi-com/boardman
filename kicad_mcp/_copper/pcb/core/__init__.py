"""The router's core: connections between points, copper that is in the way, limits; tracks and vias come out. route.py is the way in.

    route.py     a board, connections and limits as plain values -> tracks, vias, what stays open
    together.py  all tracks planned at once: they may cross at a price that rises, what clashes is taken up and laid again
    ripup.py     taking up and laying again: what a rip costs, what hangs on it, and the same over the whole board for the last few
    way.py       the way of one connection: straight shapes, then a search in a window
    window.py    the grid a search runs on, drawn from the copper round it
    search.py, astar.py, native.py, astar.c    the search itself, in Python and in C
    oracle.py    may this track or via lie here: the exact answer
    pieces.py    the copper laid so far, with undo
    board.py     the board from plain data; limits.py: what the tracks are held to; types.py: what they are made of; geom.py, grid.py

Nothing here imports anything of boardman outside this package. What else may move on a board is asked of types.Others."""
