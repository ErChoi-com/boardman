"""The generated firmware properties bite: each one passes on the gamepad's firmware as written and
fails once a known mistake is planted in a copy of it (catches), naming the property that broke.

Why: a generated check that passes on every firmware tests nothing. These mutants are the
mistakes each property exists for: a debounce that lets glitches through, a release that latches,
a PWM cap raised, a press that sets a neighbour's bit, a pin helper whose mask clears the next pin,
setup that is not idempotent, a loop that re-configures the timer, a pull opposite to the pin map,
a broken tw-rule contract, a host level that wraps, a stick that wraps, state leaking between runs,
a press lost depending on order. The embedded layer's mutant (main.c stepping the logic twice per
millisecond) is one the PC build cannot see: only the chip run and its comparison catch it.

Needs a C compiler (logic layer) and Renode plus arm-none-eabi-gcc (embedded layer); a missing
tool skips that test.
"""
from __future__ import annotations

import atexit
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.generated_tests import fw_props as F
from kicad_mcp.sim import hid_report as H
from kicad_mcp.generated_tests import properties as P

EX = Path(__file__).resolve().parent.parent / "examples" / "gamepad-two-stick"
BOARD = EX / "board"
_SCH: dict = {}

# (property name contains, file, text, replaced by, the mistake)
LOGIC_MUTANTS = [
    ("reports follow what is held", "logic.h", "#define DEBOUNCE_SAMPLES 5u", "#define DEBOUNCE_SAMPLES 1u",
     "a debounce of one sample: contact bounce and glitches reach the report"),
    ("field of its own, and release clears it", "logic.c", "d->stable ^= (uint16_t)(1u << i)",
     "d->stable |= (uint16_t)(1u << i)",
     "a release that never clears (a latch)"),
    ("PWM stays under its cap", "logic.h", "#define RUMBLE_MAX_PCT   60u", "#define RUMBLE_MAX_PCT   70u",
     "the rumble cap raised past the motor's limit"),
    ("field of its own, and release clears it", "logic.c", "rep[0] = (uint8_t)bits;",
     "rep[0] = (uint8_t)(bits | (bits >> 1));", "a press that also sets the neighbouring button's bit"),
    ("changes only its own field", "logic.c", "rep[0] = (uint8_t)bits;",
     "rep[0] = (uint8_t)(((bits >> 1) & 1u) ? bits & ~1u : bits);", "B held clears A (only seen with both held)"),
    ("helper changes only its own pin", "hal.c", "(GPIO_PUPDR(port) & ~(3u << (2 * pin))) | (pull << (2 * pin))",
     "(GPIO_PUPDR(port) & ~(3u << (2 * pin))) | (pull << (2 * pin + 2))", "a pull helper shifted onto the next pin"),
    ("fields back restores every register", "hal.c", "(GPIO_MODER(port) & ~(3u << (2 * pin)))",
     "(GPIO_MODER(port) & ~(1u << (2 * pin)))", "a mode helper whose mask can't clear the high bit it set"),
    ("running setup again", "hal.c", "    clock_init();\n    gpio_init();", "    clock_init();\n    gpio_init();\n"
     "    GPIO_OTYPER(GPIOB_BASE) ^= 1u;", "setup that toggles a bit, so a second setup undoes the first"),
    ("nothing after setup touches", "hal.c", "    TIM3_CCR1 = (RUMBLE_ARR + 1u) * pct / 100u;",
     "    TIM3_CCR1 = (RUMBLE_ARR + 1u) * pct / 100u;\n    TIM3_PSC = pct;", "a PWM write that also changes the prescaler"),
    ("matches the pin map", "hal.c", "pin_pull(buttons[i].port, buttons[i].pin, 1);",
     "pin_pull(buttons[i].port, buttons[i].pin, 2);", "button pins pulled down where the pin map says up"),
    ("contract:", "logic.c", "? 255u : host_level", "? 200u : host_level", "START + SELECT no longer gives full rumble"),
    ("rises with the host's level", "logic.c", "return (uint32_t)level * RUMBLE_MAX_PCT / 255u;",
     "return (uint32_t)(uint8_t)(level * 2u) * RUMBLE_MAX_PCT / 510u;", "a host level that wraps half way"),
    ("moves its axis one way only", "logic.c", "(uint8_t)((v12 > 0xFFFu ? 0xFFFu : v12) >> 4)",
     "(uint8_t)((v12 > 0xFFFu ? 0xFFFu : v12) >> 3)", "a stick scaled to 9 bits and cut to 8: it wraps at half travel"),
    ("same inputs give the same reports", "logic.c", "    uint8_t v = (uint8_t)((v12 > 0xFFFu ? 0xFFFu : v12) >> 4);",
     "    uint8_t v = (uint8_t)((v12 > 0xFFFu ? 0xFFFu : v12) >> 4);\n"
     "    static unsigned n; if (v12 > 2500u && (++n & 64u) && v < 255u) v++;",
     "state that leaks from one run into the next (a static dither counter never reset)"),
    ("in any order ends the same", "logic.c", "        if (((raw >> i) & 1u) != ((d->stable >> i) & 1u)) {",
     "        if (i > 0 && ((d->stable >> (i - 1)) & 1u) && !((d->stable >> i) & 1u)) continue;\n"
     "        if (((raw >> i) & 1u) != ((d->stable >> i) & 1u)) {",
     "a button ignored when pressed after the one before it in the table"),
    ("field of its own, and release clears it", "logic.c", "uint16_t bits = stable & 0x3FFu;",
     "uint16_t bits = stable & 0x1FFu;", "the second stick's button never reaches the report"),
    ("stay in range", "logic.c", "return (uint32_t)level * RUMBLE_MAX_PCT / 255u;",
     "return level > 250u ? 100u : (uint32_t)level * RUMBLE_MAX_PCT / 255u;", "a host byte near 255 bypassing the cap"),
]


