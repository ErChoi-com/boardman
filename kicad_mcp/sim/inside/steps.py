"""A story as someone reads it: the many events of one doing told as one step."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .events import READ, STORE, USE, WRITE, Code, Event, number
from .recorder import Story

WEIGHT = {WRITE: 4, READ: 3, STORE: 2, USE: 0}      # of what a function did, the headline is the heaviest
NAMED = 1.5                                         # and a variable with a name says more than a register's number
MOST_VALUES = 6                                     # of one place, written out


@dataclass
class Step:
    t: float
    end: float
    kind: str
    say: str
    lit: list                       # the places it is about, the main one first
    set: dict = field(default_factory=dict)         # place -> its value from here on
    code: Code | None = None
    after: int | None = None        # the step it goes back to
    how: str = ""
    events: list = field(default_factory=list)      # how many there were of which: [say, seconds, line]


def _doing(e: Event):
    """Events in a row for which this is the same are one step."""
    return (e.code.interrupt, e.code.function) if e.code else (e.id,)


def steps(story: Story) -> list[Step]:
    groups: list[list[Event]] = []
    for e in sorted(story.events, key=lambda e: (e.t, e.id)):
        if groups and _doing(groups[-1][-1]) == _doing(e):
            groups[-1].append(e)
        else:
            groups.append([e])
    causes, idle = set(), []
    for g in reversed(groups):          # a value without a name that nothing followed from says nothing
        if all(e.kind == USE or e.kind == STORE and not e.what for e in g) and not causes.intersection(e.id for e in g):
            idle.append(g)
        else:
            causes.update(e.cause for e in g)
    groups = [g for g in groups if not any(g is x for x in idle)]
    out: list[Step] = []
    of: dict[int, int] = {}         # event -> the step that tells it
    ids = {e.id: e for e in story.events}
    for g in groups:
        first, cause = g[0], None
        head = max(g, key=lambda e: (_weight(e), e.id))
        step = Step(first.t, g[-1].t, head.kind, _say(g, head), list(dict.fromkeys(p for e in (head, *g) for p in (e.at, *e.gives, e.via) if p and e.kind != USE)), {}, head.code, how=first.how,
                    events=[[e.say, e.t, list(e.code.chain[0][1:]) if e.code else None] for e in g])
        # the cause may be an event that no step tells (a value only looked at): what that goes back to, then
        cause = first
        while cause is not None and cause.id not in of:
            cause = ids.get(cause.cause)
        step.after = of[cause.id] if cause is not None else None
        if head.kind == USE and WEIGHT[USE] == max(WEIGHT.get(e.kind, 1) for e in g):
            continue                # only looked at something: nothing came of it
        for e in g:
            of[e.id] = len(out)
            step.set.update({p: e.value for p in (e.at, *e.gives) if e.value is not None})
        out.append(step)
    return out


def _weight(e: Event) -> float:
    plain = e.kind == READ and e.say.endswith(f": {number(e.value)}")       # not the level of a pin
    return WEIGHT.get(e.kind, 1) + (NAMED if e.kind == STORE and e.what else 0) - (0.1 if plain or "+" in e.what else 0)      # + a part of a variable


def _say(g: list[Event], head: Event) -> str:
    """The headline's own words, or, where one place got several values in a row, all of them."""
    same = [e for e in g if (e.kind, e.at, e.what) == (head.kind, head.at, head.what)]
    if head.kind not in WEIGHT or len(same) < 2:
        return head.say
    values = [number(v) for v in ([] if same[0].was is None or head.kind != STORE else [same[0].was]) + [e.value for e in same]]
    if len(values) > MOST_VALUES:
        values = [*values[:2], "…", *values[-2:]]
    return f"{head.what or 'a value'}: {' → '.join(values)}" if head.kind == STORE else f"{head.what}: {', '.join(values)}"


def told(step: Step) -> dict:
    return {k: v for k, v in asdict(step).items() if v not in (None, "", [], {})}
