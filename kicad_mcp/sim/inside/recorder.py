"""Joins what the sources tell into one line of events, says what each goes back to, and sorts them into stories.

An event's cause is the latest one before it that changed a place it needs, or what the same doer did just before, whichever belongs to
the newer story, the user's before the board's own: who has just seen a button go down and counts on from an old number does it for the button. What goes on all the time is no
consequence of what was done just before it, nor is an interrupt. What has no cause begins a story of its own. So a story is everything that one thing set off: a press, or the
tick of a timer. Those the user set off are kept each; of the others the last of each kind, and how often it came.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import groupby

from .events import BY, GIVEN, INTERRUPT, THEN, Event
from .source import Run, Source, classes

JUST_BEFORE_S = 0.5e-3          # an act further back than this isn't what a doer went on from
STANDS = ("net:", "part:")       # places whose state a story starts from
GOES_ON_S = 20e-3               # unless the same instruction did it: a loop that waits between two bytes
ONE_TURN_S = 0.5                # between two values of one knob
USUAL, LATELY_S = 3, 0.1        # times in so many seconds
MOST_AGAIN = 2                  # times that the same change is news in one story
MOST_EVENTS = 600               # of a story
MOST_STORIES = 40               # of the user's
MOST_CHANGES = 20000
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

    _seen: dict = field(default_factory=dict)

    def again(self, e: Event) -> bool:
        """Whether this is only the same once more: what the story began goes on by itself from here."""
        what = e.sort, e.was, e.value
        self._seen[what] = self._seen.get(what, 0) + 1
        return self._seen[what] > MOST_AGAIN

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
        self._turning: Event | None = None      # the last value a knob was given, while it may still be on its way
        self._handles: dict[str, float] = {}    # when each input of that knob or stick was given its last value
        self._doer: dict[str, Event] = {}       # flow -> what it did last
        self._did: dict[tuple, Event] = {}      # and with each instruction
        self._of: dict[int, int] = {}       # event -> story
        self._kept: deque = deque()
        self._kinds: dict[tuple, int] = {}
        self._habits: dict[tuple, deque] = {}            # when each sort of event came lately
        self._changes: dict[tuple, int] = {}            # how often each change came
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
            at = 0.0
            for n, e in enumerate(batch.events):        # what one source tells stays in its order
                due = e.t + e.late if e.t is not None else float("inf")
                at = due if due >= at else at + 1e-12
                rows.append((at, s.order, n, e))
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
        if e.kind == GIVEN and not isinstance(e.value, bool):
            return self._turned(e)
        causes = [(c, BY, p) for p in e.needs if (c := self._gave.get(p))]
        if e.flow and e.kind != INTERRUPT and e.t is not None and not self._usual(e):
            for before, most in ((self._doer.get(e.flow), JUST_BEFORE_S), (self._did.get((e.flow, e.sort)), GOES_ON_S)):
                if before and e.t - before.t < most:
                    causes.append((before, THEN, ""))
        cause, e.how, e.via = max(causes, key=self._nearest, default=(None, "", ""))
        story = self.stories.get(self._of.get(cause.id, 0)) if cause else None
        if story and story.given and story.again(e):
            cause, story, e.how, e.via = None, None, "", ""
        if e.t is None:
            e.t = cause.t if cause else self.run.bench.t
        elif cause and e.t < cause.t:
            e.t = cause.t
        e.cause = cause.id if cause else None
        for p in e.gives:
            self._gave[p] = e
        if e.flow:
            self._doer[e.flow] = self._did[e.flow, e.sort] = e
        self._tell(e, story)

    def _turned(self, e: Event):
        """A knob on its way is one story, however many values it gives; so is a stick, which gives two at the same moment."""
        last, self._turning = self._turning, e
        story = self.stories.get(self._of.get(last.id, 0)) if last and (e.t == last.t or e.at in self._handles and e.t - self._handles[e.at] < ONE_TURN_S) else None
        self._handles = {**(self._handles if story else {}), e.at: e.t}
        self._gave.update({p: e for p in e.gives})
        self._tell(e, story)

    def _nearest(self, found: tuple) -> tuple:
        """Of several causes the greatest of these is the one."""
        cause, how, _ = found
        story = self.stories.get(self._of.get(cause.id, 0))
        return bool(story and story.given), story.id if story else 0, how == BY or cause.kind == INTERRUPT, cause.id

    def _usual(self, e: Event) -> bool:
        """Whether it goes on like this anyway: it came several times just now, or this very change did before, and not from what the user set off."""
        had = self._habits.get(e.sort, ())
        return len(had) == USUAL and e.t - had[0] < LATELY_S or self._changes.get((e.sort, e.was, e.value), 0) >= USUAL

    def _habit(self, e: Event):
        self._habits.setdefault(e.sort, deque(maxlen=USUAL)).append(e.t)
        if len(self._changes) > MOST_CHANGES:
            self._changes.clear()
        what = e.sort, e.was, e.value
        self._changes[what] = self._changes.get(what, 0) + 1

    def _tell(self, e: Event, story: Story | None):
        if story is None:
            story = self._begin(e)
        elif len(story.events) < MOST_EVENTS:
            story.events.append(e)
        else:
            story.more += 1
        story.changed = self.count
        if not story.given and e.was is not None:      # the first sight of a place says nothing of how often it changes
            self._habit(e)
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
