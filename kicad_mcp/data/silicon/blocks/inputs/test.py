"""inputs with the settings its Verilog starts with: 44 kHz and 3 ms, so a look every 33 clocks, and four looks make 132."""
import random

N, LOOK = 8, 33


def pins(chip, on):
    chip.set("in", ~on & 0xFF)            # buttons to ground


def watch(chip, clocks):
    """Runs so long: what went on and off in that time, told for one clock each."""
    on, off = [], []
    while clocks > 0:
        clocks -= chip.run_until_change(clocks)
        if v := chip.get("on"):
            on.append(v)
        if v := chip.get("off"):
            off.append(v)
    return on, off


def test_r1_each_pin_goes_on_and_off_after_four_looks(chip):
    pins(chip, 0)
    chip.run(5 * LOOK)
    for i in range(N):
        for level in (1 << i, 0):
            pins(chip, level)
            chip.run(3 * LOOK)
            assert chip.get("state") == (0 if level else 1 << i), "three looks are not enough"
            chip.run(LOOK + 3)
            assert chip.get("state") == level


def test_r1_a_look_is_every_millisecond(chip):
    """From the first moment a pin may count to the last: one look."""
    pins(chip, 0)
    chip.run(400)
    took = []
    for wait in range(0, LOOK, 3):
        chip.run(wait)
        pins(chip, 1)
        n = 0
        while not chip.get("state[0]"):
            chip.run(1)
            n += 1
            assert n < 1000
        took.append(n)
        pins(chip, 0)
        chip.run(200)
    assert 3 * LOOK < min(took) <= 3 * LOOK + 6 and 4 * LOOK - 6 < max(took) <= 4 * LOOK + 3


def test_r2_what_is_shorter_never_counts(chip):
    rng = random.Random(1)
    pins(chip, 0)
    chip.run(400)
    for _ in range(12):
        pins(chip, 0xFF)
        assert watch(chip, rng.randrange(1, 3 * LOOK)) == ([], [])
        pins(chip, 0)
        assert watch(chip, rng.randrange(LOOK, 3 * LOOK)) == ([], [])
    assert chip.get("state") == 0
    pins(chip, 0xFF)
    chip.run(400)
    for _ in range(12):
        pins(chip, 0)
        assert watch(chip, rng.randrange(1, 3 * LOOK)) == ([], [])
        pins(chip, 0xFF)
        assert watch(chip, rng.randrange(LOOK, 3 * LOOK)) == ([], [])
    assert chip.get("state") == 0xFF


def test_r3_going_on_and_off_is_told_once(chip):
    pins(chip, 0)
    chip.run(400)
    for on in (0x01, 0x82, 0xFF, 0x54):
        pins(chip, on)
        assert watch(chip, 500) == ([on], [])
        pins(chip, 0)
        assert watch(chip, 500) == ([], [on])


def test_r4_the_pins_do_not_disturb_each_other(chip):
    rng = random.Random(2)
    had = 0
    pins(chip, 0)
    chip.run(400)
    for _ in range(12):
        new = rng.randrange(256)
        pins(chip, new)
        on, off = watch(chip, 250)
        assert (on, off) == ([new & ~had] if new & ~had else [], [had & ~new] if had & ~new else [])
        assert chip.get("state") == new
        had = new


def test_r1_a_button_held_at_power_up_counts_as_pressed_then(chip):
    pins(chip, 0x10)
    assert watch(chip, 400)[0][-1] == 0x10
    assert chip.get("state") == 0x10