def _spec():
    """The example's spec, its schematic read from a copy: kicad-cli writes a .kicad_prl beside any project
    it reads."""
    if "dir" not in _SCH:
        tmp = Path(tempfile.mkdtemp(prefix="fw_props_"))
        atexit.register(shutil.rmtree, tmp, True)
        _SCH["dir"] = shutil.copytree(BOARD, tmp / "board")
    return F.spec(str(_SCH["dir"] / "gamepad.kicad_sch"), json.loads((BOARD / "intent.json").read_text()), BOARD)


def _mutant(work: Path, i: int, edits) -> Path:
    d = work / f"m{i}"
    shutil.copytree(EX / "firmware", d, ignore=shutil.ignore_patterns("out", "tests"))
    for file, old, new in edits:
        text = (d / file).read_text(encoding="utf-8")
        assert text.count(old) == 1, f"mutant {i}: {old!r} is not in {file} exactly once"
        (d / file).write_text(text.replace(old, new), encoding="utf-8")
    return d


def _row(res, name):
    rows = [r for r in res if name in r["name"]]
    assert rows, f"no property named like {name!r}: {[r['name'] for r in res]}"
    return rows


@pytest.mark.skipif(not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")), reason="no C compiler")
def test_logic_layer_catches_each_planted_mistake(work):
    """catches: every mistake in LOGIC_MUTANTS, each failing the property written for it (and the
    clean firmware passing every property)."""
    sp = _spec()
    clean, _ = F.logic_layer(sp, None, seeds=range(30))
    bad = [r for r in clean if r["passed"] is not True]
    assert not bad, bad

    for i, (name, file, old, new, mistake) in enumerate(LOGIC_MUTANTS):
        def check(d):
            res, _ = F.logic_layer({**sp, "dir": d}, None, seeds=range(30))
            for r in _row(res, name):
                assert r["passed"], f"{r['name']}: {r.get('failure')}"
        P.catches(check, lambda r: EX / "firmware", break_it=lambda d, i=i, f=file, o=old, n=new:
                  _mutant(Path(work), i, [(f, o, n)]), seeds=[0])


def test_a_state_that_leaks_is_found_whatever_is_drawn(work, monkeypatch):
    """The dither counter of LOGIC_MUTANTS on the cases from seed 20000 on, where the two runs of each history found it in the
    same state. Catches: the property running nothing else between its two runs."""
    name, file, old, new, _ = next(m for m in LOGIC_MUTANTS if "static dither counter" in m[4])
    d = _mutant(Path(work), 98, [(file, old, new)])
    monkeypatch.setenv("PROPERTY_SEED_OFFSET", "20000")
    res, _ = F.logic_layer({**_spec(), "dir": d}, None, seeds=range(30))
    assert not any(r["passed"] for r in _row(res, name)), _row(res, name)


@pytest.mark.skipif(not (shutil.which("arm-none-eabi-gcc") and shutil.which("sh")),
                    reason="needs arm-none-eabi-gcc and sh (build.sh)")
def test_embedded_layer_catches_a_mistake_only_the_chip_shows(work):
    """catches: main.c stepping the logic twice a millisecond halves the debounce on the chip, so a
    glitch gets through; the PC build (which calls tw_tick, not main) can't see it, the chip run does."""
    sp = _spec()
    if not F.FW.renode_bases("stm32f072"):
        pytest.skip("no Renode")
    lib = F.host_build(sp)
    step = "uint32_t duty = rumble_set(app_step(&app, hal_buttons(), adc, rep));"
    d = _mutant(Path(work), 99, [("main.c", step, "app_step(&app, hal_buttons(), adc, rep);\n        " + step)])
    subprocess.run(["sh", str(d / "build.sh")], check=True, capture_output=True)
    res, _ = F.embedded_layer({**sp, "dir": d}, cases=3, shrink_runs=0, logic_lib=lib)
    failed = {r["template"] for r in res if r["passed"] is False}
    assert failed == {"for_all"}, res
    logic, _ = F.logic_layer({**sp, "dir": d}, None, seeds=range(10))
    assert all(r["passed"] for r in logic), [r for r in logic if not r["passed"]]


def test_hid_descriptor_reads_the_gamepad_and_refuses_bad_input():
    """catches: a field at the wrong bit or with the wrong range (every generated report check
    rests on this), a truncated descriptor read past its end."""
    text = (EX / "firmware" / "usb.c").read_text()
    d = H.parse(H.descriptor_from_c(text, "hid_report_desc"))
    names = [(f["name"], f["bit"], f["size"], f["min"], f["max"]) for f in d["input"] if not f["const"]]
    assert names[0][1:] == (0, 1, 0, 1) and names[9][1] == 9
    hat = next(f for f in d["input"] if f["null"])
    assert (hat["bit"], hat["size"], hat["min"], hat["max"]) == (16, 4, 0, 7)
    assert H.report_bytes(d["input"]) == 7 and [f["size"] for f in d["output"]] == [8]
    assert H.violations(d["input"], bytes(6)) and not H.violations(d["input"], bytes(7))
    raw = H.descriptor_from_c(text, "hid_report_desc")
    P.never_crashes(lambda n: H.parse(raw[:n]), lambda r: r.randrange(len(raw)), allowed=(ValueError,),
                    seeds=range(60))
    with pytest.raises(ValueError):
        H.descriptor_from_c("static const uint8_t d[] = { 0x05, FOO };", "d")


def test_shrink_finds_the_smallest_failing_history():
    """catches: a shrink that returns a longer history than needed, or calls the replay past its budget."""
    calls = []

    def fails(h):
        calls.append(1)
        return 3 in h and 7 in h
    P.for_all(lambda r: r.sample(range(10, 50), 25) + [3, 7], lambda h: P.shrink(h, fails) == [3, 7], seeds=range(20))
    calls.clear()
    P.shrink(list(range(100)) + [3, 7], fails, budget=10)
    assert len(calls) <= 10
