"""run_firmware drives a board's inputs as a user would (press a button, set a voltage on an ADC
pin, drive a pin) and the firmware reads each one on the pin the schematic wires it to.

Practice run01 (gamepad) F27: run_firmware had no way to drive inputs, a thumbstick's push switch
(pins SW_A / SW_B inside a custom symbol) was no button, a pulled-up input with nothing on it read
0 (Renode applies no pulls), and the USB the firmware uses was not listed as unsimulated. F26: a
pins.json with "pull": "none" was refused. F3: the chips Renode runs were not in the tool docs.

The firmware is built here with arm-none-eabi-gcc: bare-metal STM32F072, it prints the level of
PA2 / PB12 / PA7 / PA6 and ADC channel 0 (PA0) on USART1 each time one changes. Register addresses
and bits from RM0091 (STM32F0x1/x2/x8 reference manual): RCC 0x40021000 (AHBENR 0x14 IOPAEN 17,
IOPBEN 18; APB2ENR 0x18 ADCEN 9, USART1EN 14), GPIO MODER 0x00 / PUPDR 0x0C / IDR 0x10 / AFRH 0x24,
USART1 0x40013800 (CR1 0x00, BRR 0x0C, ISR 0x1C TXE 7, TDR 0x28), ADC 0x40012400 (ISR 0x00 ADRDY 0
EOC 2, CR 0x08 ADEN 0 ADSTART 2 ADCAL 31, CFGR1 0x0C, SMPR 0x14, CHSELR 0x28, DR 0x40). The 12-bit
result for V volts is V / 3.3 * 4095 (Renode's STM32F0_ADC, referenceVoltage 3.3).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import firmware as F
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sim import usb_overlay
from kicad_mcp.lib.custom_parts import create_symbol
from kicad_mcp.design.project import create_project
from kicad_mcp.tool_profiles import tool_help
from quality import properties as P

FW_C = r"""
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define GA 0x48000000u
#define GB 0x48000400u
static void putc_(char c) { for (int t = 0; t < 20000 && !(R(0x4001381C) & (1u << 7)); t++) { } R(0x40013828) = c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void dec(uint32_t v) { char b[11]; int n = 0; do { b[n++] = '0' + v % 10; v /= 10; } while (v); while (n) putc_(b[--n]); }
static uint32_t adc0(void)
{
    R(0x40012428) = 1u;                        /* CHSELR: channel 0 */
    R(0x40012400) = (1u << 2) | (1u << 3);     /* clear EOC, EOSEQ */
    R(0x40012408) |= 1u << 2;                  /* ADSTART */
    for (int t = 0; t < 100000 && !(R(0x40012400) & (1u << 2)); t++) { }
    return R(0x40012440) & 0xFFF;
}
int main(void)
{
    R(0x40021014) |= (1u << 17) | (1u << 18);                       /* GPIOA, GPIOB clocks */
    R(0x40021018) |= (1u << 14) | (1u << 9);                        /* USART1, ADC clocks */
    R(GA) = (R(GA) & ~((3u << 0) | (3u << 18))) | (3u << 0) | (2u << 18);  /* PA0 analog, PA9 AF */
    R(GA + 0x24) |= 1u << 4;                                        /* PA9 = AF1 USART1_TX */
    R(GA + 0x0C) |= (1u << 4) | (1u << 12) | (1u << 14);            /* pull-ups PA2, PA6, PA7 */
    R(GB + 0x0C) |= 1u << 24;                                       /* pull-up PB12 */
    R(0x4001380C) = 69;  R(0x40013800) = (1u << 3) | 1u;            /* USART1 TE, UE */
    R(0x40012408) |= 1u << 31;
    for (int t = 0; t < 100000 && (R(0x40012408) & (1u << 31)); t++) { }
    R(0x40012400) = 1u;  R(0x40012408) |= 1u;
    for (int t = 0; t < 100000 && !(R(0x40012400) & 1u); t++) { }
    R(0x40012414) = 7u;  R(0x4001240C) = 0;
    puts_("boot\n");
    uint32_t last = 0xFFFFFFFFu;
    for (;;) {
        uint32_t a = R(GA + 0x10), b = R(GB + 0x10), v = adc0();
        uint32_t s = ((a >> 2) & 1) | (((b >> 12) & 1) << 1) | (((a >> 7) & 1) << 2) | (((a >> 6) & 1) << 3) | (v << 4);
        if (s == last) continue;
        last = s;
        puts_("PA2="); dec((a >> 2) & 1); puts_(" PB12="); dec((b >> 12) & 1);
        puts_(" PA7="); dec((a >> 7) & 1); puts_(" PA6="); dec((a >> 6) & 1);
        puts_(" ADC0="); dec(v); puts_("\n");
    }
}
extern uint32_t _estack;
void Reset_Handler(void) { main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = { &_estack, Reset_Handler };
"""
FW_LD = """MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 128K
         RAM (rwx)  : ORIGIN = 0x20000000, LENGTH = 16K }
_estack = ORIGIN(RAM) + LENGTH(RAM);
SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH
           .bss : { *(.bss*) *(COMMON) } > RAM }
