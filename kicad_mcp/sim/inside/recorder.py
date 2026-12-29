"""Joins what the sources tell into one line of events, says what each goes back to, and sorts them into stories.

An event's cause is the latest one before it that changed a place it needs, or what the same doer did just before, whichever belongs to the
newer story: who has just seen a button go down and counts on from an old number does it for the button. What goes on all the time is no
consequence of what was done just before it. What has no cause begins a story of its own. So a story is everything that one thing set off: a press, or the
tick of a timer. Those the user set off are kept each; of the others the last of each kind, and how often it came.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import groupby

from .events import BY, GIVEN, THEN, Event
from .source import Run, Source, classes

JUST_BEFORE_S = 0.5e-3          # an act further back than this isn't what a doer went on from
STANDS = ("net:", "part:")       # places whose state a story starts from
GOES_ON_S = 20e-3               # unless it is the same instruction again: a loop that waits between two bytes
USUAL = 3                       # times
MOST_EVENTS = 600               # of a story
MOST_STORIES = 40               # of the user's
KINDS_OF_STORY = 60             # of the board's own


@dataclass
class Story:
    id: int
    events: list = field(default_factory=list)
    key: tuple = ()             # of those that come again: what tells their kind
    times: int = 1
    every: float | None = None  # seconds from one to the next
    more: int = 0               # events not kept
    before: dict = field(default_factory=dict)      # how things stood when it began
    changed: int = 0            # the recorder's count when it last grew

    @property
    def root(self) -> Event:
        return self.events[0]

    @property
    def given(self) -> bool:
        return self.root.kind == GIVEN


class Recorder:
    def __init__(self, run: Run, kinds: list[type[Source]] | None = None):
        self.run = run
        self.sources = [k(run) for k in (classes(".sources", Source) if kinds is None else kinds) if k.fits(run)]
        self.sources.sort(key=lambda s: s.order)
        self.stories: dict[int, Story] = {}
        self.now: dict = {}
        self.used: dict = {}                # in the last take()
        self.count = 0                      # of events: also what a page has seen up to
        self._gave: dict[str, Event] = {}
        self._doer: dict[str, Event] = {}
        self._of: dict[int, int] = {}       # event -> story
        self._kept: deque = deque()
        self._kinds: dict[tuple, int] = {}
        self._habits: dict[tuple, int] = {}
        self._open: list[Source] = []

    def open(self):
        for s in self.sources:
            s.open()
            self._open.append(s)

    def close(self):
        while self._open:
            self._open.pop().close()

    def given(self, address: str, value):
        for s in self._open:
            s.given(address, value)

    def cannot(self) -> list[str]:
        return [c for s in self.sources for c in s.cannot]

    def about(self) -> dict:
        return {k: v for s in self.sources for k, v in s.about.items()}

    def take(self):
        """Ask every source, and put in order what they tell."""
        rows, self.used = [], {}
        for s in self._open:
            batch = s.take()
            self.now.update(batch.now)
            self.used.update(batch.used)
            rows += [(e.t + e.late if e.t is not None else float("inf"), s.order, n, e) for n, e in enumerate(batch.events)]
        rows.sort(key=lambda r: r[:3])
        for _, moment in groupby(rows, key=lambda r: r[:2]):
            left = [e for *_, e in moment]
            while left:                         # of one source at one moment: first the one whose reason is the latest, as others may go back to it
                e = max(left, key=lambda e: max((c.id for p in e.needs if (c := self._gave.get(p))), default=0)) if len(left) > 1 and left[0].needs else left[0]
                left.remove(e)
                self._add(e)

    def _add(self, e: Event):
        self.count += 1
        e.id = self.count
        causes = [(c, BY, p) for p in e.needs if (c := self._gave.get(p))]
        before = self._doer.get(e.flow) if e.flow else None
        if before and e.t is not None and e.t - before.t < (GOES_ON_S if e.sort == before.sort else JUST_BEFORE_S) and not self._usual(e):
            causes.append((before, THEN, ""))
        cause, e.how, e.via = max(causes, key=lambda c: (self._of.get(c[0].id, 0), c[1] == BY, c[0].id), default=(None, "", ""))
        if e.t is None:
            e.t = cause.t if cause else self.run.bench.t
        elif cause and e.t < cause.t:
            e.t = cause.t
        e.cause = cause.id if cause else None
        for p in e.gives:
            self._gave[p] = e
        if e.flow:
            self._doer[e.flow] = e
        self._tell(e, self.stories.get(self._of.get(e.cause, 0)))

    def _usual(self, e: Event) -> bool:
        """Whether it goes on like this anyway: told more than now and then outside of what the user set off."""
        return self._habits.get(e.sort, 0) >= USUAL

    def _tell(self, e: Event, story: Story | None):
        if story is None:
            story = self._begin(e)
        elif len(story.events) < MOST_EVENTS:
            story.events.append(e)
        else:
            story.more += 1
        story.changed = self.count
        if not story.given and e.was is not None:      # the first sight of a place says nothing of how often it changes
            self._habits[e.sort] = self._habits.get(e.sort, 0) + 1
        self._of[e.id] = story.id
        self._kept.append(e.id)
        while len(self._kept) > 50 * MOST_EVENTS:
            self._of.pop(self._kept.popleft(), None)

    def _begin(self, e: Event) -> Story:
        story = Story(e.id, [e], before={k: v for k, v in self.now.items() if k.startswith(STANDS)})
        if not story.given:
            story.key = e.sort
            old = self.stories.pop(self._kinds.pop(story.key, 0), None)
            if old:
                story.times, story.every = old.times + 1, e.t - old.root.t
            self._kinds[story.key] = e.id
            if len(self._kinds) > KINDS_OF_STORY:
                self.stories.pop(self._kinds.pop(next(iter(self._kinds))), None)
        else:
            mine = [s for s in self.stories.values() if s.given]
            for s in mine[:len(mine) + 1 - MOST_STORIES]:
                del self.stories[s.id]
        self.stories[e.id] = story
        return story
