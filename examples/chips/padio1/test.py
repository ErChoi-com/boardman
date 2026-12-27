"""PADIO1 against the sentences of its chip.json. Every test gets a chip fresh out of its reset, and its name says which
sentence it is about (test_r1_...). check(own_chip={"path": ...}) runs them, and then plants faults in the chip to test the tests.

  chip.set("pin", 1), chip.get("pin"), chip.run(clocks), chip.ms(5)
  chip.read("servo_width", 2), chip.write("servo_width", 200, 2)       a register by its name, and which of several
  chip.events["buttons0_on"]                                           the number that the queue gives for it
"""
import random

PHASES = ((0, 0), (1, 0), (1, 1), (0, 1))       # an encoder's lines at its places, one step apart: A leads B on the way up
STEP = 120                                      # clocks: 100,000 steps a second
MS = 12000


def fetched(chip):
    """The names of all events that wait, the oldest first."""
    names = {n: name for name, n in chip.events.items()}
    out = []
    while n := chip.read("queue_next"):
        out.append(names[n])
    return out


def buttons(chip, pressed):
    chip.set("buttons", ~pressed & 0xFF)        # to ground


def turn(chip, side, start, steps, clocks=STEP):
    way = 1 if steps > 0 else -1
    for i in range(1, abs(steps) + 1):
        a, b = PHASES[(start + way * i) % 4]
        chip.set(f"{side}_a", a)
        chip.set(f"{side}_b", b)
        chip.run(clocks)


def pulses(chip, clocks):
    """[(when, servo, level)] of what the servos' pins did in so many clocks."""
    was, t, out = chip.get("servo"), 0, []
    while t < clocks:
        t += chip.run_until_change(clocks - t)
        now = chip.get("servo")
        out += [(t, i, now >> i & 1) for i in range(4) if (now ^ was) >> i & 1]
        was = now
    return out


def rest(chip):
    """All buttons up, both encoders at place 0."""
    buttons(chip, 0)
    for side in ("left", "right"):
        turn(chip, side, 1, -1)
    chip.run(1000)


# ---- the registers

def test_r9_the_chip_and_its_settings_wake_up_as_said(chip):
    assert chip.spi([0x80, 0])[1] == chip.number
    assert chip.read("servo_on") == 0 and [chip.read("servo_width", i) for i in range(4)] == [125] * 4
    chip.set("rst_n", 1)
    chip.spi([0x89, 0, 0])                      # reading changes nothing
    assert chip.read("servo_on") == 0


def test_r9_settings_keep_what_is_written(chip):
    rng = random.Random(9)
    for _ in range(6):
        widths, on = [rng.randrange(256) for _ in range(4)], rng.randrange(16)
        for i in rng.sample(range(4), 4):
            chip.write("servo_width", widths[i], i)
        chip.write("servo_on", on)
        assert ([chip.read("servo_width", i) for i in range(4)], chip.read("servo_on")) == (widths, on)
    at = chip.registers["servo_on"]["address"]
    chip.spi([at, 0b0101, 1, 2, 3, 4])          # all in one transfer
    assert list(chip.spi([0x80 | at, 0, 0, 0, 0, 0])[1:]) == [0b0101, 1, 2, 3, 4]


def test_r9_each_setting_has_its_own_place(chip):
    rng, has = random.Random(4), {("servo_on", 0): 0, **{("servo_width", i): 125 for i in range(4)}}
    for _ in range(40):
        name, i = rng.choice(list(has))
        has[name, i] = rng.randrange(1 << chip.registers[name]["bits"])
        chip.write(name, has[name, i], i)
        assert {k: chip.read(*k) for k in has} == has