"""
# the board's firmware pins (pins.json): PA6 pulled up with nothing on it; PA0's "none" pull is F26
PINS = {"mcu": "STM32F072CBT6", "pins": {
    "PA0": {"function": "ADC_IN0", "label": "STICK_X", "pull": "none"},
    "PA2": {"function": "GPIO_Input", "label": "BTN_A", "pull": "up"},
    "PB12": {"function": "GPIO_Input", "label": "BTN_B", "pull": "up"},
    "PA7": {"function": "GPIO_Input", "label": "STICK_SW", "pull": "up"},
    "PA6": {"function": "GPIO_Input", "label": "SPARE", "pull": "up"},
    "PA9": {"function": "USART1_TX", "label": "UART_TX"},
    "PA11": {"function": "USB_DM", "label": "USB_DM"},
    "PA12": {"function": "USB_DP", "label": "USB_DP"}}}
VREF, FULL = 3.3, 4095
ADC_TOL = 2                                    # counts
LINE = re.compile(r"PA2=(\d) PB12=(\d) PA7=(\d) PA6=(\d) ADC0=(\d+)")


def _elf(work: Path, code: str = FW_C) -> str:
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    (work / "fw.c").write_text(code, encoding="utf-8")
    (work / "fw.ld").write_text(FW_LD, encoding="utf-8")
    elf = work / "fw.elf"
    subprocess.run([gcc, "-mcpu=cortex-m0", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", "-T", str(work / "fw.ld"),
                    str(work / "fw.c"), "-lgcc", "-o", str(elf)], check=True, capture_output=True)
    return str(elf)


def _board(work: Path) -> tuple[str, str]:
    """STM32F072CBTx: SW1 on PA2 and SW2 on PB12 to GND; a thumbstick (custom symbol, as in the
    gamepad run) with its X wiper on PA0 and its push switch SW_A on PA7, SW_B on GND; PA6, PA9,
    PA11, PA12 left unwired."""
    d = work / "pad"
    sch = create_project(str(d), "pad")["schematic"]
    stick = create_symbol(str(d), "Thumbstick", [
        {"number": "1", "name": "X_A"}, {"number": "2", "name": "X_W"}, {"number": "3", "name": "X_B"},
        {"number": "7", "name": "SW_A"}, {"number": "8", "name": "SW_B"}])["lib_id"]
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072CBTx", 100, 100, ref="U1", value="STM32F072CBTx",
                  footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    SC.add_symbol(sch, stick, 180, 100, ref="U2", value="Thumbstick")
    for i, net in enumerate(("BTN_A", "BTN_B")):
        SC.add_symbol(sch, "Switch:SW_Push", 160, 50 + 20 * i, ref=f"SW{i + 1}", value="A" if i == 0 else "B",
                      footprint="Button_Switch_SMD:SW_SPST_TL3342")
        SC.label_pin(sch, f"SW{i + 1}.1", net)
        SC.connect_power(sch, f"SW{i + 1}.2", "GND")
    for pin, net in (("U1.12", "BTN_A"), ("U1.25", "BTN_B"), ("U1.10", "STICK_X"), ("U1.17", "STICK_SW"),
                     ("U2.2", "STICK_X"), ("U2.7", "STICK_SW")):
        SC.label_pin(sch, pin, net)
    SC.connect_power(sch, "U2.1", "+3V3")
    for pin in ("U2.3", "U2.8"):
        SC.connect_power(sch, pin, "GND")
    fw = d / "pins.json"
    fw.write_text(json.dumps(PINS), encoding="utf-8")
    return sch, str(fw)


def _levels(text: str) -> list[tuple]:
    return [tuple(int(g) for g in m.groups()) for m in LINE.finditer(text)]


def _counts(volts: float) -> int:
    return round(volts / VREF * FULL)


def test_each_input_is_read_on_its_real_pin(work):
    """Each button pressed (SW1 on PA2, SW2 on PB12, the thumbstick's push on PA7) makes the
    firmware read 0 on exactly that pin and 1 again when released; a voltage set on PA0 reads back
    as its ADC count; a pin driven low reads 0; PA6, pulled up in pins.json with nothing on it,
    reads 1 from boot; the USB host is there and finds no device, as this firmware never starts USB.
    Catches: a press landing on another port or pin, polarity inverted, the switch inside the
    thumbstick symbol not a button, the ADC channel misnumbered or volts misscaled (V vs uV),
    events applied out of order or at the wrong time, internal pulls ignored (PA6 reads 0),
    a USB device reported on a board whose firmware has none."""
    sch, fw = _board(work)
    events = [{"at": 0.0, "adc": "PA0", "volts": 1.65},
              {"at": 0.2, "press": "SW1"}, {"at": 0.3, "release": "SW1"},
              {"at": 0.4, "press": "SW2"}, {"at": 0.5, "release": "SW2"},
              {"at": 0.6, "press": "U2"}, {"at": 0.7, "release": "U2"},
              {"at": 0.8, "adc": "PA0", "volts": 0.825},
              {"at": 0.9, "pin": "PA6", "level": 0}]
    out = F.run_firmware(sch, _elf(work), fw, seconds=1.0, out_dir=str(work / "renode"), inputs=events)
    assert out["errors"] == [], out
    assert out["held"] == {"PA6": True}, out
    assert not any(m.startswith("USB (PA11, PA12)") for m in out["not_modelled"]), out
    assert out["usb"]["configured"] is False and out["usb"]["reports"] == [] and usb_overlay.LIMITS in out["not_modelled"], out["usb"]
    got = out["inputs"]
    assert [{k: v for k, v in e.items() if k not in ("at", "uart")} for e in got] == \
           [{k: v for k, v in e.items() if k != "at"} for e in events], got
    for e, want in zip(got, events):
        assert abs(e["at"] - want["at"]) < 1e-3, got
    seg = [_levels(e["uart"].get("usart1", "")) for e in got]
    assert all(seg), got                      # every event changed something the firmware prints
    mid = _counts(1.65)
    assert abs(seg[0][-1][4] - mid) <= ADC_TOL and seg[0][-1][:4] == (1, 1, 1, 1), got   # boot: all released, PA6 held
    for i, bit in ((1, 0), (3, 1), (5, 2)):    # SW1 -> PA2, SW2 -> PB12, U2 -> PA7
        pressed = tuple(0 if j == bit else 1 for j in range(4))
        assert seg[i][-1][:4] == pressed, (events[i], got[i])
        assert seg[i + 1][-1][:4] == (1, 1, 1, 1), (events[i + 1], got[i + 1])
    assert abs(seg[7][-1][4] - _counts(0.825)) <= ADC_TOL, got[7]
    assert seg[8][-1][:4] == (1, 1, 1, 0), got[8]


def test_bad_events_are_refused_before_renode_runs(work):
    """An event naming a pin with no ADC input, a pin the chip lacks, a button not on the board, a
    voltage past the ADC reference, a time past the run, or two actions at once is refused with an
    error naming it, before Renode starts. Catches: a bad event reaching Renode's monitor (an
    error buried in its log, or a silent no-op), PB8 taken as an ADC pin."""
    sch, fw = _board(work)
    elf = work / "any.elf"
    elf.write_bytes(b"\x7fELF")
    bad = [({"at": 0.1, "adc": "PB8", "volts": 1.0}, ValueError, "PB8 has no ADC input"),
           ({"at": 0.1, "adc": "PA99", "volts": 1.0}, ValueError, "not a GPIO pin"),
           ({"at": 0.1, "pin": "PZ1", "level": 1}, ValueError, "not a GPIO pin"),
           ({"at": 0.1, "press": "SW9"}, ValueError, "'SW9' is not a button"),
           ({"at": 0.1, "adc": "PA0", "volts": 3.6}, ValueError, "volts must be in [0, 3.3]"),
           ({"at": 2.0, "press": "SW1"}, ValueError, "at must be"),
           ({"at": 0.1, "press": "SW1", "release": "SW1"}, ValueError, "exactly one"),
           ({"at": 0.1, "pin": "PA6", "level": 2}, ValueError, "level must be 0 or 1")]
    for ev, kind, words in bad:
        try:
            F.run_firmware(sch, str(elf), fw, seconds=1.0, out_dir=str(work / "renode"), inputs=[ev])
        except kind as e:
            assert words in str(e), (ev, e)
        else:
            raise AssertionError(f"{ev} was accepted")
        assert not (work / "renode" / "run.resc").exists(), ev


def test_no_pull_is_the_same_as_no_pull_key(work):
    """F26: "pull": "none" (or CubeMX's nopull) reads as no pull; anything else still fails.
    Catches: none refused, or taken as a pull."""
    sch, fw = _board(work)
    assert F.read_firmware(fw)["pins"]["PA0"]["pull"] is None
    res = F.check_firmware_pins(sch, fw)             # the pin file is read, PA0 is fine as wired
    assert not [f for f in res["findings"] if f["pin"] == "PA0"], res
    for v in ("none", "NoPull", "nopull"):
        assert F._entry("PA0", "ADC_IN0", None, v)["pull"] is None, v
    try:
        F._entry("PA0", "ADC_IN0", None, "sideways")
    except ValueError as e:
        assert "pull" in str(e)
    else:
        raise AssertionError("pull 'sideways' accepted")


def test_tool_docs_name_the_chips_and_what_is_modelled():
    """F3: the chips Renode runs and what it models are in the tools' help, so the MCU can be
    chosen before drawing. Catches: the list only reachable by failing an export."""
    assert "as export(renode=...)" in tool_help("run_firmware")["doc"]          # where the list is
    doc = " ".join(tool_help("export_renode")["doc"].split())
    for words in ("STM32F0 (F030/F042/F072)", "nRF52840", "ADC inputs on STM32F0, F103, L072 and nRF52", "USB"):
        assert words in doc, words


def test_renode_platforms_found_beside_or_above_the_executable(work, monkeypatch):
    """catches: Renode's platform files missed when the executable sits in a bin folder below them
    (the Windows install), and a CPU file that isn't there read as 'nothing on this chip' (which
    would call every peripheral unsimulated) instead of 'can't tell'."""
    from kicad_mcp.sim import firmware as F
    for exe in (work / "a" / "renode", work / "b" / "bin" / "Renode.exe"):
        root = work / exe.relative_to(work).parts[0]
        (root / "platforms" / "cpus").mkdir(parents=True)
        (root / "platforms" / "cpus" / "chip.repl").write_text(
            'usb: USB.Thing @ sysbus 0x1\nusing "platforms/cpus/more.repl"\n', encoding="utf-8")
        (root / "platforms" / "cpus" / "more.repl").write_text('rcc: Python.PythonPeripheral @ sysbus 0x2\n'
                                                               '    Tag <0x3, 0x4> "ADC1 clock"\n', encoding="utf-8")
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("", encoding="utf-8")
        monkeypatch.setattr(F, "renode_exe", lambda e=exe: e)
        assert F._cpu_file("chip") == ({"usb", "rcc"}, {"ADC1", "CLOCK"}), exe
        assert F._cpu_file("nochip") is None


