"""The property templates themselves: each passes a rule that holds and
catches one that does not, naming the seed that broke it.

Copied from ErChoi-com/DiscordBot tests/test_quality_properties.py (MIT), with pytest.raises and
monkeypatch replaced by the two helpers below so tests/run_tests.py runs it, plus tests for the
templates boardman added or changed (catches, order_independent, numpy's False)."""
from __future__ import annotations

import contextlib
import json
import os
import re

from quality import properties as P


@contextlib.contextmanager
def _no_seed_offset():
    """These tests are about the templates: they read the seeds a failure names."""
    old = os.environ.pop("PROPERTY_SEED_OFFSET", None)
    try:
        yield
    finally:
        if old is not None:
            os.environ["PROPERTY_SEED_OFFSET"] = old


@contextlib.contextmanager
def _raises(exc, match: str | None = None):
    """pytest.raises, enough for these tests: the error must come, and match its message."""
    with _no_seed_offset():
        try:
            yield
        except exc as e:
            assert match is None or re.search(match, str(e)), f"{e!r} does not match {match!r}"
            return
    raise AssertionError(f"{exc.__name__} was not raised")


def ints(rng):
    return rng.randint(-1_000, 1_000)


def int_lists(rng):
    return [rng.randint(-50, 50) for _ in range(rng.randint(0, 30))]


def _broken(fn, *args, **kwargs) -> str:
    with _no_seed_offset():
        try:
            fn(*args, **kwargs)
        except P.PropertyFailure as e:
            return str(e)
    raise AssertionError("PropertyFailure was not raised")


def test_idempotent():
    assert P.idempotent(abs, ints) == len(P.DEFAULT_SEEDS)
    assert "idempotent broken at seed" in _broken(P.idempotent, lambda x: x + 1, ints)


def test_round_trip():
    P.round_trip(json.dumps, json.loads, int_lists)
    assert "came back as" in _broken(P.round_trip, json.dumps, lambda s: json.loads(s)[:1], int_lists)


def test_bounded():
    P.bounded(abs, ints, lo=lambda x: 0, hi=lambda x: 1_000)
    assert "below the lower bound" in _broken(P.bounded, lambda x: x, ints, lo=lambda x: 0)
    assert "above the upper bound" in _broken(P.bounded, lambda x: x * 2, ints, hi=lambda x: 1_000)


def test_monotonic():
    def pairs(rng):
        a, b = sorted((ints(rng), ints(rng)))
        return a, b
    P.monotonic(lambda x: x ** 3, pairs)
    assert "monotonic broken" in _broken(P.monotonic, lambda x: x * x, pairs)


def test_order_independent():
    P.order_independent(sorted, int_lists)
    assert "after a shuffle" in _broken(P.order_independent, lambda xs: xs[:1], lambda rng: [1, 2, 3, rng.randint(4, 9)])


def test_deterministic():
    P.deterministic(sorted, int_lists)
    calls = iter(range(10**6))
    assert "deterministic broken" in _broken(P.deterministic, lambda x: next(calls), ints)


def test_nothing_lost():
    P.nothing_lost(sorted, int_lists)
    assert "lost" in _broken(P.nothing_lost, lambda xs: sorted(set(xs)), lambda rng: [1, 1, rng.randint(2, 9)])
    assert "invented or repeated [99]" in _broken(P.nothing_lost, lambda xs: xs + [99], int_lists)


def test_postcondition():
    P.postcondition(sorted, int_lists, lambda xs, out: all(a <= b for a, b in zip(out, out[1:])))
    assert "fails the postcondition" in _broken(P.postcondition, lambda xs: xs[::-1], lambda rng: [1, 2, rng.randint(3, 9)],
                                                lambda xs, out: out[0] <= out[-1])

    def first_is_smallest(xs, out):
        assert out[0] == min(xs), f"{out[0]} is not the smallest"
    assert "is not the smallest" in _broken(P.postcondition, lambda xs: xs, lambda rng: [5, rng.randint(0, 4)],
                                            first_is_smallest)


