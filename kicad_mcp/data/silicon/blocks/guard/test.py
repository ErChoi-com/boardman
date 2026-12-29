"""guard with the settings its Verilog starts with: 5 kHz and 7 ms, so 35 clocks."""

WHOLE = 35                  # clocks, and one more to say so


def word(chip):
    chip.set("alive", 1)
    chip.run(1)
    chip.set("alive", 0)


def silent_after(chip):
    n = 0
    while not chip.get("silent"):
        chip.run(1)
        n += 1
        assert n < 10 * WHOLE, "never"
    return n


def test_r1_silent_after_its_time(chip):
    for wait in (0, 7, 50, 111):
        chip.run(wait)
        word(chip)
        assert silent_after(chip) == WHOLE + 1


def test_r1_it_stays_silent(chip):
    word(chip)
    silent_after(chip)
    for _ in range(3 * WHOLE):
        chip.run(1)
        assert chip.get("silent")


def test_r2_silent_until_the_first_word(chip):
    for _ in range(2 * WHOLE):
        assert chip.get("silent")
        chip.run(1)
    word(chip)
    assert not chip.get("silent")


def test_r2_silent_in_reset(chip):
    word(chip)
    chip.set("rst_n", 0)
    assert chip.get("silent")
    chip.run(3)
    chip.set("rst_n", 1)
    chip.run(1)
    assert chip.get("silent")


def test_r3_each_word_starts_the_time_anew(chip):
    word(chip)
    for wait in (WHOLE, 1, 25, WHOLE, 13, 30):
        for _ in range(wait):
            chip.run(1)
            assert not chip.get("silent")
        word(chip)
    assert silent_after(chip) == WHOLE + 1


def cleared(chip):
    was = chip.get("was_silent")
    chip.set("clear", 1)
    chip.run(1)
    chip.set("clear", 0)
    return was


def test_r4_a_silence_is_told_until_it_is_cleared(chip):
    assert chip.get("was_silent")
    word(chip)
    chip.run(3)
    assert cleared(chip) and not cleared(chip)
    word(chip)
    for _ in range(3):
        chip.run(WHOLE)
        assert not chip.get("was_silent")
        chip.run(3)
        assert cleared(chip) and cleared(chip), "it still is silent"
        word(chip)
        chip.run(10)
        assert cleared(chip) and not cleared(chip)
        word(chip)
    assert not chip.get("was_silent")