def test_renode_platforms_are_found_from_every_way_it_is_installed(work, monkeypatch):
    """catches: Renode's .deb puts a script on PATH and its files elsewhere. Without them the firmware's SPI mode, its tagged peripherals
    and the register checks were left out in silence; and another Renode's files taken for this one's."""
    import os
    from kicad_mcp.sim import bench as B
    at = iter(range(10_000))

    def gen(rng):
        d = work / f"{next(at)}"
        home, on_path = d / rng.choice(["renode", "ren-ode_1.17.1"]), d / "bin"
        for f in (home, d / "other"):                                       # another Renode lies there too
            (f / "platforms" / "cpus").mkdir(parents=True)
        on_path.mkdir()
        way = rng.choice(["beside", "above", "script", "script to bin", "windows script"] + ["link"] * (os.name != "nt"))
        program = home / ("bin" if way in ("above", "script to bin") else "") / "renode"
        program.parent.mkdir(exist_ok=True)
        program.write_bytes(b"\x7fELF /usr/lib " + str(d / "other" / "renode").encode())    # a program's own bytes say nothing
        exe = program
        if way.startswith("script"):
            exe = on_path / "renode"
            exe.write_text(rng.choice(["#!/usr/bin/env bash\nLAUNCHER=dotnet\n$LAUNCHER {} \"$@\"\n", "#!/bin/sh\nexec \"{}\" \"$@\"\n"]).format(program), encoding="utf-8")
        elif way == "windows script":
            exe = on_path / "renode.bat"
            exe.write_text(f'@"{program}" %*\n', encoding="utf-8")
        elif way == "link":
            exe = on_path / "renode"
            exe.symlink_to(program)
        return way, exe, home

    def found(case):
        monkeypatch.setattr(F, "renode_exe", lambda: case[1])
        assert B.renode_platform_dir() == F.renode_root() / "platforms" / "cpus"
        return F.renode_root().resolve()
    P.matches_reference(found, lambda case: case[2].resolve(), gen, seeds=range(40))


