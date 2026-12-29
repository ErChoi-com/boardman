"""pwm at 1 MHz and 1000 times a second: 3 clocks for each of 255 parts, so 765 for a round."""
import random

N, STEP, ROUND = 4, 3, 765


def give(chip, levels):
    chip.set("level", sum(v << 8 * i for i, v in enumerate(levels)))


def on_time(chip, clocks=ROUND):
    n = [0] * N
    for _ in range(clocks):
        chip.run(1)
        v = chip.get("out")
        for i in range(N):
            n[i] += v >> i & 1
    return n


def test_r1_r4_each_output_has_its_level(chip):
    rng = random.Random(1)
    for levels in ([0, 255, 1, 254], [2, 4, 8, 16], [32, 64, 128, 127], [255, 0, 255, 0], *([rng.randrange(256) for _ in range(N)] for _ in range(6))):
        give(chip, levels)
        chip.run(2)
        assert on_time(chip) == [STEP * v for v in levels]


def test_r1_one_stretch_in_each_round(chip):
    give(chip, [100, 100, 7, 200])
    chip.run(2)
    was, starts = [chip.get(f"out[{i}]") for i in range(N)], [0] * N
    for _ in range(3 * ROUND):
        chip.run(1)
        for i in range(N):
            v = chip.get(f"out[{i}]")
            starts[i] += v and not was[i]
            was[i] = v
    assert starts == [3] * N


def test_r2_off_at_power_up(chip):
    chip.set("rst_n", 0)
    give(chip, [255] * N)
    chip.run(3)
    assert chip.get("out") == 0


def test_r3_safe_is_off_at_once(chip):
    give(chip, [255, 200, 128, 255])
    chip.run(10)
    assert chip.get("out[0]") == 1
    chip.set("safe", 1)
    chip.run(1)
    assert on_time(chip) == [0] * N
    chip.set("safe", 0)
    chip.run(1)
    assert on_time(chip) == [STEP * v for v in (255, 200, 128, 255)]
