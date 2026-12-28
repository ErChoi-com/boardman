"""Logic baked into the smallest state machines that behave the same: what a block shows at its outputs, not what is inside.

    baked = bake_logic(cells, inputs, outputs)       # cells: gates, each with its truth table, its nets and its delay
    baked.machines, baked.path                       # the blocks that are left, and what was tried and why

A plain loop over a list of blocks: the whole first. A block is explored from every state it can wake up in, by each change of its
inputs, until no new state turns up; then states nobody can tell apart from outside are one. A block with too many states is split,
between loops of feedback where it can be, and its pieces go on the list; baked pieces that are cheaper together are joined again.
Nothing here knows a flip-flop or a counter: that a block remembers one bit, or a count, is what the exploring finds.

At the end the machines run beside the gates on random inputs; if they ever differ, the gates are given back as they are.

What is kept beside the states: the delay to each output, outputs that change more than once on the way (the next block may notice),
moves whose end, or whose glitches, hang on which gate is faster (`races`; of the glitches the most are kept), and the states it can power up in."""
from __future__ import annotations

import heapq
import itertools
import math
import random
from dataclasses import dataclass, field

MOST_STATES = 4096              # of one block, before states that look alike are joined
MOST_WORK = 2_000_000           # reactions of the parts inside while one block is explored (some seconds)
ALL_CHANGES = 8                 # inputs up to which every change of several at once is tried; above, one at a time
EVENTS = 2000                   # net changes after one input change: more, and the block does not settle
WAKE_NETS = 10                  # feedback nets up to which every power-up value is tried; above, WAKES random ones
WAKES = 600


@dataclass(frozen=True)
class Gate:
    """One gate: table[index of its inputs, the first the lowest bit] -> 0 or 1. ns: its delay."""
    name: str
    ins: tuple
    out: str
    table: tuple
    ns: float = 10.0


def gate(name: str, kind: str, ins, out: str, ns: float = 10.0) -> Gate:
    f = {"not": lambda *a: not a[0], "buf": lambda *a: a[0], "and": lambda *a: all(a), "nand": lambda *a: not all(a), "or": lambda *a: any(a),
         "nor": lambda *a: not any(a), "xor": lambda *a: sum(a) % 2, "xnor": lambda *a: not sum(a) % 2}[kind]
    ins = tuple(ins)
    return Gate(name, ins, out, tuple(int(f(*((k >> i) & 1 for i in range(len(ins))))) for k in range(1 << len(ins))), ns)


@dataclass
class Machine:
    """A baked block. next[state][input index] -> state; shows[state] -> output values; waves[state, input index] -> what the outputs
    do on the way, where that is more than one change each: [(ns, output, value)]."""
    name: str
    ins: tuple
    outs: tuple
    next: list
    shows: list
    delay: dict                 # (state, input index) -> {output: ns} until each output that changes has its value
    waves: dict
    races: set                  # (state, input index)
    wakes: tuple                # (state, input index) pairs it can power up in
    made_of: tuple              # names of the gates
    bits: float = 0.0           # what it remembers beyond its inputs
    explored: int = 0


class Unsettled(Exception):
    pass


class TooBig(Exception):
    pass