def test_two_switch_named_pins_on_one_net_are_no_switch():
    """catches: a part with two pins named like a switch's but tied together (a buck regulator's SW
    pins) taken for a push switch, so a 'press' would short its net to itself."""
    from kicad_mcp.sim import firmware as F
    stick = {"lib": "Custom:Thumbstick", "pins": {"5": {"name": "SW_A", "net": "/BTN"},
                                                  "6": {"name": "SW_B", "net": "GND"}, "1": {"name": "X", "net": "/X"}}}
    buck = {"lib": "Regulator_Switching:TPS54302", "pins": {"2": {"name": "SW", "net": "/SW"},
                                                             "3": {"name": "SW", "net": "/SW"}, "1": {"name": "VIN", "net": "+12V"}}}
    assert F._switch_far(stick, "5") == "GND"
    assert F._switch_far(buck, "2") is None
    # a real stick's switch has four terminals, two to a contact: one of each wired and the others left open, or all wired
    stick["pins"] |= {"9": {"name": "SW_C", "net": "unconnected-(U4-SW_C-Pad9)"},
                      "10": {"name": "SW_D", "net": "unconnected-(U4-SW_D-Pad10)"}}
    assert F._switch_far(stick, "5") == "GND" and F._switch_far(stick, "9") is None
    stick["pins"]["9"]["net"], stick["pins"]["10"]["net"] = "/BTN", "GND"
    assert F._switch_far(stick, "5") == F._switch_far(stick, "9") == "GND"
    mux = {"lib": "Analog_Switch:ADG704", "pins": {str(i): {"name": f"S{i}", "net": "/BTN" if i == 1 else "GND"} for i in range(1, 5)}}
    assert F._switch_far(mux, "1") is None