def test_check_in_order_names_the_position_that_went_wrong():
    order = ["a", "b", "c"]
    P.check_in_order(["a", "b", "c", "a"], order)            # round and round
    P.check_in_order([], order)
    with _raises(AssertionError, match=r"position 2: reached 'a', expected 'c' \(pass 1, step 3 of 3\)"):
        P.check_in_order(["a", "b", "a"], order)            # skipped c
    with _raises(AssertionError, match="position 1"):
        P.check_in_order(["a", "a"], order)                 # repeated a
    with _raises(AssertionError, match="empty order"):
        P.check_in_order(["a"], [])


def test_for_all_reports_the_seed_for_a_failure_while_generating():
    def generator(rng):
        assert rng.random() < 0.9, "step invariant broke"
        return 1
    message = _broken(P.for_all, generator, lambda case: None)
    assert "while generating: step invariant broke" in message


def test_for_all_treats_false_as_a_failure_and_none_as_a_pass():
    P.for_all(ints, lambda x: None)
    assert "for_all broken at seed 0" in _broken(P.for_all, ints, lambda x: False)


def test_a_generator_that_skips_everything_is_itself_a_failure():
    assert P.for_all(lambda rng: P.SKIP if rng.random() < 0.5 else 1, lambda x: True, min_cases=50) >= 50
    assert "only 0 cases ran" in _broken(P.for_all, lambda rng: P.SKIP, lambda x: True)


def test_the_same_seeds_give_the_same_cases():
    seen: list[list[int]] = []
    for _ in range(2):
        cases: list[int] = []
        P.for_all(ints, cases.append, seeds=range(20))
        seen.append(cases)
    assert seen[0] == seen[1]


def test_metamorphic():
    def search(case):
        words, query = case
        return [w for w in words if all(term in w for term in query)]

    def cases(rng):
        words = ["".join(rng.choice("abc") for _ in range(rng.randint(1, 5))) for _ in range(20)]
        return words, [rng.choice("abc")]

    def narrower(case):
        return case[0], case[1] + ["c"]

    P.metamorphic(search, cases, change=narrower, expect=lambda before, after: set(after) <= set(before))
    message = _broken(P.metamorphic, search, cases, change=narrower,
                      expect=lambda before, after: len(after) == len(before))
    assert "before the change" in message


def test_undoes():
    def cases(rng):
        return set(rng.sample(range(50), rng.randint(0, 10))), rng.randint(0, 60)

    def add(s, x):
        s.add(x)
        return x                        # the receipt: what to take back out

    P.undoes(add, lambda s, x: s.discard(x),
             lambda rng: (lambda st, x: (st - {x}, x))(*cases(rng)))       # x not already in s
    # Adding something already present and then removing it loses it: a real undo bug.
    assert "left" in _broken(P.undoes, add, lambda s, x: s.discard(x),
                             lambda rng: ({1, 2, 3}, rng.choice([1, 2, 3])))


def test_matches_reference():
    def fast_sum(xs):
        return sum(xs)

    def obvious_sum(xs):
        total = 0
        for x in xs:
            total += x
        return total

    P.matches_reference(fast_sum, obvious_sum, int_lists)
    assert "the reference gives" in _broken(P.matches_reference, lambda xs: sum(xs[1:]), obvious_sum,
                                            lambda rng: [rng.randint(1, 9)] + int_lists(rng))


def test_never_crashes():
    def hostile(rng):
        return rng.choice(["", "{", "[1,", "null", "\x00", "é" * 5, '{"a": 1}', "9" * 400])

    def parse_or_none(text):
        try:
            return json.loads(text)
        except ValueError:
            return None

    P.never_crashes(parse_or_none, hostile)
    P.never_crashes(json.loads, hostile, allowed=(ValueError,))
    assert "raised JSONDecodeError" in _broken(P.never_crashes, json.loads, hostile)