# ----------------------------------------------------------------------------- running parts together
class Net:
    """Parts (gates and machines) wired together, changed by their inputs, event by event."""

    def __init__(self, parts: list, inputs, watch):
        self.parts, self.inputs, self.watch = parts, tuple(inputs), tuple(watch)
        names = list(dict.fromkeys([*self.inputs, *(n for p in parts for n in (*p.ins, *self._outs(p)))]))
        self.at = {n: i for i, n in enumerate(names)}
        self.names = names
        self.ins = [[self.at[n] for n in p.ins] for p in parts]
        self.outs = [[self.at[n] for n in self._outs(p)] for p in parts]
        self.feeds: list = [[] for _ in names]
        for k, ins in enumerate(self.ins):
            for i in set(ins):
                self.feeds[i].append(k)
        self.machine = [isinstance(p, Machine) for p in parts]
        self.made = {o for outs in self.outs for o in outs}
        self.reactions = 0
        self.raced = False              # a machine's move in the last run hangs on which gate is faster

    @staticmethod
    def _outs(p) -> tuple:
        return p.outs if isinstance(p, Machine) else (p.out,)

    def index(self, k: int, v) -> int:
        return sum(v[i] << j for j, i in enumerate(self.ins[k]))

    def run(self, values, states, changes: dict, stretch=None) -> tuple:
        """(net values, machine states, [(ns, net, value)] of the watched nets) after these nets are set. stretch: a factor on each
        part's delay. Raises Unsettled when it goes on for ever."""
        v, s = list(values), list(states)
        q, order, seen = [], itertools.count(), []
        watched = {self.at[n] for n in self.watch if n in self.at}
        due: dict = {}                  # net -> (number, value) of the change under way: a gate takes it back when its inputs do
        for n, x in changes.items():
            heapq.heappush(q, (0.0, next(order), self.at[n], x))

        def later(ns, o, y):
            if y == (due[o][1] if o in due else v[o]):
                return
            if y == v[o]:
                del due[o]
                return
            due[o] = (next(order), y)
            heapq.heappush(q, (ns, due[o][0], o, y))
        count, taken = 0, {k[1] for k in q}
        self.raced = False
        made = self.made
        first, last = {k: self.index(k, v) for k, m in enumerate(self.machine) if m}, {}
        while q:
            t = q[0][0]
            touched = set()
            while q and q[0][0] == t:
                _, no, i, x = heapq.heappop(q)
                if no in taken or (i in due and due[i][0] == no):
                    due.pop(i, None)
                elif i in made:
                    continue
                if v[i] != x:
                    v[i] = x
                    touched |= set(self.feeds[i])
                    if i in watched:
                        seen.append((t, i, x))
            count += len(touched)
            if count > EVENTS:
                raise Unsettled
            for k in sorted(touched):
                self.reactions += 1
                f = stretch[k] if stretch else 1.0
                p, x = self.parts[k], self.index(k, v)
                if not self.machine[k]:
                    later(t + p.ns * f, self.outs[k][0], p.table[x])
                    continue
                was, before = s[k], last.get(k, first[k])
                last[k] = x
                while before != x and p.next[was][x] is None:      # explored one input at a time: so it is here
                    low = (before ^ x) & -(before ^ x)
                    before ^= low
                    was = p.next[was][before]
                    if was is None:
                        raise Unsettled(f"{p.name}: a state and inputs that don't go together")
                s[k] = to = p.next[was][x]
                self.raced = self.raced or (was, x) in p.races
                wave = p.waves.get((was, x))
                if wave:
                    for ns, j, y in wave:
                        due.pop(self.outs[k][j], None)
                        taken.add(no := next(order))
                        heapq.heappush(q, (t + ns * f, no, self.outs[k][j], y))
                    continue
                for j, y in enumerate(p.shows[to]):
                    later(t + p.delay.get((was, x), {}).get(j, 0.0) * f, self.outs[k][j], y)
        return tuple(v), tuple(s), seen

    def loops(self) -> list:
        """The parts in groups that feed back into each other (strongly connected), in the order signals go through them."""
        after = [sorted({k for o in outs for k in self.feeds[o]}) for outs in self.outs]
        index, low, on, stack, out, count = {}, {}, set(), [], [], itertools.count()
        for root in range(len(self.parts)):
            if root in index:
                continue
            work = [(root, iter(after[root]))]
            index[root] = low[root] = next(count)
            stack.append(root)
            on.add(root)
            while work:
                k, rest = work[-1]
                for m in rest:
                    if m not in index:
                        index[m] = low[m] = next(count)
                        stack.append(m)
                        on.add(m)
                        work.append((m, iter(after[m])))
                        break
                    if m in on:
                        low[k] = min(low[k], index[m])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[k])
                    if low[k] == index[k]:
                        group = []
                        while True:
                            m = stack.pop()
                            on.discard(m)
                            group.append(m)
                            if m == k:
                                break
                        out.append(sorted(group))
        return out[::-1]


