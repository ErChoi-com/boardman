"""The generated firmware properties bite: each one passes on the gamepad's firmware as written and
fails once a known mistake is planted in a copy of it (catches), naming the property that broke.

Why: a generated check that passes on every firmware tests nothing. These mutants are the
mistakes each property exists for: a debounce that lets glitches through, a release that latches,
a PWM cap raised, a press that sets a neighbour's bit, a pin helper whose mask clears the next pin,
setup that is not idempotent, a loop that re-configures the timer, a pull opposite to the pin map,
a broken tw-rule contract, a host level that wraps, a stick that wraps, state leaking between runs,
a press lost depending on order. The embedded layer's mutant (main.c stepping the logic twice per
millisecond) is one the PC build cannot see: only the chip run and its comparison catch it.

Where Renode isn't installed (its CPU files hold the register addresses), what can't be looked at is
not checked, with the reason, and the correct firmware is never blamed for it.

Needs a C compiler (logic layer), and Renode plus arm-none-eabi-gcc (embedded layer); a missing
tool skips that test.
"""
from __future__ import annotations

import atexit
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import pytest

from kicad_mcp import fw_props as F
from kicad_mcp import hid_report as H
from kicad_mcp import properties as P

EX = Path(__file__).resolve().parent.parent / "examples" / "gamepad-two-stick"
BOARD = EX / "board"
_SCH: dict = {}
# the STM32F072's register addresses (RM0091, memory map), for a PC without Renode's CPU files
GPIO_ONLY = {f"gpioPort{p}": ("GPIOPort.STM32_GPIOPort", 0x48000000 + 0x400 * i) for i, p in enumerate("ABCDEF")}
F072 = {**GPIO_ONLY, "timer3": ("Timers.STM32_Timer", 0x40000400), "adc": ("Analog.STM32F0_ADC", 0x40012400)}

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


def _need_cc():
    if not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
        raise unittest.SkipTest("no C compiler")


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


def test_logic_layer_catches_each_planted_mistake(work, monkeypatch):
    """catches: every mistake in LOGIC_MUTANTS, each failing the property written for it (and the
    clean firmware passing every property)."""
    _need_cc()
    try:
        F.FW.renode_exe()
    except FileNotFoundError:
        monkeypatch.setattr(F.FW, "renode_bases", lambda cpu: F072)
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


def _logic_with(monkeypatch, bases: dict):
    """The logic layer's rows on the example's firmware as written, on a PC whose Renode gives these
    addresses ({}: no Renode at all), and the spec."""
    def absent():
        raise FileNotFoundError("Renode not found: set RENODE")
    _need_cc()
    if not bases:
        monkeypatch.setattr(F.FW, "renode_exe", absent)
    monkeypatch.setattr(F.FW, "renode_bases", lambda cpu: bases)
    sp = _spec()
    return F.logic_layer(sp, None, seeds=range(10))[0], sp


def test_without_renode_nothing_is_blamed_on_the_firmware(monkeypatch):
    """catches: buttons that can't be driven, as their port's address isn't known, reported as buttons the
    firmware ignores; a check of the registers passing though it read none; a property left out unsaid."""
    blind, sp = _logic_with(monkeypatch, {})
    assert blind and all(r["passed"] is None and r["missing"].startswith("not checked: ")
                         and "Renode" in r["missing"] and "addresses" in r["missing"] for r in blind), blind
    assert any("addresses" in m and "Renode" in m for m in sp["missing"]), sp["missing"]
    monkeypatch.undo()
    names = {r["name"] for r in blind}
    for named in {n for n, *_ in LOGIC_MUTANTS}:       # what a full run checks is there, as not checked
        assert any(named in n for n in names), (named, sorted(names))


def test_without_the_timers_address_only_pwm_is_not_checked(monkeypatch):
    """catches: a tw-rule on a PWM pin reported as broken when the pin's duty can't be read, the PWM cap left
    out unsaid, and 'changes no pin, timer or PWM setting' passed when the timer was not looked at."""
    rows, _ = _logic_with(monkeypatch, GPIO_ONLY)
    assert not [r for r in rows if r["passed"] is False], [r for r in rows if r["passed"] is False]
    for name in ("PA6 PWM stays under its cap", "PA6 PWM rises", "contract:"):
        assert all(r["passed"] is None and r["missing"].startswith("not checked: ") and "PA6" in r["missing"]
                   for r in _row(rows, name)), _row(rows, name)
    for name in ("reports follow what is held", "running setup again", "nothing after setup touches"):
        assert all(r["passed"] is None and r["missing"].startswith("partly checked: ") and "PA6" in r["missing"]
                   for r in _row(rows, name)), _row(rows, name)
    for name in ("field of its own", "changes only its own field", "matches the pin map", "helper changes only"):
        assert all(r["passed"] is True for r in _row(rows, name)), _row(rows, name)