FW_TICK = r"""
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
static void putc_(char c) { for (int t = 0; t < 20000 && !(R(0x4001381C) & (1u << 7)); t++) { } R(0x40013828) = c; }
static void dec(uint32_t v) { char b[11]; int n = 0; do { b[n++] = '0' + v % 10; v /= 10; } while (v); while (n) putc_(b[--n]); }
int main(void)
{
#ifdef PLL48                                                          /* 8 MHz / 2 * 12 */
    R(0x40021004) = 10u << 18;  R(0x40021000) |= 1u << 24;  while (!(R(0x40021000) & 1u << 25)) { }
    R(0x40021004) |= 2;  while ((R(0x40021004) >> 2 & 3) != 2) { }
#endif
    R(0x40021014) |= 1u << 17;  R(0x40021018) |= 1u << 14;           /* GPIOA, USART1 clocks */
    R(0x48000000) = (R(0x48000000) & ~(3u << 18)) | (2u << 18);  R(0x48000024) |= 1u << 4;   /* PA9 AF1 */
    R(0x4001380C) = 417;  R(0x40013800) = (1u << 3) | 1u;
    R(0xE000E014) = 48000000u / 1000u - 1u;  R(0xE000E018) = 0;  R(0xE000E010) = 5u;   /* 1 ms at 48 MHz */
    for (uint32_t ms = 1;; ) {
        if (R(0xE000E010) & (1u << 16)) { if (ms % 100 == 0) { putc_('T'); dec(ms); putc_('\n'); } ms++; }
    }
}
extern uint32_t _estack;
void Reset_Handler(void) { main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = { &_estack, Reset_Handler };
"""


