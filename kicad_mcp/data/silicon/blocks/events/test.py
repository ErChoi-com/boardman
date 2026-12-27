"""events with 4 sources and room for 8. The reference is a list."""
import random

N, DEPTH = 4, 8


def tell(chip, *which):
    """These happen in one clock."""
    chip.set("happened", sum(1 << i for i in which))
    chip.run(1)
    chip.set("happened", 0)


def next_(chip):
    return chip.get("next")


def pop(chip):
    got = next_(chip)
    chip.set("pop", 1)
    chip.run(1)
    chip.set("pop", 0)
    return got


def lost(chip):
    got = chip.get("lost")
    chip.set("clear", 1)
    chip.run(1)
    chip.set("clear", 0)
    return got


def test_r1_in_the_order_of_time(chip):
    rng, there = random.Random(1), []
    for _ in range(600):
        if len(there) < DEPTH and rng.random() < 0.5:
            i = rng.randrange(N)
            tell(chip, i)
            chip.run(1)
            there.append(i + 1)
        elif there:
            assert pop(chip) == there.pop(0)
        assert next_(chip) == (there[0] if there else 0) and chip.get("irq_n") == (not there)
    assert not chip.get("lost")


def test_r1_of_several_at_once_the_lowest_first(chip):
    for which in ((0, 1, 2, 3), (3, 1), (2, 0), (3, 2, 1)):
        tell(chip, *which)
        chip.run(N)
        assert [pop(chip) for _ in which] == [i + 1 for i in sorted(which)]
        assert next_(chip) == 0


def test_r1_while_others_still_wait_for_their_place(chip):
    tell(chip, 1, 2, 3)
    tell(chip, 0)
    chip.run(N)
    assert [pop(chip) for _ in range(5)] == [2, 1, 3, 4, 0]


def test_r2_empty_says_so(chip):
    assert next_(chip) == 0 and chip.get("irq_n") == 1
    tell(chip, 2)
    chip.run(1)
    assert next_(chip) == 3 and chip.get("irq_n") == 0
    pop(chip)
    assert next_(chip) == 0 and chip.get("irq_n") == 1


def test_r3_taking_from_an_empty_queue_does_nothing(chip):
    for _ in range(5):
        assert pop(chip) == 0
    for i in (1, 3, 0):
        tell(chip, i)
    chip.run(1)
    assert [pop(chip) for _ in range(4)] == [2, 4, 1, 0]


def test_r3_a_place_given_and_taken_in_one_clock(chip):
    tell(chip, 0)
    chip.run(1)
    for i in (1, 2, 3, 0, 1, 2, 3):
        tell(chip, i)
        assert pop(chip) == (i - 1) % N + 1
    assert pop(chip) == 4


def test_r4_what_has_no_place_is_told(chip):
    for i in range(DEPTH):
        tell(chip, i % N)
        chip.run(1)
    tell(chip, 0)                   # waits outside: nothing is lost yet
    chip.run(3)
    assert not chip.get("lost")
    tell(chip, 0)                   # the same again has nowhere to go
    assert chip.get("lost")
    chip.run(5)
    assert lost(chip) and not lost(chip)
    tell(chip, 0)
    assert lost(chip), "and every time anew"
    assert [pop(chip) for _ in range(2)] == [1, 2]
    chip.run(1)
    assert [pop(chip) for _ in range(8)] == [3, 4, 1, 2, 3, 4, 1, 0]


def test_r4_whichever_it_is(chip):
    for which in range(N):
        for i in range(DEPTH):
            tell(chip, which)
            chip.run(1)
        tell(chip, *range(N))           # one of each may wait outside
        chip.run(2)
        assert not chip.get("lost")
        tell(chip, which)
        assert lost(chip), which
        got = [pop(chip) for _ in range(2)]
        chip.run(3 * N)
        while v := pop(chip):
            got.append(v)
            chip.run(3)
        assert got == [which + 1] * DEPTH + [1, 2, 3, 4]


def test_r4_lost_in_the_clock_that_clears_it_is_not_forgotten(chip):
    for _ in range(DEPTH + 1):
        tell(chip, 2)
        chip.run(1)
    chip.set("clear", 1)
    tell(chip, 2)
    chip.set("clear", 0)
    assert chip.get("lost")


def test_r4_full_and_empty_in_every_place_of_the_queue(chip):
    for turn in range(2 * DEPTH + 1):
        for i in range(DEPTH):
            tell(chip, (i + turn) % N)
            chip.run(1)
        assert not chip.get("lost")
        assert [pop(chip) for _ in range(DEPTH)] == [(i + turn) % N + 1 for i in range(DEPTH)]
        assert next_(chip) == 0
        tell(chip, 0)
        chip.run(1)
        assert pop(chip) == 1