class _BoundedQueue:
    """Keeps the newest `size` items. The buggy one forgets to drop the oldest."""

    def __init__(self, size=3, buggy=False):
        self.items, self.size, self.buggy = [], size, buggy

    def push(self, x):
        self.items.append(x)
        if len(self.items) > self.size and not (self.buggy and x == 7):
            self.items.pop(0)

    def pop(self):
        return self.items.pop(0) if self.items else None


def _queue_steps():
    def model_push(m, x):
        m.append(x)
        del m[:-3]

    return [
        P.Step("push", lambda rng: (rng.randint(0, 9),), lambda q, x: q.push(x), model_push),
        P.Step("pop", lambda rng: (), lambda q: q.pop(), lambda m: m.pop(0) if m else None),
    ]


def test_stateful_agrees_with_the_model_after_every_step():
    assert P.stateful(_BoundedQueue, list, _queue_steps(), agree=lambda q, m: q.items == m) == len(P.DEFAULT_SEEDS)


def test_stateful_names_the_steps_that_lead_to_the_bug():
    message = _broken(P.stateful, lambda: _BoundedQueue(buggy=True), list, _queue_steps(),
                      agree=lambda q, m: q.items == m)
    assert "stateful broken at seed" in message and "push(7,)" in message and "steps:" in message


def test_idempotent_in_place():
    class Cursor:
        def __init__(self, pending):
            self.at, self.pending = 0, pending

        def apply_pending(self):            # right: a record is used once
            self.at, self.pending = self.at + self.pending, 0
            return self.at

        def apply_again(self):              # the walk bug: the old record re-applied
            self.at += self.pending
            return self.at

    def cursors(rng):
        return Cursor(rng.randint(1, 9))

    P.idempotent_in_place(Cursor.apply_pending, cursors, observe=lambda c: c.at)
    assert "acting again returned" in _broken(P.idempotent_in_place, Cursor.apply_again, cursors)
    assert "acting again left" in _broken(P.idempotent_in_place, Cursor.apply_again, cursors,
                                          observe=lambda c: c.at, same_result=False)


def test_in_order_names_the_walk_that_jumped():
    order = list("abcdef")

    def history(rng):
        k = rng.randint(1, 5)
        return {"good": order[:k] + order[k:] + order[:2], "skips": order[:k] + order[k + 1:]}

    P.in_order(lambda h: {"good": (h["good"], order)}, history)
    assert "walk 'skips': position" in _broken(P.in_order, lambda h: {"skips": (h["skips"], order)}, history)


def test_stateful_compares_refusals_by_their_type():
    def model_take(m, n):
        if n > len(m):
            raise ValueError(n)
        del m[:n]

    def right_take(q, n):
        if n > len(q.items):
            raise ValueError("not enough")
        del q.items[:n]

    def lax_take(q, n):                     # takes what is there instead of refusing
        del q.items[:n]

    push = P.Step("push", lambda rng: (rng.randint(0, 9),), lambda q, x: q.items.append(x), lambda m, x: m.append(x))

    def steps(take):
        return [push, push, P.Step("take", lambda rng: (rng.randint(0, 3),), take, model_take)]

    agree = lambda q, m: q.items == m  # noqa: E731
    P.stateful(lambda: _BoundedQueue(size=99), list, steps(right_take), agree=agree)
    message = _broken(P.stateful, lambda: _BoundedQueue(size=99), list, steps(lax_take), agree=agree)
    assert "the model raised ValueError" in message


def test_an_unexpected_error_in_a_check_is_reported_with_its_seed_and_case():
    message = _broken(P.round_trip, json.dumps, lambda s: json.loads(s[:-1]), lambda rng: [rng.randint(0, 9)])
    assert "round_trip broken at seed 0: raised JSONDecodeError" in message and "case: [" in message


def test_a_seed_offset_tries_new_cases_and_names_the_seed_it_broke_at():
    with _no_seed_offset():
        plain: list[int] = []
        P.for_all(ints, plain.append, seeds=range(20))
        os.environ["PROPERTY_SEED_OFFSET"] = "1000"
        try:
            shifted: list[int] = []
            P.for_all(ints, shifted.append, seeds=range(20))
            try:
                P.for_all(ints, lambda x: False)
                raise AssertionError("PropertyFailure was not raised")
            except P.PropertyFailure as e:
                assert "broken at seed 1000" in str(e)
        finally:
            del os.environ["PROPERTY_SEED_OFFSET"]
    assert shifted != plain
    assert shifted == [ints(__import__("random").Random(s)) for s in range(1000, 1020)]