def test_r9_what_can_only_be_read_stays(chip):
    rest(chip)
    settings = {r["address"] + i for r in chip.registers.values() if r["write"] for i in range(r["count"])}
    for at in range(128):
        if at not in settings:
            chip.spi([at, 0xFF])
    assert chip.read("servo_on") == 0 and [chip.read("servo_width", i) for i in range(4)] == [125] * 4
    assert [chip.read(n) for n in ("buttons_state", "left_position", "right_position", "queue_next", "queue_lost")] == [0] * 5
    assert not any(chip.spi([0x80 | 16, *[0] * 100])[1:]), "there is nothing beyond the last register"


def test_r9_a_value_of_two_bytes_is_of_one_moment(chip):
    rest(chip)
    turn(chip, "left", 0, 255)
    turn(chip, "right", 0, 511)
    for side, at in (("left", 255), ("right", 511)):
        chip.select(True)
        chip.spi_byte(0x80 | chip.registers[f"{side}_position"]["address"])
        low = chip.spi_byte(0)
        turn(chip, side, at, 1)                 # the low byte runs over between the two
        high = chip.spi_byte(0)
        chip.select(False)
        assert high << 8 | low == at and chip.read(f"{side}_position") == at + 1


def _waiting(chip):
    """Something waits in each register that reading clears (too fast on both sides, 17 events and one lost), and the settings are not 0."""
    rest(chip)
    chip.write("servo_on", 0xF)
    for i in range(4):
        chip.write("servo_width", 255, i)
    turn(chip, "left", 0, 4 * 18)
    for side in ("left", "right"):
        a, b = chip.get(f"{side}_a"), chip.get(f"{side}_b")
        chip.set(f"{side}_a", 1 - a)
        chip.set(f"{side}_b", 1 - b)
    chip.run(STEP)


CLEARS = ("left_missed", "right_missed", "guard_was_silent", "queue_next", "queue_lost")


def test_r3_r7_r8_only_its_own_address_clears(chip):
    _waiting(chip)
    own = {chip.registers[n]["address"] for n in CLEARS}
    for at in range(128):
        if at not in own:
            assert at < 16 or not chip.spi([0x80 | at, 0])[1], "there is nothing beyond the last register"
            chip.spi([0x80 | at, 0])
        chip.spi([at])                          # a write that ends before its byte
    assert all(chip.read(n) for n in CLEARS)
    assert fetched(chip) == ["left_up"] * 16
    assert not any(chip.read(n) for n in CLEARS)


def test_r3_r7_r8_what_comes_during_the_reading_is_told_next(chip):
    """The chip has loaded a 0 to send, and then it happens: the reader saw 0, so nothing may be cleared."""
    rest(chip)
    chip.read("guard_was_silent")
    for name in CLEARS:
        if name == "guard_was_silent":
            continue                            # it takes 500 ms: test_r6_a_silence_is_told_afterwards
        if name == "queue_lost":
            turn(chip, "left", 0, 4 * 17)
        chip.select(True)
        chip.spi_byte(0x80 | chip.registers[name]["address"])
        chip.run(10)
        if name.endswith("missed"):
            side = name.split("_")[0]
            chip.set(f"{side}_a", 1)
            chip.set(f"{side}_b", 1)
            chip.run(STEP)
        else:
            turn(chip, "left", 0, 4)
            chip.run(STEP)
        saw = chip.spi_byte(0)
        chip.select(False)
        assert saw == 0 and chip.read(name), name
        if name.endswith("missed"):             # back to where it was
            chip.set(f"{side}_a", 0)
            chip.set(f"{side}_b", 0)
            chip.run(STEP)
            chip.read(name)


# ---- the buttons

def test_r1_after_8_ms_and_not_after_6(chip):
    rest(chip)
    chip.ms(9)
    for level, was in ((0xFF, 0), (0, 0xFF)):
        for _ in range(3):
            buttons(chip, level)
            chip.run(6 * MS - 200)
            assert chip.read("buttons_state") == was
            buttons(chip, was)
            chip.run(3 * MS)
            assert chip.read("buttons_state") == was
        buttons(chip, level)
        chip.run(8 * MS + 10)
        assert chip.read("buttons_state") == level