# ----------------------------------------------------------------------------- exploring a block
def _wakes(net: Net, vectors: list, rng: random.Random, uneven: list) -> dict:
    """{(net values, states)} the block can be in after power-up, for each input vector: what loops hold may be anything at first."""
    held = [net.outs[k][j] for group in net.loops() if len(group) > 1 or set(net.outs[group[0]]) & set(net.ins[group[0]])
            for k in group for j in range(len(net.outs[k])) if not net.machine[k]]
    boxes = [k for k, m in enumerate(net.machine) if m]
    cut: list = []                      # a few nets that open every loop: taken out one by one while a loop is left
    if held:
        left = set(range(len(net.parts)))
        while True:
            sub = [g for g in _loops_without(net, set(cut), left) if g]
            if not sub:
                break
            g = max(sub, key=len)
            cut.append(max((o for k in g for o in net.outs[k]), key=lambda o: sum(k in g for k in net.feeds[o])))
    free = len(cut) + sum(max(1, math.ceil(math.log2(len(net.parts[k].shows)))) for k in boxes)
    tries = (list(itertools.product((0, 1), repeat=len(cut))) if free <= WAKE_NETS else
             [tuple(rng.randint(0, 1) for _ in cut) for _ in range(WAKES)])
    machine_tries = ([()] if not boxes else list(itertools.product(*(range(len(net.parts[k].shows)) for k in boxes)))
                     if free <= WAKE_NETS else [tuple(rng.randrange(len(net.parts[k].shows)) for k in boxes) for _ in range(len(tries))])
    pairs = itertools.product(tries, machine_tries) if free <= WAKE_NETS else zip(tries, machine_tries)
    found: dict = {}
    for guess, inner in pairs:
        for x in vectors if len(vectors) <= 16 else rng.sample(vectors, 16):
            v = [0] * len(net.names)
            s = [0] * len(net.parts)
            for i, y in zip(cut, guess):
                v[i] = y
            for k, st in zip(boxes, inner):
                s[k] = st
                for j, y in enumerate(net.parts[k].shows[st]):
                    v[net.outs[k][j]] = y
            for n, y in zip(net.inputs, x):
                v[net.at[n]] = y
            for _ in net.parts:         # the rest follows from these: nothing else is in a loop
                was = list(v)
                for k, p in enumerate(net.parts):
                    if not net.machine[k] and net.outs[k][0] not in cut:
                        v[net.outs[k][0]] = p.table[net.index(k, v)]
                if v == was:
                    break
            try:                        # every part looks at its inputs once
                got = _awake(net, v, s, uneven)
            except Unsettled:
                continue
            found[got] = x
    return found


def _loops_without(net: Net, cut: set, left: set) -> list:
    """Groups that still feed back when the nets in `cut` carry nothing."""
    after = {k: {m for o in net.outs[k] if o not in cut for m in net.feeds[o]} & left for k in left}
    alive = {k: set(a) for k, a in after.items()}
    while True:                         # parts nothing comes back to fall away
        dead = [k for k, a in alive.items() if not a]
        if not dead:
            break
        for k in dead:
            del alive[k]
        for a in alive.values():
            a.difference_update(dead)
    return [sorted(alive)] if alive else []


def _awake(net: Net, v: list, s: list, stretch) -> tuple:
    for _ in range(50):
        changes, after = {}, list(s)
        for k, p in enumerate(net.parts):
            x = net.index(k, v)
            if net.machine[k]:
                after[k] = p.next[s[k]][x]
                if after[k] is None:            # a state it can't be in with these inputs
                    raise Unsettled
                changes.update({net.names[o]: y for o, y in zip(net.outs[k], p.shows[after[k]]) if v[o] != y})
            elif v[net.outs[k][0]] != p.table[x]:
                changes[net.names[net.outs[k][0]]] = p.table[x]
        s = after
        if not changes:
            return tuple(v), tuple(s)
        # one at a time, so that two gates that hold each other don't swing together for ever
        n = min(changes, key=lambda n: stretch[net.at[n] % len(stretch)] if stretch else 0)
        v2, s2, _ = net.run(v, s, {n: changes[n]}, stretch)
        v, s = list(v2), list(s2)
    raise Unsettled


