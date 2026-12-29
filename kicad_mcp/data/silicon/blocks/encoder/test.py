"""encoder with HOLD 3 and CLICK 4. The reference is the knob itself: at place p its lines are PHASES[p % 4]."""
import random

PHASES = ((0, 0), (1, 0), (1, 1), (0, 1))       # A leads B on the way up
HOLD, CLICK = 3, 4
SEEN = HOLD + 6             # clocks from a pin to the position


def lines(chip, place):
    a, b = PHASES[place % 4]
    chip.set("a", a)
    chip.set("b", b)


def position(chip):
    v = chip.get("position")
    return v - 65536 if v >> 15 else v


def run(chip, clocks):
    """Runs so long and counts the clicks: up less down, and how many in all."""
    net = many = 0
    for _ in range(clocks):
        chip.run(1)
        up, down = chip.get("up"), chip.get("down")
        net, many = net + up - down, many + up + down
    return net, many


def start(chip, place=0):
    lines(chip, place)
    chip.run(40)


def test_r1_the_position_follows_the_knob(chip):
    start(chip)
    rng, place = random.Random(1), 0
    for _ in range(400):
        place += rng.choice((-1, 1, 1))
        lines(chip, place)
        chip.run(SEEN)
        assert position(chip) == place
    assert not chip.get("missed")


def test_r1_through_zero_and_as_fast_as_it_goes(chip):
    start(chip)
    place = 0
    for way, steps in ((-1, 300), (1, 700), (-1, 500)):
        for _ in range(steps):
            place += way
            lines(chip, place)
            chip.run(HOLD + 1)
        chip.run(SEEN)
        assert position(chip) == place


def test_r1_all_sixteen_bits(chip):
    start(chip)
    for place in range(1, 40001):
        lines(chip, place)
        chip.run(HOLD + 1)
    chip.run(SEEN)
    assert position(chip) == 40000 - 65536


def test_r2_a_short_pulse_is_no_step(chip):
    for rest in range(4):
        start(chip, rest)
        was = position(chip)
        for line, level in zip(("a", "b"), PHASES[rest]):
            for clocks in range(1, HOLD + 1):
                for _ in range(3):
                    chip.set(line, 1 - level)
                    chip.run(clocks)
                    chip.set(line, level)
                    chip.run(1)
                chip.run(20)
                assert position(chip) == was, (rest, line, clocks)
            chip.set(line, 1 - level)
            chip.run(HOLD + 1)
            chip.set(line, level)
            chip.run(3)
            assert abs(position(chip) - was) == 1, "one clock more is a step"
            chip.run(20)
            assert position(chip) == was


def _woken(chip, place):
    chip.set("rst_n", 0)
    lines(chip, place)
    chip.run(8)
    chip.set("rst_n", 1)


def test_r3_it_starts_wherever_it_rests(chip):
    for place in range(4):
        _woken(chip, place)
        assert run(chip, 60) == (0, 0) and position(chip) == 0 and not chip.get("missed"), place
        lines(chip, place + 1)
        chip.run(SEEN)
        assert position(chip) == 1


def test_r3_it_has_started_soon(chip):
    _woken(chip, 0)
    chip.run(12)
    lines(chip, 1)
    chip.run(SEEN)
    assert position(chip) == 1


def test_r4_one_click_for_each_place_of_rest(chip):
    start(chip)
    place = 0
    for way in (1, 1, 1, -1, -1, -1, -1, -1, 1, 1):
        net = many = 0
        for _ in range(CLICK):
            place += way
            lines(chip, place)
            n, m = run(chip, SEEN)
            net, many = net + n, many + m
        assert (net, many) == (way, 1)


def test_r4_trembling_makes_no_click(chip):
    start(chip)
    for reach in (1, 2, 3):
        for way in (1, -1):
            for _ in range(5):
                for place in [way * i for i in range(reach + 1)] + [way * i for i in range(reach, -1, -1)]:
                    lines(chip, place)
                    assert run(chip, SEEN) == (0, 0), (reach, way)


def test_r5_both_lines_at_once_is_missed(chip):
    start(chip)
    for place in range(4):
        lines(chip, place)
        chip.run(SEEN)
        assert not chip.get("missed")
        lines(chip, place + 2)
        chip.run(SEEN)
        assert chip.get("missed") and position(chip) == place
        chip.run(50)
        assert chip.get("missed")
        chip.set("clear", 1)
        chip.run(1)
        chip.set("clear", 0)
        assert not chip.get("missed")
        lines(chip, place)
        chip.run(SEEN)
        chip.set("clear", 1)
        chip.run(1)
        chip.set("clear", 0)
    chip.set("clear", 1)
    lines(chip, 5)
    for _ in range(SEEN):
        chip.run(1)
        if chip.get("missed"):
            break
    else:
        raise AssertionError("missed in the same clock as clear is not lost")