def test_r1_r2_each_button_by_its_own_number(chip):
    rest(chip)
    chip.ms(9)
    assert fetched(chip) == []
    for i in range(8):
        buttons(chip, 1 << i)
        chip.ms(9)
        assert chip.read("buttons_state") == 1 << i and fetched(chip) == [f"buttons{i}_on"]
        buttons(chip, 0)
        chip.ms(9)
        assert chip.read("buttons_state") == 0 and fetched(chip) == [f"buttons{i}_off"]


def test_r2_a_bouncing_button_is_one_press(chip):
    rng = random.Random(2)
    rest(chip)
    chip.ms(9)
    for level, tells in ((0x24, ["buttons2_on", "buttons5_on"]), (0, ["buttons2_off", "buttons5_off"])):
        for _ in range(40):
            buttons(chip, rng.choice((0, 0x24)))
            chip.run(rng.randrange(50, 6000))
        buttons(chip, level)
        chip.ms(20)
        assert fetched(chip) == tells


# ---- the encoders

def test_r3_both_ways_at_full_speed(chip):
    rest(chip)
    turn(chip, "left", 0, 300)
    turn(chip, "right", 0, -300)
    chip.run(STEP)
    assert (chip.read("left_position"), chip.read("right_position")) == (300, -300)
    turn(chip, "left", 300, -700)
    turn(chip, "right", -300, 900)
    chip.run(STEP)
    assert (chip.read("left_position"), chip.read("right_position")) == (-400, 600)
    assert not chip.read("left_missed") and not chip.read("right_missed")


def test_r3_both_at_once(chip):
    rest(chip)
    rng, at = random.Random(3), {"left": 0, "right": 0}
    for _ in range(300):
        for side in at:
            step = rng.choice((-1, 0, 1))
            at[side] += step
            turn(chip, side, at[side] - step, step or 0, 1)
        chip.run(STEP)
    assert {side: chip.read(f"{side}_position") for side in at} == at


def test_r3_what_was_too_fast_is_told_until_it_is_read(chip):
    rest(chip)
    for side, other in (("left", "right"), ("right", "left")):
        chip.set(f"{side}_a", 1)
        chip.set(f"{side}_b", 1)                # two steps at once: which way?
        chip.run(STEP)
        assert not chip.read(f"{other}_missed")
        chip.spi([0x80 | chip.registers[f"{side}_missed"]["address"] - 1, 0])     # it is loaded in advance here, and not read
        assert chip.read(f"{side}_missed") and not chip.read(f"{side}_missed")


def test_r4_one_event_for_each_click(chip):
    rest(chip)
    chip.ms(9)
    for side in ("left", "right"):
        turn(chip, side, 0, 12)
        chip.run(STEP)
        assert fetched(chip) == [f"{side}_up"] * 3
        turn(chip, side, 12, -8)
        chip.run(STEP)
        assert fetched(chip) == [f"{side}_down"] * 2
        turn(chip, side, 4, 3)
        turn(chip, side, 7, -3)
        assert fetched(chip) == []


# ---- the servos

def frame(chip):
    """{servo: how long its pulse is, in us}, of the next frame, and the frame's length."""
    while chip.get("servo"):
        chip.run_until_change(20 * MS)
    chip.run_until_change(25 * MS)
    began = chip.get("servo")
    ends = {i: t for t, i, v in pulses(chip, 19 * MS) if not v}
    assert began and all(began >> i & 1 for i in ends)
    left = chip.run_until_change(2 * MS)
    return {i: round(t / 12, 1) for i, t in ends.items()}, (19 * MS + left) / MS


def test_r5_each_servo_has_its_own_width(chip):
    for on, widths in ((0xF, [0, 85, 170, 255]), (0b0110, [250, 2, 1, 4]), (0b1001, [9, 0, 0, 16])):
        for i, w in enumerate(widths):
            chip.write("servo_width", w, i)
        chip.write("servo_on", on)
        chip.ms(20)
        assert frame(chip) == ({i: 500 + 8 * w for i, w in enumerate(widths) if on >> i & 1}, 20.0)