def explore(parts: list, inputs, outputs, name: str = "", seed: int = 0) -> Machine:
    """One block as the smallest machine: every state it can be in, every move, then alike states joined."""
    net, rng = Net(parts, inputs, outputs), random.Random(seed)
    k = len(net.inputs)
    if k <= ALL_CHANGES:
        vectors = [tuple(c[::-1]) for c in itertools.product((0, 1), repeat=k)]
    elif k > 16:
        raise TooBig(f"{k} inputs")
    else:
        vectors = [tuple((i >> j) & 1 for j in range(k)) for i in range(1 << k)]
    uneven = [[rng.uniform(lo, hi) for _ in parts] for lo, hi in ((0.98, 1.02), (0.6, 1.4), (0.6, 1.4))]
    first = _wakes(net, vectors, rng, uneven[0])
    if not first:
        raise Unsettled(f"{name}: it never comes to rest after power-up")
    ids: dict = {}
    todo: list = []
    for st in first:
        if st not in ids:
            ids[st] = len(ids)
            todo.append(st)
    where = [net.at[n] for n in net.inputs]
    outs = [net.at[n] for n in outputs]
    moves: dict = {}
    while todo:
        st = todo.pop()
        me = ids[st]
        now = [st[0][i] for i in where]
        for vi, x in enumerate(vectors):
            change = {n: b for n, a, b in zip(net.inputs, now, x) if a != b}
            if k > ALL_CHANGES and len(change) > 1:
                continue
            if not change:
                moves[me, vi] = (me, [], False)
                continue
            try:
                v, s, seen = net.run(*st, change, uneven[0])
            except Unsettled:
                raise Unsettled(f"{name}: it swings for ever after {change}") from None
            race = False
            for u in (None, *uneven[1:]):
                try:
                    v2, s2, seen2 = net.run(*st, change, u)
                except Unsettled:
                    race = True
                    continue
                if (v2, s2) != (v, s):
                    race = True
                elif _turns(net, seen2) != _turns(net, seen):
                    race, seen = True, max(seen, seen2, key=len)
            to = (v, s)
            if to not in ids:
                if len(ids) >= MOST_STATES:
                    raise TooBig(f"more than {MOST_STATES} states")
                ids[to] = len(ids)
                todo.append(to)
            moves[me, vi] = (ids[to], [(t, outs.index(i), y) for t, i, y in seen if i in outs], race)
        if net.reactions > MOST_WORK:
            raise TooBig(f"{len(ids)} states and more to come after {MOST_WORK} reactions")
    return _smallest(name, tuple(net.inputs), tuple(outputs), ids, first, moves, len(vectors), outs, where,
                     tuple(n for p in parts for n in (p.made_of if isinstance(p, Machine) else (p.name,))))


def _smallest(name, inputs, outputs, ids, first, moves, nv, outs, where, made_of) -> Machine:
    """States with the same outputs whose every move leads to alike states, with the same glitches on the way, are one."""
    n = len(ids)
    shows = [None] * n
    vec = [0] * n
    for st, i in ids.items():
        shows[i] = tuple(st[0][o] for o in outs)
        vec[i] = sum(st[0][w] << j for j, w in enumerate(where))

    def wave(m) -> tuple:                       # only the order counts here: two outputs that change once each make no glitch
        many = {j for j in {e[1] for e in m[1]} if sum(e[1] == j for e in m[1]) > 1}
        return tuple((j, y) for _, j, y in m[1] if j in many)
    group = {}
    kind = [group.setdefault((shows[i],), len(group)) for i in range(n)]
    while True:
        sign: dict = {}
        new = []
        for i in range(n):
            key = (kind[i], tuple((kind[moves[i, v][0]], wave(moves[i, v])) if (i, v) in moves else None for v in range(nv)))
            new.append(sign.setdefault(key, len(sign)))
        if len(sign) == len(set(kind)):
            break
        kind = new
    m = len(set(kind))
    table = [[None] * nv for _ in range(m)]
    delay: dict = {}
    waves: dict = {}
    races = set()
    for (i, v), (to, seen, race) in moves.items():
        a = kind[i]
        table[a][v] = kind[to]
        if race:
            races.add((a, v))
        if wave(moves[i, v]):
            waves.setdefault((a, v), seen)
            continue
        d = delay.setdefault((a, v), {})
        for t, j, _ in seen:
            d[j] = max(d.get(j, 0.0), t)
    look = [None] * m
    for i in range(n):
        look[kind[i]] = shows[i]
    after: dict = {}
    for i in range(n):
        after.setdefault(vec[i], set()).add(kind[i])
    bits = math.log2(max(len(s) for s in after.values()))
    wakes = tuple(sorted({(kind[ids[st]], vec[ids[st]]) for st in first}))
    return Machine(name, inputs, outputs, table, look, delay, waves, races, wakes, made_of, bits, n)