def test_systick_runs_at_the_chips_clock(work):
    """A firmware that counts 1 ms SysTick periods (reload for 48 MHz) counts 1000 in a virtual second when it turned the PLL on, and a sixth of
    that on the 8 MHz that the chip starts with. Where the pin file says 48 MHz and the program never sets its clock, it is believed, and the answer says so. Catches: Renode's file, which
    clocks the SysTick at 72 MHz; the pin file's clock believed over the program's."""
    sch, fw = _board(work)
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    (work / "tick.c").write_text(FW_TICK, encoding="utf-8")
    (work / "fw.ld").write_text(FW_LD, encoding="utf-8")
    d = json.loads(Path(fw).read_text(encoding="utf-8"))
    for flags, hz, ticks, told in ((["-DPLL48"], None, 900, False), ([], None, 100, False), (["-DPLL48"], 48_000_000, 900, False), ([], 48_000_000, 900, True)):
        elf = work / "tick.elf"
        subprocess.run([gcc, "-mcpu=cortex-m0", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", *flags, "-T", str(work / "fw.ld"),
                        str(work / "tick.c"), "-lgcc", "-o", str(elf)], check=True, capture_output=True)
        Path(fw).write_text(json.dumps({**d, **({"sysclk_hz": hz} if hz else {})}), encoding="utf-8")
        out = F.run_firmware(sch, str(elf), fw, seconds=0.99, out_dir=str(work / "renode"))
        counted = [int(t) for t in re.findall(r"T(\d+)", out["uart"]["usart1"])]
        assert counted and counted[-1] == ticks, (flags, hz, counted)
        assert any("8 MHz" in m and "48 MHz" in m for m in out["not_modelled"]) == told and out["errors"] == [], (flags, hz, out["errors"], out["not_modelled"])
    d["sysclk_hz"] = "48MHz"
    Path(fw).write_text(json.dumps(d), encoding="utf-8")
    try:
        F.export_renode(sch, str(work / "r3"), fw)
    except ValueError as e:
        assert "sysclk_hz" in str(e)
    else:
        raise AssertionError("a sysclk_hz that is not a number was taken")


FW_COPY = r"""
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
int main(void)
{
    R(0x40021014) |= (1u << 17) | (1u << 18);       /* GPIOA, GPIOB clocks */
    R(0x48000404) = 1u << 1;                        /* PB1 open drain */
    R(0x48000400) = (1u << 0) | (1u << 2);          /* PB0, PB1 outputs */
    for (;;) {                                      /* PB0 = PA2, PB1 = not PA2 */
        uint32_t in = R(0x48000010) >> 2 & 1;
        R(0x48000418) = in ? (1u << 0) | (1u << 17) : (1u << 16) | (1u << 1);
    }
}
extern uint32_t _estack;
void Reset_Handler(void) { main(); for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = { &_estack, Reset_Handler };
"""


def test_a_fault_line_rests_at_its_resistor_and_the_outputs_that_follow_it_are_told(work):
    """A power switch's open-drain fault output with a pull-up, on PA2: the firmware reads 1 until the run pulls the line low, and
    0 from then on, as the changes of its outputs PB0 and PB1 say, with their nets and times.
    Catches: the fault line taken as driven, so that it read 0, a fault, from the start (STM32F072 board with a TPS2051C); output
    pins that only a LED would show; a change told with another pin's net or at another time."""
    d = work / "sw"
    sch = create_project(str(d), "sw")["schematic"]
    switch = create_symbol(str(d), "Switch", [{"number": "1", "name": "EN", "type": "input"}, {"number": "2", "name": "~{FLT}", "type": "open_collector"}])["lib_id"]
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072CBTx", 100, 100, ref="U1", value="STM32F072CBTx", footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    SC.add_symbol(sch, switch, 180, 100, ref="U2", value="Switch")
    SC.add_symbol(sch, "Device:R", 180, 60, ref="R1", value="10k")
    for pin, net in (("U1.12", "FAULT"), ("U2.2", "FAULT"), ("R1.2", "FAULT"), ("U1.18", "EN"), ("U2.1", "EN"), ("U1.19", "ALARM")):
        SC.label_pin(sch, pin, net)
    SC.connect_power(sch, "R1.1", "+3V3")
    fw = d / "pins.json"
    fw.write_text(json.dumps({"mcu": "STM32F072CBT6", "pins": {"PA2": {"function": "GPIO_Input"}, "PB0": {"function": "GPIO_Output"},
                                                               "PB1": {"function": "GPIO_Output"}}}), encoding="utf-8")
    out = F.run_firmware(sch, _elf(work, FW_COPY), str(fw), seconds=0.1, out_dir=str(work / "renode"), inputs=[{"at": 0.05, "pin": "PA2", "level": 0}])
    assert out["errors"] == [] and out["held"] == {"PA2": True}, out
    got = [(c["pin"], c["net"], c["level"]) for c in out["outputs"]]
    assert got == [("PB0", "EN", 1), ("PB0", "EN", 0), ("PB1", "ALARM", 1)], out["outputs"]
    assert out["outputs"][0]["t"] < 0.001 and all(0.05 <= c["t"] < 0.051 for c in out["outputs"][1:]), out["outputs"]
