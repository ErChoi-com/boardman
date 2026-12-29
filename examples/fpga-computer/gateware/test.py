"""The FPGA computer's first design against README.md. Run by check(own_chip={"path": ...}); each test gets a chip fresh from power-on.

The SDRAM here is a model that keeps the data sheet's rules (Micron MT48LC16M16A2, the slowest grade, from memory: see README.md) and
fails the test that breaks one. chip.run(1) ends just after the clock's falling edge, which is where SD_CLK rises."""
import math

NS = 40                                                     # a clock
T = {"RCD": 20, "RP": 20, "RC": 66, "RFC": 66, "RAS": 44, "WR": 15}         # ns
T = {k: math.ceil(ns / NS) for k, ns in T.items()} | {"MRD": 2}             # clocks
START = 100_000 // NS                                       # from the first clock to the first command
REFRESH = 64_000_000 // 8192 // NS                          # one refresh in so many clocks
COMMANDS = {0b0000: "MODE", 0b0001: "REFRESH", 0b0010: "PRECHARGE", 0b0011: "ACTIVE", 0b0100: "WRITE", 0b0101: "READ", 0b0111: "NOP"}
WORDS = 1024
READ, WRITE = 0xA1, 0xA0
ID, VERSION, STATUS, BAD, COLOUR, LED = 0, 1, 2, 3, 5, 6
BIT = 25_000_000 // 115_200
WIDTH, HEIGHT, CLOCKS, LINES = 640, 480, 800, 525


def bus(chip, name, bits):
    return sum(chip.get(f"{name}{i}") << i for i in range(bits))


class Sdram:
    """broken: what is wrong with it, a function of the word read. deaf: an address line that doesn't arrive."""

    def __init__(self, chip, broken=lambda word: word, deaf=None):
        self.chip, self.broken, self.deaf = chip, broken, deaf
        self.now, self.log, self.memory = 0, [], {}         # log: (clock, command, A)
        self.open, self.free, self.active = {}, [0] * 4, [-99] * 4      # by bank: its row, when it can be opened again, when it was last
        self.due = self.wrong = None                        # the word to send at the next clock, and what is there a clock too late

    def run(self, clocks):
        for _ in range(clocks):
            self.chip.run(1)
            self.clock()

    def drive(self, word):
        assert not any(self.chip.drives(f"SD_DQ{i}") for i in range(16)), "both drive the data lines"
        for i in range(16):
            self.chip.set(f"SD_DQ{i}", word >> i & 1)

    def clock(self):
        chip, self.now = self.chip, self.now + 1
        if self.due is not None:                            # CAS latency 2: on the lines from the clock after READ until the one after that
            word, self.due = self.due, None
            self.drive(word)
            self.wrong = word ^ 0xFFFF
        elif self.wrong is not None:
            self.drive(self.wrong)
            self.wrong = None
        does = 8 * chip.get("SD_CS") + 4 * chip.get("SD_RAS") + 2 * chip.get("SD_CAS") + chip.get("SD_WE")
        if does == 0b0111 or does & 8:
            return
        command, a, bank = COMMANDS[does], bus(chip, "SD_A", 13), bus(chip, "SD_BA", 2)
        assert chip.get("SD_CKE"), f"{command} without CKE"
        self.log.append((self.now, command, a))
        if self.deaf is not None:
            a &= ~(1 << self.deaf)
        if command in ("MODE", "REFRESH", "PRECHARGE"):
            if command != "PRECHARGE":
                assert not self.open and self.now >= max(self.free), f"{command} at {self.now}, too early"
            self.free = [self.now + T[{"MODE": "MRD", "REFRESH": "RFC", "PRECHARGE": "RP"}[command]]] * 4
        elif command == "ACTIVE":
            assert bank not in self.open and self.now >= self.free[bank], f"ACTIVE at {self.now}, too early"
            self.open[bank], self.active[bank] = a, self.now
        else:
            assert self.now - self.active[bank] >= T["RCD"], "tRCD"
            assert a >> 10 & 1 and not chip.get("SD_DQML") and not chip.get("SD_DQMH")
            at = bank, self.open.pop(bank), a & 0x1FF
            if command == "WRITE":
                assert all(chip.drives(f"SD_DQ{i}") for i in range(16)), "WRITE without data"
                self.memory[at] = bus(chip, "SD_DQ", 16)
            else:
                self.due = self.broken(self.memory[at])
            closes = max(self.now + (T["WR"] if command == "WRITE" else 2), self.active[bank] + T["RAS"])
            self.free[bank] = max(closes + T["RP"], self.active[bank] + T["RC"])


def finish(memory):
    """Runs until the memory test ends."""
    while not memory.chip.get("FPGA_IRQ"):
        assert memory.now < 25_000, "the memory test does not end"
        memory.run(1)


def read(chip, number, n=1):
    return list(chip.spi([READ, number] + [0] * n)[2:])