# ----------------------------------------------------------------------- boardman's additions
def test_order_independent_tries_an_order_that_differs():
    """The shuffle is seeded by the list's length, and for five items it leaves the first one in
    place: a function that returns its first item must still be caught on five-item lists."""
    pairs = lambda rng: rng.sample(range(100), 5)  # noqa: E731
    P.order_independent(sorted, pairs)
    assert "order_independent broken" in _broken(P.order_independent, lambda x: x[0], pairs)


def test_a_numpy_false_is_a_failure_in_every_template():
    """np.False_ fails like False wherever a template reads a check's answer (its type is
    numpy.bool in numpy 2, so a test of the type's name would miss it); np.True_ passes."""
    import numpy as np
    P.for_all(ints, lambda x: np.True_)
    assert "for_all broken" in _broken(P.for_all, ints, lambda x: np.False_)
    assert "fails the postcondition" in _broken(P.postcondition, sorted, int_lists, lambda xs, out: np.False_)
    lists = lambda rng: [rng.randint(0, 9) for _ in range(rng.randint(1, 5))]  # noqa: E731
    P.catches(lambda x: np.bool_(min(x) >= 0), lists, break_it=lambda x: x + [-1])
    drift = _broken(P.stateful, _BoundedQueue, list, _queue_steps(), agree=lambda q, m: np.False_)
    assert "real and model disagree" in drift


def test_stateful_fails_when_the_state_drifts_though_every_step_returns_the_same():
    """Steps that return nothing can't show a bug by their result; agree() must catch it."""
    push = P.Step("push", lambda rng: (rng.randint(0, 9),), lambda q, x: q.items.append(x * 2),
                  lambda m, x: m.append(x))
    message = _broken(P.stateful, _BoundedQueue, list, [push], agree=lambda q, m: q.items == m)
    assert "real and model disagree" in message and "push(" in message


def test_stateful_without_compare_still_checks_that_both_refuse_alike():
    """compare=False skips comparing results, not refusals: a step that refuses only on one side fails."""
    def model_pop(m):
        if not m:
            raise IndexError("empty")
        return m.pop(0)
    lax = P.Step("pop", lambda rng: (), lambda q: q.pop(), model_pop, compare=False)
    message = _broken(P.stateful, _BoundedQueue, list, [lax], length=(1, 3), agree=lambda q, m: None)
    assert "pop: real None, model raised IndexError" in message, message


def test_catches_needs_the_check_to_fail_once_broken_and_to_name_the_fault():
    """catches passes a check that bites and names the fault; it fails a check that passes either
    way, one that fails before anything is broken, and one whose failure doesn't name the fault."""
    def check(x):
        bad = [i for i, v in enumerate(x) if v < 0]
        assert not bad, f"negative at {bad}"

    def break_it(x):
        return x[:-1] + [-1]
    lists = lambda rng: [rng.randint(0, 9) for _ in range(rng.randint(1, 5))]  # noqa: E731
    P.catches(check, lists, break_it=break_it, named=lambda y: [str(len(y) - 1)])
    assert "still passes after the mistake" in _broken(P.catches, lambda x: None, lists, break_it=break_it)
    assert "fails before anything was broken" in _broken(P.catches, check, lambda rng: [-1], break_it=break_it)
    returns_false = lambda x: min(x) >= 0  # noqa: E731  (fails by returning False, not by raising)
    P.catches(returns_false, lists, break_it=break_it)
    assert "fails before anything was broken" in _broken(P.catches, returns_false, lambda rng: [-1], break_it=break_it)
    assert "without naming" in _broken(P.catches, lambda x: check(x) or None, lists, break_it=break_it,
                                       named=lambda y: ["nowhere"])


