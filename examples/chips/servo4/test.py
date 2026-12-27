def _bits(chip, name, n, v):
    for i in range(n):
        chip.set(f"{name}[{i}]", v >> i & 1)


def _length(chip, pin):
    """Clocks that the next whole pulse on the pin lasts."""
    while chip.get(pin):
        chip.run(1)
    while not chip.get(pin):
        chip.run(1)
    n = 0
    while chip.get(pin):
        chip.run(1)
        n += 1
    return n


def test_the_middle_after_a_reset(chip):
    assert [_length(chip, f"pulse[{i}]") for i in range(4)] == [1500] * 4


def test_each_servo_gets_its_own_width(chip):
    widths = [0, 255, 3, 200]
    for i, w in enumerate(widths):
        _bits(chip, "channel", 2, i)
        _bits(chip, "width", 8, w)
        chip.set("load", 1)
        chip.run(4)
        chip.set("load", 0)
        chip.run(4)
    assert [_length(chip, f"pulse[{i}]") for i in range(4)] == [500 + 8 * w for w in widths]


def test_a_frame_is_twenty_milliseconds(chip):
    while not chip.get("frame"):
        chip.run(1)
    chip.run(1)
    n = 1
    while not chip.get("frame"):
        chip.run(1)
        n += 1
    assert n == 20000