def line(chip):
    """The next line on UART_TX."""
    out, waited = b"", 0
    while not out.endswith(b"\n"):
        while chip.get("UART_TX"):
            assert (waited := waited + 1) < 10 * BIT, f"nothing more on UART_TX after {out}"
            chip.run(1)
        chip.run(BIT + BIT // 2)
        value = 0
        for i in range(8):
            value |= chip.get("UART_TX") << i
            chip.run(BIT)
        assert chip.get("UART_TX") == 1, "no stop bit"
        out += bytes([value])
    return out.decode()


# ---- SDRAM
def test_the_sdram_is_started_in_order_and_passes(chip):
    memory = Sdram(chip)
    finish(memory)
    names = [c for _, c, _ in memory.log]
    assert names[:10] == ["PRECHARGE"] + ["REFRESH"] * 8 + ["MODE"] and "MODE" not in names[10:]
    assert memory.log[0][0] >= START and memory.log[0][2] >> 10 & 1, "too early, or not all banks"
    assert memory.log[9][2] == 0x020, "CAS latency 2, one word"
    assert (names.count("WRITE"), names.count("READ")) == (WORDS + 14, WORDS + 14)
    seen = {bank << 22 | row << 9 | column for bank, row, column in memory.memory}
    assert seen == {*range(WORDS), *(1 << i for i in range(10, 24))}
    assert read(chip, STATUS, 3) == [3, 0, 0] and (chip.get("LED0"), chip.get("LED1")) == (1, 0)


def test_the_sdram_is_refreshed_in_time(chip):
    memory = Sdram(chip)
    finish(memory)                                          # while it is used
    memory.run(20 * REFRESH)                                # and when nothing uses it
    at = [n for n, c, _ in memory.log if c == "REFRESH"][7:]
    assert len(at) > 60 and max(b - a for a, b in zip(at, at[1:])) <= REFRESH
    assert memory.now - at[-1] <= REFRESH


def test_a_bad_data_line_fails(chip):
    finish(Sdram(chip, broken=lambda word: word | 1 << 11))
    assert line(chip) == "RAM bad\r\n"
    assert read(chip, STATUS, 3) == [1, 0, 1 << 3] and (chip.get("LED0"), chip.get("LED1")) == (0, 1)


def test_one_wrong_bit_in_one_word_fails(chip):
    left = [1]
    finish(Sdram(chip, broken=lambda word: word ^ (left.pop() if left and word == 0x5AA5 ^ 0x155 else 0)))
    assert read(chip, STATUS, 3) == [1, 1, 0] and not left


def test_an_address_line_that_does_not_arrive_fails(chip):
    finish(Sdram(chip, deaf=12))
    assert read(chip, STATUS)[0] == 1


def test_no_sdram_fails(chip):
    chip.run(30_000)
    assert chip.get("FPGA_IRQ") and read(chip, STATUS)[0] == 1


def test_sd_clk_rises_in_the_middle_of_a_clock(chip):
    chip.run(3)
    for _ in range(4):
        for level in (1, 0):
            before = [chip.get(p) for p in ("SD_CS", "SD_RAS", "SD_CAS", "SD_WE", "SD_CKE", "SD_A10")]
            chip.set("CLK25", level)
            assert chip.get("SD_CLK") == 1 - level
        assert before == [chip.get(p) for p in ("SD_CS", "SD_RAS", "SD_CAS", "SD_WE", "SD_CKE", "SD_A10")]


# ---- the picture
def to_a_picture(chip):
    """Runs to just before a picture's first dot."""
    while chip.get("DVI_VS"):
        chip.run(CLOCKS)
    while not chip.get("DVI_VS"):
        chip.run(1)
    while not chip.get("DVI_DE"):
        chip.run(1)


def dots(chip, n):
    """The next n dots as the TFP410 takes them: the lower half of each, G3-0 and B7-0, at DVI_CLK's rising edge, R7-0 and G7-4 at the falling."""
    out = []
    for _ in range(n):
        half = []
        for level in (1, 0):
            chip.set("CLK25", level)
            assert chip.get("DVI_CLK") == level
            half.append(bus(chip, "DVI_D", 12))
        assert chip.get("DVI_DE") == 1
        low, high = half
        out.append((high >> 4, (high & 15) << 4 | low >> 8, low & 255))
    return out


def test_video_timing(chip):
    """One whole picture and its edges, against VESA's 640 x 480 at 60 Hz: both syncs low; front porch, sync, back porch 16, 96, 48 dots and 10, 2, 33 lines."""
    de, hs, vs = (chip.built.number(p) for p in ("DVI_DE", "DVI_HS", "DVI_VS"))
    get, handle = chip._lib.chip_get, chip._h
    chip.run(3)
    levels = []
    for _ in range(2 * CLOCKS * LINES):
        chip.run(1)
        levels.append(get(handle, de) | get(handle, hs) << 1 | get(handle, vs) << 2)

    def changes(bit):
        return [(n, levels[n] >> bit & 1) for n in range(1, len(levels)) if (levels[n] ^ levels[n - 1]) >> bit & 1]
    falls = [n for n, up in changes(1) if not up]
    rises = [n for n, up in changes(1) if up]
    assert {b - a for a, b in zip(falls, falls[1:])} == {CLOCKS} and {b - a for a, b in zip(falls, [r for r in rises if r > falls[0]])} == {96}
    down, up = [n for n, up in changes(2) if not up], [n for n, up in changes(2) if up]
    assert down[1] - down[0] == CLOCKS * LINES and up[0] - down[0] == 2 * CLOCKS and down[0] in falls
    picture = levels[down[0]:down[1]]
    assert sum(v & 1 for v in picture) == WIDTH * HEIGHT and picture[0] & 2 == 0
    starts = [n for n, up in changes(0) if up and down[0] < n < down[1]]
    ends = [n for n, up in changes(0) if not up and down[0] < n < down[1]]
    assert len(starts) == HEIGHT and {e - s for s, e in zip(starts, ends)} == {WIDTH}
    assert {s % CLOCKS for s in starts} == {(falls[0] + 96 + 48) % CLOCKS}              # back porch
    assert starts[0] - up[0] == 33 * CLOCKS - 656 + 800 and down[1] - ends[-1] == 16 + 10 * CLOCKS


def test_the_picture_reaches_the_tfp410s_pins(chip):
    chip.spi([WRITE, COLOUR, 0b101_110_01])
    box = (0b10110110, 0b11011011, 0b01010101)
    left = None
    for _ in range(2):
        to_a_picture(chip)
        bars = [(255 * (1 - (i >> 1 & 1)), 255 * (1 - (i >> 2 & 1)), 255 * (1 - (i & 1))) for i in range(8)]
        chip.run(CLOCKS - 1)                                # the first dot of line 1 is next
        first = dots(chip, WIDTH)
        assert first == [bars[x // 80] for x in range(WIDTH)]
        chip.run(CLOCKS - WIDTH + CLOCKS * 148)
        middle = dots(chip, WIDTH)
        at = middle.index(box)
        assert middle[at:at + 64] == [box] * 64 and middle[:at] + middle[at + 64:] == first[:at] + first[at + 64:]
        assert left is None or at == left + 1, "the box doesn't move"
        left = at
        chip.run(CLOCKS - WIDTH + CLOCKS * 249)
        assert dots(chip, WIDTH) == [(x & 255, x >> 2 & 255, 255 - (x & 255)) for x in range(WIDTH)]
        chip.run(CLOCKS - WIDTH + CLOCKS * 49)
        assert set(dots(chip, WIDTH)) == {(255, 0, 0)}, "no SDRAM here, so the strip is red"


# ---- the microcontroller's side
def test_registers(chip):
    assert read(chip, ID, 2) == [0xFC, 0x01] and read(chip, STATUS)[0] == 0
    chip.spi([WRITE, COLOUR, 0x5A, 0x85])
    assert read(chip, COLOUR, 3) == [0x5A, 0x85, 0] and [chip.get(f"LED{i}") for i in range(3)] == [1, 0, 1]
    chip.spi([WRITE, ID, 0, 0, 0])
    assert read(chip, ID, 2) == [0xFC, 0x01]
    chip.spi([WRITE, LED, 0x82])
    assert [chip.get(f"LED{i}") for i in range(3)] == [0, 1, 0]


def test_spi_at_three_megahertz(chip):
    """SCK high and low for 4 clocks: 3.1 MHz."""
    for value in (0x35, 0xCA):
        chip.spi([WRITE, COLOUR, value])
        chip.set("CFG_SS", 0)
        chip.run(4)
        got = 0
        for bit in f"{READ:08b}{COLOUR:08b}{0:08b}":
            chip.set("CFG_MOSI", int(bit))
            chip.run(4)
            got = got << 1 | chip.get("CFG_MISO")
            chip.set("CFG_SCK", 1)
            chip.run(4)
            chip.set("CFG_SCK", 0)
        chip.run(4)
        chip.set("CFG_SS", 1)
        chip.run(4)
        assert got & 255 == value


def test_miso_is_let_go_for_the_flash(chip):
    """The flash has the same chip select: this must not answer its commands, nor drive MISO unless it answers its own."""
    assert not chip.drives("CFG_MISO")
    for first in [n for n in range(256) if n != READ]:
        chip.select(True)
        chip.spi_byte(first)
        for _ in range(2):
            chip.spi_byte(READ)
            assert not chip.drives("CFG_MISO"), hex(first)
        chip.select(False)
    chip.select(True)
    for b in (READ, ID, 0):
        chip.spi_byte(b)
    assert chip.drives("CFG_MISO")
    chip.set("CFG_SS", 1)
    assert not chip.drives("CFG_MISO")


def test_the_line_on_the_uart(chip):
    memory = Sdram(chip)
    while not chip.get("FPGA_IRQ"):
        assert chip.get("UART_TX") == 1
        memory.run(1)
    assert line(chip) == "RAM ok \r\n"


def test_what_is_not_used_does_no_harm(chip):
    for _ in range(3):
        assert chip.get("ULPI_STP") == 1
        assert [chip.get(p) for p in ("I2S_BCK", "I2S_LRCK", "I2S_DIN", "CARD_CLK")] == [0] * 4
        chip.run(1000)