def test_the_runner_fails_a_test_that_leaves_a_file_open():
    """A file left for the garbage collector raises its ResourceWarning in a destructor, where no
    warnings filter sees it: the runner must still fail the test, and pass one that closes it."""
    import run_tests

    def leaks():
        open(__file__, encoding="utf-8")  # noqa: SIM115  (left open on purpose)

    def closes():
        with open(__file__, encoding="utf-8"):
            pass
    ok, msg = run_tests.run_one(leaks)
    assert not ok and "ResourceWarning" in msg, msg
    assert run_tests.run_one(closes) == (True, "")


# ------------------------------------------------------------------ from ErChoi-com/agent-harness
def test_equivalence_relation():
    """Passes "same last digit"; catches a likeness that doesn't chain, one that works only one way round,
    one that isn't true of a thing itself, and a generator that never makes a chain."""
    triples = lambda rng: tuple(rng.randint(0, 30) for _ in range(3))  # noqa: E731
    P.equivalence_relation(lambda a, b: a % 5 == b % 5, triples)
    near = lambda a, b: abs(a - b) <= 5  # noqa: E731
    assert "but the first and last differ" in _broken(P.equivalence_relation, near, triples)
    P.equivalence_relation(near, triples, transitive=False)
    assert "the other way round" in _broken(P.equivalence_relation, lambda a, b: a <= b, triples)
    assert "not the same as itself" in _broken(P.equivalence_relation, lambda a, b: a != b, triples)
    assert "never tested" in _broken(P.equivalence_relation, lambda a, b: a == b, triples)


def test_a_function_that_changes_its_input_is_not_compared_with_its_own_change():
    """The function gets a copy of the case and its answer is copied: without that, one that edits the list in
    place, or hands out the same live object each time, agrees with itself whatever it does."""
    lists = lambda rng: [rng.randint(0, 9) for _ in range(3)]  # noqa: E731

    def grows(x):
        x.append(1)
        return x
    assert "idempotent broken" in _broken(P.idempotent, grows, lists)
    assert "matches_reference broken" in _broken(P.matches_reference, grows, lambda x: x, lists)
    live = []

    def hands_out_its_state(x):
        live.append(x)
        return live
    assert "deterministic broken" in _broken(P.deterministic, hands_out_its_state, ints)


def test_a_rule_that_compared_nothing_fails():
    """Each of these used to pass without having tested anything."""
    with _raises(ValueError, "nothing to compare"):
        P.idempotent_in_place(lambda x: None, ints, same_result=False)
    assert "pass observe" in _broken(P.idempotent_in_place, lambda x: None, ints)
    with _raises(ValueError, "pass lo, hi or both"):
        P.bounded(abs, ints)
    with _raises(ValueError, "nothing would be tested"):
        P.stateful(list, list, [P.Step("noop", lambda rng: (), len, len, compare=False)])
    assert "nothing was tested" in _broken(P.in_order, lambda rng: {"walk": ([], [1, 2])}, ints)

    async def coroutine(x):
        return x
    assert "ran none of it" in _broken(P.never_crashes, coroutine, ints)


def test_a_check_may_say_what_is_wrong():
    """A returned string, an empty result or anything merely truthy is a failure; all once counted as a
    pass, so `x == want or x` could never fail (four tests here were written that way)."""
    assert "R1 is missing" in _broken(P.for_all, ints, lambda x: "R1 is missing")
    assert "the check failed" in _broken(P.for_all, ints, lambda x: [])
    assert "fails the postcondition: too big" in _broken(P.postcondition, abs, ints, lambda x, out: "too big")
    assert "neither True, None nor a string" in _broken(P.for_all, ints, lambda x: x < 0 or [x])
    assert "neither True, None nor a string" in _broken(P.postcondition, abs, ints, lambda x, out: re.match("", "a"))
    assert "neither True, None nor a string" in _broken(P.for_all, ints, lambda x: 1)
    assert "neither yes nor no" in _broken(P.metamorphic, abs, ints, change=lambda x: x, expect=lambda a, b: None)
