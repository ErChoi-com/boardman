"""SERVO4 against README.md: every test gets a chip fresh out of its reset. Run by check(own_chip={"path": ...})."""
import random

FRAME = 20000           # clocks, each a microsecond


def load(chip, servo, width):
    chip.set("channel", servo)
    chip.set("width", width)
    chip.set("load", 1)
    chip.run(3)


def drop(chip):
    chip.set("load", 0)
    chip.run(3)


def lengths(chip):
    """How long each pulse of the next whole frame lasts."""
    while chip.get("pulse"):
        chip.run_until_change(FRAME)
    while not chip.get("pulse"):
        chip.run_until_change(FRAME)
    t, was, out = 0, 0b1111, [0] * 4
    assert chip.get("pulse") == was, "they begin together"
    while was:
        t += chip.run_until_change(FRAME)
        now = chip.get("pulse")
        for i in range(4):
            if (was & ~now) >> i & 1:
                out[i] = t
        was = now
    return out


def test_the_middle_after_a_reset(chip):
    assert lengths(chip) == [1500] * 4


def test_each_servo_gets_its_own_width(chip):
    rng = random.Random(1)
    for widths in ([0, 255, 3, 200], [255, 0, 252, 55], *([rng.randrange(256) for _ in range(4)] for _ in range(4))):
        for i in rng.sample(range(4), 4):
            load(chip, i, widths[i])
            drop(chip)
        assert lengths(chip) == [500 + 8 * w for w in widths]


def test_only_the_rising_edge_of_load_takes_a_width(chip):
    load(chip, 2, 10)
    for servo, width in ((2, 90), (1, 90)):         # LOAD still high
        chip.set("channel", servo)
        chip.set("width", width)
        chip.run(10)
    drop(chip)
    chip.set("width", 91)                           # and low
    chip.run(10)
    assert lengths(chip) == [1500, 1500, 580, 1500]


def test_a_frame_is_twenty_milliseconds(chip):
    while not chip.get("frame"):
        chip.run_until_change(FRAME)
    for _ in range(2):
        chip.run(1)
        assert not chip.get("frame")
        n = 1
        while not chip.get("frame"):
            n += chip.run_until_change(FRAME)
        assert n == FRAME


def test_reset_ends_the_pulses_at_once(chip):
    load(chip, 0, 5)
    while not chip.get("pulse"):
        chip.run_until_change(FRAME)
    chip.set("reset", 1)
    assert chip.get("pulse") == 0
    chip.run(5)
    chip.set("reset", 0)
    drop(chip)
    assert lengths(chip) == [1500] * 4
