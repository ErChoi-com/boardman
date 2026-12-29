"""One thing that happened: when, where, what it changed, and what it goes back to.

A place is a word and a name: `net:BTN_A`, `pin:PB8` (a pin of the chip), `part:SW5`, `block:usart1` (a piece of the chip),
`memory:0x20000010`, `port:usart1` (what came out of it). `gives` are the places an event changes and `needs` those whose change could be its
reason: the recorder joins the two and knows nothing more. Events of one `flow` are done one after another by the same doer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

GIVEN, VOLTS, AMPS, LEVEL, READ, WRITE, USE, STORE, INTERRUPT, SHOWN = (
    "given", "volts", "amps", "level", "read", "write", "use", "store", "interrupt", "shown")
BY, THEN = "by", "then"         # how a cause is known: the place it changed is the one looked at; or only that it was done just before


def number(v: int | None) -> str:
    """As a reader of source code writes it: small ones plain, bit patterns in hex."""
    return "?" if v is None else str(v) if v < 1000 else f"{v:#x}"


@dataclass(frozen=True, slots=True)
class Code:
    """A place in the firmware. chain: [(function, file, line)], from the innermost inlined call to the function that holds it;
    callers: the same for each call that led there, innermost first; interrupt: the number of the one being handled, or 0."""
    chain: tuple
    callers: tuple = ()
    interrupt: int = 0

    @property
    def function(self) -> str:
        return self.chain[0][0]


@dataclass(slots=True)
class Event:
    kind: str
    at: str
    t: float | None = None      # seconds since the board started; None: right after what caused it, which is all that is known
    late: float = 0.0           # it may really have been up to so much later than t: some of a simulator's clocks go in steps
    say: str = ""               # what happened, as a sentence without its doer: "reads STICK_X: 1.65 V"
    value: object = None
    was: object = None
    code: Code | None = None
    needs: tuple = ()
    gives: tuple = ()
    flow: str = ""
    id: int = 0                 # these four are the recorder's
    cause: int | None = None
    how: str = ""
    via: str = ""               # BY: the place the two have in common

    @property
    def name(self) -> str:
        """Of the variable, for a STORE to one that has a name."""
        return self.say.partition(":")[0].partition(" = ")[0] if self.kind == STORE and not self.say.startswith("a value") else ""

    @property
    def sort(self) -> tuple:
        """The same for events that differ only in when, and in the value."""
        return self.kind, self.at, self.code.chain[0] if self.code else None

    def told(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", ()) and k != "late"}


@dataclass(slots=True)
class Batch:
    """What a source has to tell since the last time: what happened, how things stand now {place: anything its pane understands}, and how often
    places were used {place: times}, those included of which nothing is told."""
    events: list = field(default_factory=list)
    now: dict = field(default_factory=dict)
    used: dict = field(default_factory=dict)