def _debounce_off(work, i: int, button: int) -> Path:
    """The firmware with no debounce for one of its buttons."""
    old = "            if (++d->cnt[i] >= DEBOUNCE_SAMPLES)"
    return _mutant(Path(work), i, [("logic.c", old, old.replace("DEBOUNCE_SAMPLES", f"(i == {button}u ? 1u : DEBOUNCE_SAMPLES)"))])


def test_a_rule_that_cannot_be_read_hides_no_fault(work, monkeypatch):
    """catches: a tw-rule on an output nobody can read (a PWM pin without a pwm_max, 'max' of a report field) ending
    the main property at its first case, so that a button without its debounce goes unseen."""
    _need_cc()
    monkeypatch.setattr(F.FW, "renode_bases", lambda cpu: F072)
    good = _spec()
    start = good["rules"][0]["inputs"][0]
    for n, (out, value) in enumerate((("PA8", "1"), (good["fields"][0]["name"], "max"))):
        rule = {"text": f"tw-rule: BTN_START => {out} = {value}", "inputs": [start], "output": out, "value": value}
        sp = {**good, "rules": [*good["rules"], rule]}
        res = F.logic_layer(sp, None, seeds=range(10))[0]
        main, own = _row(res, "reports follow what is held")[0], _row(res, f"contract: {rule['text']}")[0]
        assert main["passed"] is None and main["missing"].startswith("partly checked: ") and out in main["missing"], main
        assert own["passed"] is None and own["missing"].startswith("not checked: ") and out in own["missing"], own
        assert all(r["passed"] is True for r in res if r not in (main, own)), res
        for button in range(0, 14, 3):
            d = _debounce_off(work, 100 * n + button, button)
            row = _row(F.logic_layer({**sp, "dir": d}, None)[0], "reports follow what is held")[0]
            assert row["passed"] is False and "debounce" in row["failure"], (button, row)


def test_a_pin_on_a_port_without_an_address_is_not_called_right(monkeypatch):
    """catches: a pin of the pin map on a port Renode's file lacks passed over in silence, the row then True."""
    _need_cc()
    monkeypatch.setattr(F.FW, "renode_bases", lambda cpu: {k: v for k, v in F072.items() if k != "gpioPortC"})
    sp = _spec()
    sp["pins"] = {**sp["pins"], "PC13": {"function": "GPIO_Output", "label": "LED", "dir": "out", "pull": "up"}}
    res = F.logic_layer(sp, None, seeds=range(3))[0]
    for name in ("matches the pin map", "running setup again", "nothing after setup touches"):
        row = _row(res, name)[0]
        assert row["passed"] is None and row["missing"].startswith("partly checked: ") and "PC13" in row["missing"], row


def test_the_chip_is_not_said_to_match_where_its_pwm_was_not_read(monkeypatch):
    """catches: 'the chip gives what the PC build gives' passed when no duty was read on either side. The chip here is
    the PC build itself, so everything that is read agrees."""
    _need_cc()
    monkeypatch.setattr(F.FW, "renode_bases", lambda cpu: GPIO_ONLY)
    sp = _spec()
    lib = F.host_build(sp)

    def chip(sp, hist, snap=()):
        h = F.Host(sp, lib)
        boot = {a: lib.tw_mock_get(a) for a in snap}
        return {"obs": h.run(hist), "reset": dict.fromkeys(snap, 0), "boot": boot,
                "end": {a: lib.tw_mock_get(a) for a in snap}}
    monkeypatch.setattr(F, "renode_run", chip)
    for bases, passed in ((GPIO_ONLY, None), (F072, True)):
        monkeypatch.setattr(F.FW, "renode_bases", lambda cpu, bases=bases: bases)
        rows = F.embedded_layer(_spec(), cases=1, logic_lib=lib)[0]
        row = _row(rows, "the chip gives what the PC build gives")[0]
        assert row["passed"] is passed and (passed or "PA6" in row["missing"]), row


@pytest.mark.skipif(not (shutil.which("arm-none-eabi-gcc") and shutil.which("sh")),
                    reason="needs arm-none-eabi-gcc and sh (build.sh)")
def test_embedded_layer_catches_a_mistake_only_the_chip_shows(work):
    """catches: main.c stepping the logic twice a millisecond halves the debounce on the chip, so a
    glitch gets through; the PC build (which calls tw_tick, not main) can't see it, the chip run does."""
    sp = _spec()
    if not F.FW.renode_bases("stm32f072"):
        raise unittest.SkipTest("no Renode")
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
