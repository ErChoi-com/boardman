"""Where things stand on a surface, so that what is joined is close, what has to keep a distance keeps it, and spare room is dealt out.

    data.py     what the search is given: bodies, nets and one list of rules. All that is known about circuits is in there as numbers
    rest.py     1. push and pull: from where the nets alone would put the bodies to where they stand clear, each missed rule pulling harder
                the longer it is missed
    setdown.py  2. set down: the largest first, each at its best free place
                nothing gets better by that
    board.py    a circuit board, as those bodies, nets and rules

rest.py and refit.py know nothing of parts, copper or volts, draw no lots and have no settings. A new wish is a new rule in board.py or from the caller."""
from .data import Body, Problem, Rule, arrange  # noqa: F401
