"""servo at 1 MHz, so a clock is a microsecond."""
import random

N, FRAME = 4, 20000


def give(chip, widths):
    chip.set("width", sum(v << 8 * i for i, v in enumerate(widths)))


def edges(chip, clocks):
    """[(when, servo, level)] of what the outputs did in so many clocks."""
    was, t, out = chip.get("pulse"), 0, []
    while t < clocks:
        t += chip.run_until_change(clocks - t)
        now = chip.get("pulse")
        out += [(t, i, now >> i & 1) for i in range(N) if (now ^ was) >> i & 1]
        was = now
    return out


def to_a_frame(chip):
    """Runs until pulses have just begun."""
    while chip.get("pulse"):
        chip.run_until_change(FRAME)
    chip.run_until_change(2 * FRAME)
    assert chip.get("pulse"), "no pulse"


def test_r1_width_and_frame(chip):
    rng = random.Random(1)
    chip.set("on", 0xF)
    for widths in ([0, 1, 2, 4], [8, 16, 32, 64], [128, 250, 125, 255], *([rng.randrange(256) for _ in range(N)] for _ in range(2))):
        give(chip, widths)
        to_a_frame(chip)
        begin = edges(chip, FRAME)
        ends = {i: t for t, i, v in begin if not v}
        assert ends == {i: 500 + 8 * w for i, w in enumerate(widths)}
        assert [(t, i) for t, i, v in begin if v] == [(FRAME, i) for i in range(N)], "the next one 20 ms later"


def test_r1_only_those_that_are_on(chip):
    give(chip, [10, 20, 30, 40])
    for on in (1, 2, 4, 8, 5, 10):
        chip.set("on", on)
        to_a_frame(chip)
        assert {i: t for t, i, v in edges(chip, FRAME - 1) if not v} == {i: 580 + 80 * i for i in range(N) if on >> i & 1}


def test_r2_no_pulse_at_power_up(chip):
    give(chip, [125] * N)
    assert chip.get("pulse") == 0
    assert edges(chip, 2 * FRAME + 10) == []


def test_r3_a_pulse_is_finished_as_it_began(chip):
    give(chip, [100] * N)
    chip.set("on", 0xF)
    to_a_frame(chip)
    chip.run(300)
    give(chip, [20] * N)
    chip.set("on", 0x3)
    assert {i: t + 300 for t, i, v in edges(chip, FRAME - 301) if not v} == {i: 1300 for i in range(N)}
    to_a_frame(chip)
    assert {i: t for t, i, v in edges(chip, FRAME - 1) if not v} == {0: 660, 1: 660}


def test_r4_safe_lets_no_pulse_begin(chip):
    give(chip, [50] * N)
    chip.set("on", 0xF)
    to_a_frame(chip)
    chip.run(100)
    chip.set("safe", 1)
    assert {i: t + 100 for t, i, v in edges(chip, 3 * FRAME) if not v} == {i: 900 for i in range(N)}
    chip.set("safe", 0)
    to_a_frame(chip)
    assert len(edges(chip, 1000)) == N
