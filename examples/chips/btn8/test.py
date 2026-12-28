"""BTN8 against README.md: every test gets a chip fresh out of its reset. Run by check(own_chip={"path": ...})."""
import random

HOLD = 5000             # clocks a pin must be still
SEEN = HOLD + 5         # and the clocks to and from the flip-flops


def buttons(chip, pressed):
    chip.set("btn_n", ~pressed & 0xFF)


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


def test_a_press_counts_after_5_ms_to_the_clock(chip):
    start(chip)
    for pressed in (0x5A, 0xA5, 0):
        buttons(chip, pressed)
        chip.run(HOLD + 3)                          # three flip-flops and a clock to say so
        assert chip.get("irq_n") == 1
        chip.run(1)
        assert chip.get("irq_n") == 0
        chip.run(3 * HOLD)                          # and stays as it is
        assert read(chip) == pressed and chip.get("irq_n") == 1


def test_other_chips_on_the_bus_do_not_matter(chip):
    start(chip)
    buttons(chip, 0xC3)
    chip.run(SEEN)
    chip.spi_byte(0xFF)                             # not selected
    assert chip.get("irq_n") == 0
    assert chip.spi([0, 0]) == b"\xc3\x00"
    assert read(chip) == 0xC3
    rests = chip.get("miso")
    assert rests == 1                               # the byte's last bit, and it stays there while others talk
    chip.spi_byte(0xFF)
    assert chip.get("miso") == rests


def test_bounce_is_not_a_press(chip):
    start(chip)
    rng = random.Random(2)
    for bounce in range(48):
        buttons(chip, (bounce + 1) % 2 << bounce // 2 % 8)
        chip.run(rng.randint(HOLD // 2, HOLD - 200))        # reading takes some too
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


def test_a_press_that_counts_as_the_read_begins_is_not_lost(chip):
    """At every clock around it: either the byte has the press, or the interrupt stays for the next."""
    start(chip)
    pressed, seen = 0, set()
    for early in range(-4, 8):
        pressed ^= 1
        buttons(chip, pressed)
        chip.run(HOLD + early)
        got, waiting = read(chip), chip.get("irq_n") == 0
        assert (got == pressed) != waiting, early
        seen.add(waiting)
        chip.run(SEEN)
        assert read(chip) == pressed
    assert seen == {True, False}


def test_sck_may_follow_cs_at_once(chip):
    start(chip)
    buttons(chip, 0xA6)
    chip.run(SEEN)
    chip.set("cs_n", 0)
    assert chip.spi_byte(0) == 0xA6
