"""host_spi: the other side of its bus is played here, a memory of 128 bytes that answers in the same clock."""
import random


class Bus:
    """The rest of the chip: gives the value of the address asked for, and keeps what was written, taken and heard."""

    def __init__(self, chip, memory):
        self.chip, self.memory, self.wrote, self.took, self.heard, self.at = chip, memory, [], [], 0, None
        self.serve()

    def serve(self):
        at = self.chip.get("address")
        if at != self.at:
            self.at = at
            self.chip.set("value", self.memory[at])

    def run(self, clocks):
        for _ in range(clocks):
            if self.chip.get("write"):
                self.wrote.append((self.chip.get("address"), self.chip.get("data")))
            if self.chip.get("taken"):
                self.took.append((self.chip.get("taken_address"), self.chip.get("sent")))
            self.heard += self.chip.get("active")
            self.chip.run(1)
            self.serve()

    def bits(self, value, n=8, half=4):
        got = 0
        for i in range(n - 1, -1, -1):
            self.chip.set("mosi", value >> i & 1)
            self.run(half)
            got = got << 1 | self.chip.get("miso")
            self.chip.set("sck", 1)
            self.run(half)
            self.chip.set("sck", 0)
        return got

    def transfer(self, data, half=4):
        self.chip.set("cs_n", 0)
        self.run(half)
        got = [self.bits(b, half=half) for b in data]
        self.run(half)
        self.chip.set("cs_n", 1)
        self.run(half)
        return got


def bus(chip, seed=1):
    rng = random.Random(seed)
    return Bus(chip, [rng.randrange(256) for _ in range(128)])


def test_r1_reads_from_the_address_on(chip):
    b = bus(chip)
    for at in (0, 1, 2, 4, 8, 16, 32, 64, 85, 124):
        got = b.transfer([0x80 | at, 0, 0xFF, 0x5A])
        assert got == [0, *b.memory[at:at + 3]], at
    assert b.transfer([0x80 | 126, 0, 0, 0])[1:] == [b.memory[126], b.memory[127], b.memory[0]]
    assert b.wrote == []


def test_r1_at_other_speeds(chip):
    b = bus(chip, 2)
    for half in (4, 5, 7, 20):
        assert b.transfer([0x80 | 40, 0, 0], half)[1:] == b.memory[40:42], half


def test_r2_writes_from_the_address_on(chip):
    b = bus(chip, 3)
    rng = random.Random(3)
    for at in (0, 1, 2, 4, 8, 16, 32, 64, 42, 125):
        b.wrote, data = [], [rng.randrange(256) for _ in range(3)]
        b.transfer([at, *data])
        assert b.wrote == [((at + i) % 128, d) for i, d in enumerate(data)]
    assert b.took == []


def test_r3_only_what_is_sent_is_taken(chip):
    """Three bytes are asked for: the fourth is loaded in advance and never sent."""
    b = bus(chip, 4)
    for at in (0, 5, 42, 85, 120):
        b.took = []
        b.transfer([0x80 | at, 0, 0, 0])
        assert b.took == [(a, b.memory[a]) for a in range(at, at + 3)]
    b.took = []
    b.transfer([0x80 | 9])
    assert b.took == []


def test_r4_nothing_while_cs_is_high(chip):
    b = bus(chip, 5)
    b.bits(0x05)
    b.bits(0xFF)
    assert (b.wrote, b.took, b.heard, chip.get("miso")) == ([], [], 0, 0)
    assert b.transfer([0x80 | 3, 0])[1] == b.memory[3]


def test_r4_a_broken_off_byte_is_forgotten(chip):
    b = bus(chip, 6)
    for n in range(1, 8):
        for begin in ([], [0x11], [0x80 | 0x11]):       # in the address, in a byte written, in a byte read
            b.wrote = []
            chip.set("cs_n", 0)
            b.run(4)
            for v in begin:
                b.bits(v)
            b.bits(0x7F, n)
            chip.set("cs_n", 1)
            b.run(4)
            assert b.wrote == [] and chip.get("miso") == 0
            assert b.transfer([0x80 | n, 0])[1] == b.memory[n]
            b.transfer([n, 0xC3])
            assert b.wrote == [(n, 0xC3)]


def test_every_whole_byte_is_heard_once(chip):
    b = bus(chip, 7)
    b.transfer([0x80, 0, 0])
    b.transfer([1, 2])
    assert b.heard == 5