def test_r5_off_means_no_pulse(chip):
    chip.read("servo_on")                       # the microcontroller is there
    assert pulses(chip, 45 * MS) == []


def test_r6_silent_until_the_first_word(chip):
    assert pulses(chip, 45 * MS) == []
    chip.write("servo_on", 0b0100)
    assert {i for _, i, _ in pulses(chip, 25 * MS)} == {2}


def test_r6_servos_stop_with_the_microcontroller(chip):
    chip.write("servo_on", 0xF)
    did = pulses(chip, 600 * MS)
    last = max(t for t, _, _ in did) / MS
    assert 480 < last < 502, last
    chip.select(True)                           # no byte, so no word
    chip.select(False)
    assert pulses(chip, 45 * MS) == []
    chip.read("buttons_state")
    assert len(pulses(chip, 21 * MS)) >= 8


def test_r6_a_silence_is_told_afterwards(chip):
    """So the firmware knows that the chip woke up anew, or let go of the servos."""
    assert chip.read("guard_was_silent") and not chip.read("guard_was_silent")
    chip.select(True)                           # the silence comes in the middle of reading it: 0 is sent, so it is told the next time
    chip.spi_byte(0x80 | chip.registers["guard_was_silent"]["address"])
    chip.ms(501)
    assert chip.spi_byte(0) == 0
    chip.select(False)
    assert chip.read("guard_was_silent") and not chip.read("guard_was_silent")


# ---- the queue

def test_r7_in_the_order_they_happened(chip):
    rest(chip)
    chip.ms(9)
    assert chip.get("queue_irq_n") == 1
    turn(chip, "right", 0, 4)
    chip.run(200)
    assert chip.get("queue_irq_n") == 0
    turn(chip, "left", 0, -4)
    chip.run(200)
    buttons(chip, 0x81)
    chip.ms(9)
    turn(chip, "right", 4, 4)
    chip.run(200)
    waits = ["right_up", "left_down", "buttons0_on", "buttons7_on", "right_up"]
    assert chip.get("queue_irq_n") == 0
    names = {n: name for name, n in chip.events.items()}
    for i, name in enumerate(waits):
        assert names[chip.read("queue_next")] == name
        assert chip.get("queue_irq_n") == (i == len(waits) - 1)
    assert chip.read("queue_next") == 0


def test_r7_all_buttons_at_once(chip):
    rest(chip)
    chip.ms(9)
    buttons(chip, 0xFF)
    chip.ms(9)
    buttons(chip, 0)
    chip.ms(9)
    assert fetched(chip) == [f"buttons{i}_{way}" for way in ("on", "off") for i in range(8)]
    assert chip.read("queue_lost") == 0


def test_r8_what_has_no_place_is_told_once(chip):
    rest(chip)
    chip.ms(9)
    turn(chip, "left", 0, 4 * 17)               # one more may wait outside the queue
    chip.run(STEP)
    assert not chip.read("queue_lost")
    turn(chip, "left", 0, 4)
    chip.run(STEP)
    chip.spi([0x80 | chip.registers["queue_next"]["address"] - 1, 0, 0])
    assert chip.read("queue_lost") and not chip.read("queue_lost")
    assert fetched(chip) == ["left_up"] * 16        # one of the 17 went with the transfer above


def test_r7_r8_the_order_holds_when_it_was_full(chip):
    """A button is let go and pressed again while 16 events wait: the press has no place, and it must not come out as the older of the two."""
    rest(chip)
    buttons(chip, 1)
    chip.ms(9)
    assert fetched(chip) == ["buttons0_on"]
    turn(chip, "left", 0, 4 * 16)
    for pressed in (0, 1):
        buttons(chip, pressed)
        chip.ms(9)
    assert chip.read("queue_lost") == 1 and chip.read("buttons_state") == 1
    assert fetched(chip) == ["left_up"] * 16 + ["buttons0_off"]
