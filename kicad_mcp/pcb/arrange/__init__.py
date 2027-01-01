"""Where things stand on a surface, so that what is joined is close, what has to keep a distance keeps it, and spare room is dealt out.

    data.py     what the search is given: bodies, nets and one list of rules. All that is known about circuits is in there as numbers
    rest.py     1. push and pull: from where the nets alone would put the bodies to where they stand clear, each missed rule pulling harder
                the longer it is missed
    setdown.py  2. set down: the largest first, each at its best free place
    redo.py     3. redo: a few at a time are lifted and set down better
    nudge.py    4. nudge: what a rule misses by less than a step of the grid is made good on a finer one
    layout.py   what 2 to 4 share: one layout, what it costs, and the best free place for one body

The steps take and give the same thing, a place for each body, so each can be left out, repeated or exchanged for another. None knows of
parts, copper or volts. A new wish is a new rule from the caller; the only choices are the seed and how many tries each body gets."""
from .data import Body, Problem, Rule, arrange  # noqa: F401
