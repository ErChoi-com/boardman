"""QDEC16 against README.md: every test gets a chip fresh out of its reset. Run by check(own_chip={"path": ...}).

The reference is the encoder itself: a position p has A and B at PHASES[p % 4], so the count must be the position moved to,
whatever the way there."""
import random

PHASES = ((0, 0), (1, 0), (1, 1), (0, 1))       # A leads B on the way up
ID, CTRL, FILTER, STATUS, COUNT = range(5)
READ, ENABLE, REVERSE = 0x80, 0x01, 0x02
MOVED, ERROR, WRAP = 1, 2, 4
IRQ = 4                                         # CTRL's bits from here say which flags interrupt
LATENCY = 5                                     # clocks from a pin to the count, with FILTER 0


def read(chip, register, n=1):
    return list(chip.spi([READ | register] + [0] * n)[1:])


def count(chip):
    low, high = read(chip, COUNT, 2)
    return low | high << 8


def go_to(chip, position, clocks=LATENCY):
    a, b = PHASES[position % 4]
    chip.set("a", a)
    chip.set("b", b)
    chip.run(clocks)


def test_registers_after_reset(chip):
    assert read(chip, ID, 7) == [0x51, 0, 0, 0, 0, 0, 0]
    assert chip.get("irq_n") == 1


def test_registers_keep_what_is_written(chip):
    chip.spi([CTRL, 0x73, 0xA5])                # two registers in one transfer
    assert read(chip, CTRL, 2) == [0x73, 0xA5]
    chip.spi([COUNT, 0x34, 0x12])
    assert count(chip) == 0x1234
    chip.spi([ID, 0xFF])
    assert read(chip, ID) == [0x51]


def test_counts_a_random_walk(chip):
    rng, position = random.Random(1), 0
    chip.spi([CTRL, ENABLE])
    for _ in range(3000):
        position += rng.choice((-1, 1))
        go_to(chip, position, rng.randint(1, 8))    # as fast as one step in each clock
        if rng.random() < 0.05:
            chip.run(LATENCY)
            assert count(chip) == position % 65536
    chip.run(LATENCY)
    assert count(chip) == position % 65536
    assert read(chip, STATUS)[0] & ERROR == 0


def test_reverse_and_disable(chip):
    chip.spi([CTRL, ENABLE | REVERSE])
    for p in range(1, 11):
        go_to(chip, p)
    assert count(chip) == 65536 - 10
    chip.spi([CTRL, 0])
    for p in range(9, -1, -1):
        go_to(chip, p)
    assert count(chip) == 65536 - 10


def test_wraps_and_says_so(chip):
    chip.spi([CTRL, ENABLE | WRAP << IRQ])
    chip.spi([COUNT, 0xFE, 0xFF])
    go_to(chip, 1)
    assert (count(chip), read(chip, STATUS)[0], chip.get("irq_n")) == (0xFFFF, MOVED, 1)
    go_to(chip, 2)
    assert (count(chip), read(chip, STATUS)[0], chip.get("irq_n")) == (0, MOVED | WRAP, 0)
    chip.spi([STATUS, WRAP])
    assert (read(chip, STATUS)[0], chip.get("irq_n")) == (MOVED, 1)
    go_to(chip, 1)
    assert (count(chip), read(chip, STATUS)[0]) == (0xFFFF, MOVED | WRAP)


def test_both_lines_at_once_is_an_error(chip):
    chip.spi([CTRL, ENABLE | ERROR << IRQ])
    go_to(chip, 2)
    assert (count(chip), read(chip, STATUS)[0], chip.get("irq_n")) == (0, ERROR, 0)


def test_the_filter_drops_what_is_too_short(chip):
    chip.spi([CTRL, ENABLE])
    chip.spi([FILTER, 11])
    chip.set("a", 1)
    chip.run(11)
    chip.set("a", 0)
    chip.run(40)
    assert (count(chip), read(chip, STATUS)[0]) == (0, 0), "11 clocks passed a filter of 12"
    chip.set("a", 1)
    chip.run(12)
    chip.set("a", 0)
    chip.run(40)
    assert (count(chip), read(chip, STATUS)[0]) == (0, MOVED), "12 clocks did not pass a filter of 12, up and down again"


def test_both_halves_of_the_count_are_of_one_moment(chip):
    """The count goes from 0x00FF to 0x0100 between the two bytes of a read."""
    chip.spi([CTRL, ENABLE])
    chip.spi([COUNT, 0xFF, 0x00])
    chip.select(True)
    chip.spi_byte(READ | COUNT)
    low = chip.spi_byte(0)
    go_to(chip, 1, 20)
    high = chip.spi_byte(0)
    chip.select(False)
    assert low | high << 8 == 0x00FF
    assert count(chip) == 0x0100


def test_the_high_byte_is_held_by_reading_the_low_one_only(chip):
    """The chip has the next register ready before it is asked for: with STATUS read alone, that is COUNT_L."""
    chip.spi([CTRL, ENABLE])
    chip.spi([COUNT, 0xFF, 0x00])
    low = read(chip, COUNT)[0]
    go_to(chip, 1)
    read(chip, STATUS)
    assert low | read(chip, COUNT + 1)[0] << 8 == 0x00FF


def test_a_step_in_the_clock_that_clears_its_flag_is_not_lost(chip):
    """MOVED is cleared 3 clocks after SCK's last rising edge, and a step sets it 4 clocks after the pin: one that comes a clock
    before the edge meets the clearing, and has to win."""
    chip.spi([CTRL, ENABLE])
    for after in range(-4, 5):
        position = count(chip) + 1
        go_to(chip, position)
        chip.select(True)
        chip.spi_byte(STATUS)
        for bit in range(7, 0, -1):
            chip.set("mosi", 0)
            chip.run(6)
            chip.set("sck", 1)
            chip.run(6)
            chip.set("sck", 0)
        chip.set("mosi", MOVED)
        chip.run(6)
        if after < 0:
            go_to(chip, position + 1, -after)
        chip.set("sck", 1)
        if after >= 0:
            chip.run(after)
            go_to(chip, position + 1, 0)
        chip.run(12)
        chip.set("sck", 0)
        chip.select(False)
        assert count(chip) == position + 1
        assert read(chip, STATUS)[0] == (MOVED if after >= -1 else 0), after
        chip.spi([STATUS, MOVED])
