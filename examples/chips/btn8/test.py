"""BTN8 against README.md: every test gets a chip fresh out of its reset. Run by check(own_chip={"path": ...})."""
import random

HOLD = 5000             # clocks a pin must be still
SEEN = HOLD + 5         # and the clocks to and from the flip-flops


def buttons(chip, pressed):
    for i in range(8):
        chip.set(f"btn_n[{i}]", not pressed >> i & 1)


def read(chip):
    return chip.spi([0])[0]


def start(chip):
    buttons(chip, 0)
    chip.run(SEEN)
    read(chip)
    chip.run(5)


def test_each_button_has_its_bit(chip):
    start(chip)
    for i in range(8):
        buttons(chip, 1 << i)
        chip.run(SEEN)
        assert chip.get("irq_n") == 0
        assert read(chip) == 1 << i
        assert chip.get("irq_n") == 1


def test_any_buttons_together(chip):
    start(chip)
    rng = random.Random(1)
    for _ in range(50):
        pressed = rng.randrange(256)
        buttons(chip, pressed)
        chip.run(SEEN)
        assert read(chip) == pressed


def test_bounce_is_not_a_press(chip):
    start(chip)
    rng = random.Random(2)
    for bounce in range(40):
        buttons(chip, (bounce + 1) % 2 << 3)
        chip.run(rng.randint(1, HOLD - 200))        # reading takes some too
        assert chip.get("irq_n") == 1 and read(chip) == 0
    buttons(chip, 1 << 3)
    chip.run(SEEN)
    assert read(chip) == 1 << 3


def test_a_change_during_the_byte_is_not_lost(chip):
    start(chip)
    buttons(chip, 1)
    chip.run(SEEN)
    buttons(chip, 3)
    chip.run(HOLD - 20)
    first = read(chip)
    chip.run(100)
    assert first == 1 and chip.get("irq_n") == 0
    assert read(chip) == 3 and chip.get("irq_n") == 1


def test_zeros_after_the_byte(chip):
    start(chip)
    buttons(chip, 0xFF)
    chip.run(SEEN)
    assert chip.spi([0, 0, 0]) == b"\xff\x00\x00"