# ----------------------------------------------------------------------------- the loop
@dataclass
class BakedLogic:
    machines: list
    inputs: tuple
    outputs: tuple
    path: list = field(default_factory=list)
    checked: dict = field(default_factory=dict)     # compare()'s answer


def _ends(parts: list, all_parts: list, inputs, outputs) -> tuple[list, list]:
    """A group's inputs and outputs: nets that come in from elsewhere, and those that something elsewhere reads."""
    mine = {id(p) for p in parts}
    made = {n for p in parts for n in Net._outs(p)}
    read = [n for p in parts for n in p.ins]
    others = {n for p in all_parts if id(p) not in mine for n in p.ins} | set(outputs)
    return [n for n in dict.fromkeys(read) if n not in made], [n for n in dict.fromkeys(x for p in parts for x in Net._outs(p)) if n in others]


def _halves(parts: list, inputs) -> tuple[list, list, int]:
    """Two pieces with few nets between them, along the way signals take: loops stay whole unless there is only one."""
    net = Net(parts, [n for n in inputs], [])
    groups = net.loops()
    if len(groups) == 1:
        groups = [[k] for k in range(len(parts))]
    best = None
    size = sum(len(g) for g in groups)
    done = 0
    for cut in range(1, len(groups)):
        done += len(groups[cut - 1])
        if not 0.2 <= done / size <= 0.8 and len(groups) > 2:
            continue
        a = {k for g in groups[:cut] for k in g}
        between = {o for k in range(len(parts)) for o in net.outs[k] if any((m in a) != (k in a) for m in net.feeds[o])}
        score = (len(between), abs(done / size - 0.5))
        if best is None or score < best[0]:
            best = (score, cut)
    if best is None:
        best = ((0, 0), max(1, len(groups) // 2))
    a = [parts[k] for g in groups[:best[1]] for k in g]
    b = [parts[k] for g in groups[best[1]:] for k in g]
    return a, b, best[0][0]


def _shape(parts: list, ins: list, outs: list) -> tuple:
    """The block without its names: two with the same shape bake alike."""
    ids = {n: i for i, n in enumerate(ins)}
    for p in parts:
        for n in Net._outs(p):
            ids.setdefault(n, len(ids))
    return (len(ins), tuple((tuple(ids[n] for n in p.ins), tuple(ids[n] for n in Net._outs(p)),
                             (p.table, p.ns) if isinstance(p, Gate) else id(p.next)) for p in parts), tuple(ids[n] for n in outs))


def bake_logic(cells: list, inputs, outputs, most: int = 4000) -> BakedLogic:
    """most: moves (states times input changes) a joined block may have."""
    inputs, outputs, path = tuple(inputs), tuple(outputs), []
    todo = [("all", list(cells))]
    done: list = []
    loose_gates: list = []
    seen: dict = {}
    while todo:
        name, parts = todo.pop(0)
        ins, outs = _ends(parts, cells, inputs, outputs)
        if not outs:
            path.append({"block": name, "gates": len(parts), "did": "dropped", "why": "nothing outside reads what it makes"})
            continue
        shape = _shape(parts, ins, outs)
        if shape in seen:
            m = seen[shape]
            done.append(Machine(name, tuple(ins), tuple(outs), m.next, m.shows, m.delay, m.waves, m.races, m.wakes,
                                tuple(p.name for p in parts), m.bits, m.explored))
            path.append({"block": name, "gates": len(parts), "did": "kept", "why": f"the same as {m.name}: its bake is used again", "states": len(m.shows),
                         "bits": round(m.bits, 2)})
            continue
        try:
            m = explore(parts, ins, outs, name)
        except (TooBig, Unsettled) as e:
            if len(parts) == 1:
                loose_gates += parts
                path.append({"block": name, "gates": 1, "did": "left as it is", "why": str(e)})
                continue
            loose = isinstance(e, Unsettled)
            a, b, between = _halves(parts, ins)
            path.append({"block": name, "gates": len(parts), "did": "split", "nets_between": between,
                         "why": f"{e}: " + ("its pieces may, and they run on as they are" if loose else "two pieces instead")})
            stem = "" if name == "all" else name + "."
            todo += [(f"{stem}1", a), (f"{stem}2", b)]
            continue
        seen[shape] = m
        done.append(m)
        path.append({"block": name, "gates": len(parts), "inputs": len(ins), "outputs": len(outs), "did": "kept", "explored": m.explored, "states": len(m.shows),
                     "bits": round(m.bits, 2), "glitches": len(m.waves), "races": len(m.races),
                     "why": f"{m.explored} states inside, {len(m.shows)} that can be told apart from outside" +
                     ("; its inputs were changed one at a time only" if len(ins) > ALL_CHANGES else "")})
    # joining: the pair with most nets between them first, while the joined block stays small
    tried = set()
    while len(done) > 1:
        links = {}
        for a, b in itertools.combinations(range(len(done)), 2):
            x, y = done[a], done[b]
            n = len(set(x.outs) & set(y.ins)) + len(set(y.outs) & set(x.ins))
            if n and (x.name, y.name) not in tried:
                links[a, b] = n
        if not links:
            break
        a, b = max(links, key=lambda k: (links[k], -len(done[k[0]].shows) * len(done[k[1]].shows)))
        x, y = done[a], done[b]
        tried.add((x.name, y.name))
        ins, outs = _ends([x, y], done + loose_gates, inputs, outputs)
        what = {"block": f"{x.name}+{y.name}", "gates": len(x.made_of) + len(y.made_of), "nets_between": links[a, b]}
        if not outs or (1 << len(ins)) * 2 > most:
            path.append({**what, "did": "apart", "why": f"together it has {len(ins)} inputs: too many moves to be worth it"})
            continue
        try:
            m = explore([x, y], ins, outs, f"{x.name}+{y.name}")
        except (TooBig, Unsettled) as e:
            path.append({**what, "did": "apart", "why": str(e)})
            continue
        size = len(m.shows) << len(ins)
        if size > most:
            path.append({**what, "did": "apart", "states": len(m.shows), "why": f"{size} moves together, {(len(x.shows) << len(x.ins)) + (len(y.shows) << len(y.ins))} apart"})
            continue
        done = [d for k, d in enumerate(done) if k not in (a, b)] + [m]
        path.append({**what, "did": "joined", "states": len(m.shows), "bits": round(m.bits, 2), "glitches": len(m.waves), "races": len(m.races),
                     "why": f"one look-up for two, {len(m.shows)} states that can be told apart"})
    out = BakedLogic(done + loose_gates, inputs, outputs, path)
    out.checked = compare(cells, out)
    if out.checked["wrong"]:
        path.append({"block": "all", "gates": len(cells), "did": "given up", "why": f"not what the gates do, at {out.checked['wrong'][0]}: the gates stay"})
        out.machines = list(cells)
    return out


def _turns(net: Net, seen: list) -> dict:
    out: dict = {}
    for _, i, y in seen:
        out.setdefault(net.names[i], []).append(y)
    return out


def compare(cells: list, baked: BakedLogic, moves: int = 2000, seed: int = 0) -> dict:
    """The gates and the machines side by side over random input changes, from the same power-up: {moves, wrong: [...], work: part
    reactions a change took in each}. Compared: the outputs at rest and every change of theirs on the way. Moves that are races are left out: their end hangs on the gates' delays."""
    rng = random.Random(seed)
    flat, small = Net(cells, baked.inputs, baked.outputs), Net(baked.machines, baked.inputs, baked.outputs)
    x = {n: rng.randint(0, 1) for n in baked.inputs}
    cell_of = {c.name: k for k, c in enumerate(cells)}
    # wake the gates up, then find each machine's state by what it is made of: the same inputs and the same answers to come
    v = [rng.randint(0, 1) for _ in flat.names]
    for n, y in x.items():
        v[flat.at[n]] = y
    try:
        v, s = _awake(flat, v, [0] * len(cells), None)
    except Unsettled:
        return {"moves": 0, "races_left_out": 0, "wrong": [], "why": "the gates never come to rest"}
    states = []
    for m in baked.machines:
        if isinstance(m, Gate):
            states.append(0)
            continue
        ins = sum(v[flat.at[n]] << j for j, n in enumerate(m.ins))
        now = tuple(v[flat.at[n]] for n in m.outs)
        fits = [k for k in range(len(m.shows)) if m.shows[k] == now and m.next[k][ins] == k]
        states.append(_which(m, fits, cells, cell_of, flat, v, rng))
    w = [0] * len(small.names)
    for n, i in small.at.items():
        w[i] = v[flat.at[n]]
    wrong, flat.reactions, small.reactions = [], 0, 0
    left = 0
    for step in range(moves):
        n = rng.choice(baked.inputs)
        change = {n: 1 - v[flat.at[n]]}
        try:
            a = flat.run(v, s, change)
            shaken = [flat.run(v, s, change, [rng.uniform(0.7, 1.3) for _ in cells]) for _ in range(2)]
        except Unsettled:
            left += 1
            continue
        if any(z[0] != a[0] or _turns(flat, z[2]) != _turns(flat, a[2]) for z in shaken):
            left += 1
            continue
        b = small.run(w, states, change)
        v, s = a[:2]
        w, states = b[:2]
        want, got = ([v[flat.at[o]] for o in baked.outputs], _turns(flat, a[2])), ([w[small.at[o]] for o in baked.outputs], _turns(small, b[2]))
        if want[0] == got[0] and want != got and small.raced:
            left += 1
        elif want != got:
            wrong.append((step, n, want, got))
            break
    done = max(moves - left, 1)
    return {"moves": done, "races_left_out": left, "wrong": wrong, "work_gates": round(flat.reactions / done, 2), "work_baked": round(small.reactions / done, 2)}


def _which(m: Machine, fits: list, cells, cell_of, flat: Net, v, rng) -> int:
    """Which of the states that fit now the gates are in: told apart by what they do next, tried on a copy."""
    if len(fits) <= 1:
        return fits[0] if fits else 0
    parts = [cells[cell_of[n]] for n in m.made_of]
    net = Net(parts, m.ins, m.outs)
    start = tuple(v[flat.at[n]] for n in net.names)
    for _ in range(200):
        w, s, at = start, (0,) * len(parts), {k: k for k in fits}
        for _ in range(6):
            n = rng.randrange(len(m.ins))
            try:
                w, s, seen = net.run(w, s, {m.ins[n]: 1 - w[net.at[m.ins[n]]]})
            except Unsettled:
                break
            x = sum(w[net.at[i]] << j for j, i in enumerate(m.ins))
            shown = tuple(w[net.at[o]] for o in m.outs)
            turns = [[y for _, i, y in seen if net.names[i] == o] for o in m.outs]
            at = {k: m.next[c][x] for k, c in at.items() if m.next[c][x] is not None and m.shows[m.next[c][x]] == shown and
                  [[y for _, j, y in m.waves.get((c, x), ()) if j == i] or t for i, t in enumerate(turns)] == turns}
        if len(at) == 1:
            return next(iter(at))
        if at:
            fits = list(at)
    return fits[0]
