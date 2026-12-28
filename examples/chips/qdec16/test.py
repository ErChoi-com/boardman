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


def test_every_register_has_its_own_address(chip):
    rng, has = random.Random(3), {CTRL: 0, FILTER: 0, COUNT: 0, COUNT + 1: 0}
    for at in (*range(16), 32, 33, 34, 36, 37, 64, 65, 66, 68, 69, *(rng.randrange(6) for _ in range(30))):
        value = rng.randrange(256)
        chip.spi([at, value])
        if at in has:
            has[at] = value & (0x73 if at == CTRL else 0xFF)
        if at == COUNT:                             # it counts once the high byte is there
            assert read(chip, CTRL, 2) == [has[CTRL], has[FILTER]]
            chip.spi([COUNT + 1, has[COUNT + 1]])
        assert read(chip, CTRL, 2) == [has[CTRL], has[FILTER]] and count(chip) == has[COUNT] | has[COUNT + 1] << 8, at
    assert [read(chip, at)[0] for at in (6, 7, 8, 16, 32, 33, 34, 64, 65, 66)] == [0] * 10


def test_an_address_it_does_not_have_reads_0_and_takes_nothing(chip):
    chip.spi([CTRL, ENABLE | 5 << IRQ])
    chip.spi([FILTER, 0xA5])
    chip.spi([COUNT, 0x34, 0x12])
    has = read(chip, 0, 6)
    assert has[1:3] == [ENABLE | 5 << IRQ, 0xA5] and has[4:] == [0x34, 0x12]
    for address in range(6, 128):
        chip.spi([address, 0xFF])
        assert read(chip, address) == [0], address
        if address % 16 == 15 or address & address - 1 == 0:
            assert read(chip, 0, 6) == has, address


def test_a_transfer_broken_off_changes_nothing(chip):
    chip.spi([CTRL, 0x52, 0xA5])
    for clocks in (*range(1, 8), *range(9, 16)):
        chip.select(True)
        for i in range(clocks):                     # CTRL, and then ones
            chip.set("mosi", i >= 8 or CTRL >> (7 - i) & 1)
            chip.run(6)
            chip.set("sck", 1)
            chip.run(6)
            chip.set("sck", 0)
        chip.select(False)
        assert chip.get("miso") == 0 and read(chip, ID, 3) == [0x51, 0x52, 0xA5], clocks


def test_each_flag_is_cleared_alone(chip):
    chip.spi([CTRL, ENABLE])
    chip.spi([COUNT, 0xFF, 0xFF])
    go_to(chip, 1)
    go_to(chip, 3)
    left = MOVED | ERROR | WRAP
    assert read(chip, STATUS)[0] == left
    for flag in (ERROR, MOVED, WRAP):
        chip.spi([STATUS, 0xF8])                    # nothing of theirs
        assert read(chip, STATUS)[0] == left
        chip.spi([CTRL, ENABLE | (left & ~flag) << IRQ])
        assert chip.get("irq_n") == (left == flag)
        chip.spi([CTRL, ENABLE | flag << IRQ])
        assert chip.get("irq_n") == 0
        chip.spi([STATUS, flag])
        left &= ~flag
        assert read(chip, STATUS)[0] == left and chip.get("irq_n") == 1


def test_a_wrap_needs_a_step_at_the_end(chip):
    chip.spi([CTRL, ENABLE])
    for start, way in ((0xFFFF, -1), (0, 1), *((0xFFFF ^ 1 << i, 1) for i in range(16)), *((1 << i, -1) for i in range(16))):
        position = count(chip)
        go_to(chip, start + 8)                      # the lines to where the count is put
        chip.run(LATENCY)
        chip.spi([COUNT, start & 0xFF, start >> 8])
        chip.spi([STATUS, 7])
        go_to(chip, start + 8 + way)
        chip.run(LATENCY)
        assert (count(chip), read(chip, STATUS)[0]) == (start + way, MOVED), (hex(start), position)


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


def test_the_filter_times_each_line_to_the_clock(chip):
    chip.spi([CTRL, ENABLE])
    chip.spi([COUNT, 100, 0])
    level = {"a": 0, "b": 0}
    for hold in (0, 1, 2, 5, 16, 63, 128, 254, 255):
        chip.spi([FILTER, hold])
        for line in "ab":
            for ok in (False, True, True):
                chip.spi([STATUS, 7])
                chip.set(line, 1 - level[line])
                chip.run(hold + ok)
                if not ok or hold:
                    chip.set(line, level[line])
                    chip.run(1)
                if ok and not hold:
                    level[line] ^= 1
                chip.run(hold + 10)
                assert read(chip, STATUS)[0] == (MOVED if ok else 0), (hold, line, ok)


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
