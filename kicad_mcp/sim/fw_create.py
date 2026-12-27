"""Starts a firmware project from a board's schematic: create(firmware=...).

    src/main.c          a first program, the caller's from then on
    src/board.h, .c     the pins, serial ports and buses, the same functions on every chip (data/firmware/<family>/)
    src/board_pins.h    this board's pins, from fw_pins.plan_pins
    pins.json           the same pins for check(firmware_pins=...) and the simulator
    boardman.json       the chip, its limits, and the hashes of what was written here, so that an edit is never written over
and what the chip's compiler needs:
    STM32               vendor/ (ST's start-up code and register names), link.ld, cc.flags, ld.flags; arm-none-eabi-gcc alone
    ATmega, ATtiny      cc.flags, ld.flags; avr-gcc alone, which has avr-libc
    RP2040              CMakeLists.txt; the Pico SDK, as its start-up code, clocks and boot stage are not to be had without it
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import fw_build, fw_tools
from ..app import mcp
from .bench_worker import MAIN_CRYSTAL_HZ, _crystal
from .firmware import CONNECTOR_PREFIXES, RENODE_FAMILIES, _bus_class, _head, _Sch, renode_cpu
from .fw_chips import AVR, DATA, Chip, chip_of, supported, vendor_files
from .fw_pins import USB, Plan, _order, _words, plan_pins, units
from .fwsim import CHIPS

STM32_HZ = {"stm32f0": 8_000_000, "stm32f1": 8_000_000, "stm32f4": 16_000_000, "stm32f7": 16_000_000, "stm32h7": 64_000_000,
            "stm32l0": 16_000_000}      # the internal oscillator that board.c runs on (reference manuals, RCC)
MACHINE = {"cm0": ["-mcpu=cortex-m0"], "cm0plus": ["-mcpu=cortex-m0plus"], "cm3": ["-mcpu=cortex-m3"],
           "cm4": ["-mcpu=cortex-m4", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard"], "cm7": ["-mcpu=cortex-m7", "-mfpu=fpv5-d16", "-mfloat-abi=hard"]}
SINGLE_PRECISION = "STM32F746"          # the one Cortex-M7 here whose FPU has no doubles
BAUDS = (115200, 57600, 38400, 19200, 9600)
BAUD_ERROR = 0.015                      # each side may be this far off
SETTINGS = {"baud": "the serial ports' rate; without it 115200, the usual one, or on an AVR the highest of the usual that its clock makes",
            "spi_hz": "SPI's highest rate; without it 1 MHz, which any part and a breadboard's wires stand"}
SPI_HZ = 1_000_000
STACK = {True: "0x200", False: "0x800"}     # kept free for the stack: with less than 8 KB of RAM, and with more
SMALL_F1 = "CRTU"           # an STM32F1's packages up to 64 pins, by the letter in its name: PD0 and PD1 are OSC_IN and OSC_OUT there
MARK = "Written by boardman from {}; create(firmware=...) writes it anew when the schematic changes."
FLASH_CHIP = re.compile(r"W25Q(\d+)|(?:GD|MX|IS|AT|ZD|P)25[A-Z]*(\d+)", re.I)
MBIT = {40: 4, 80: 8, 16: 16, 32: 32, 64: 64, 128: 128}     # the number in such a part's name -> its megabits
PICO = re.compile(r"PICO", re.I)


def _baud(chip: Chip, hz: int, wanted: int | None) -> int:
    """The rate asked for, or the default; refuses one that the clock, divided by 8 on an AVR and not at all elsewhere, can't make."""
    def fits(b):
        real = hz / (step := 8 if chip.family == "avr" else 1) / max(1, round(hz / step / b))
        return abs(real / b - 1) < BAUD_ERROR
    if wanted:
        if not fits(wanted) or chip.family != "avr" and hz / wanted < 16:
            raise ValueError(f"settings: {chip.name} can't make {wanted} baud from its {hz / 1e6:g} MHz within {BAUD_ERROR:.1%}")
        return wanted
    return next((b for b in BAUDS if fits(b)), BAUDS[-1])


def _divider(hz: int, wanted: int, first: int, last: int) -> int:
    """n for the fastest hz / 2**n that is no more than wanted, n within the chip's range."""
    return next((n for n in range(first, last + 1) if hz / 2 ** n <= wanted), last)


def _console(S: _Sch, plan: Plan, reader_far) -> str | None:
    """The serial port a person can listen to: its TX reaches a connector or a USB bridge."""
    for pin, d in sorted(plan.pins.items(), key=lambda x: _order(x[0])):
        if d.get("line") == "TX" and _bus_class(d["unit"]) == "UART":
            for f in reader_far(d["net"]):
                if _head(f) in CONNECTOR_PREFIXES or any(_words(p.get("name", "")) & USB for p in S.parts[f].get("pins", {}).values()):
                    return d["unit"]
    return None


def _refs_on(S: _Sch):
    return lambda net: [r for n, _ in S.through_r(net) for r, _ in S.nets.get(n, []) if r != S.mcu] if net else []


# ----------------------------------------------------------------------------- the program's tables
def _rows(rows: list[str]) -> str:
    return " \\\n    " + ", \\\n    ".join(rows) if rows else ""


def _enable(header: str, unit: str) -> str:
    """'RCC->APB2ENR |= RCC_APB2ENR_USART1EN;' for a peripheral, by the name ST's header has for it."""
    names = f"GPIO{unit[4:]}|IOP{unit[4:]}" if unit.startswith("GPIO") else unit
    m = re.search(rf"#define\s+(RCC_((?:AHB|APB|IOP)\w*?ENR)_(?:{names})EN)\s", header)
    if not m:
        raise ValueError(f"{unit} is not in this chip")
    return f"RCC->{m[2]} |= {m[1]};"


def _pins_h(plan: Plan, chip: Chip, name: str, source: str, hz: int, baud: int, spi_hz: int, console: str | None, vendor: dict) -> str:
    """board_pins.h: the names for main.c, and under BOARD_TABLES what board.c sets up."""
    ordered = sorted(plan.pins.items(), key=lambda x: _order(x[0]))
    plain = [(p, d) for p, d in ordered if not d.get("unit")]
    bus = [(p, d) for p, d in ordered if d.get("unit")]
    by = {cls: units(plan, cls) for cls in ("UART", "I2C", "SPI")}
    out = [f"/* {MARK.format(source)} */", "#ifndef BOARD_PINS_H", "#define BOARD_PINS_H", ""]
    out += {"stm32": [f'#include "{chip.facts.get("series")}xx.h"'], "avr": ["#include <avr/io.h>"],
            "rp2040": [f'#include "{h}"' for h in ("pico/stdlib.h", "hardware/i2c.h", "hardware/spi.h", "hardware/uart.h")] + ["#include <string.h>"]}[chip.family]
    out += ["", f"#define BOARD_NAME {json.dumps(name)}"] + ([f"#define CPU_HZ {hz}u"] if chip.family == "stm32" else []) + ["", "/* for pin_write, pin_toggle and pin_read */"]
    width = max((len(d["name"]) for _, d in plain), default=0)
    out += [f"#define {d['name']:<{width}} {i}    /* {pin}, {d['function'].removeprefix('GPIO_').lower()}: {d['why'].replace('*/', '* /')} */"
            for i, (pin, d) in enumerate(plain)]
    out += [f"#define PIN_COUNT {len(plain)}", ""]
    for kind in ("led", "button"):
        some = [d for _, d in plain if d.get("kind") == kind]
        out.append(f"#define {kind.upper()}_COUNT {len(some)}")
        if some:
            out.append(f"#define {kind.upper()}_PINS {{{', '.join(d['name'] for d in some)}}}")
            if kind == "button":
                out.append(f"#define BUTTON_NAMES {{{', '.join(json.dumps(d['label']) for d in some)}}}")
    for cls, us in by.items():
        out += ["", f"#define {cls}_COUNT {len(us)}", *[f"#define BUS_{u} {i}" for i, u in enumerate(us)]]
        if cls == "I2C" and us:
            out.append(f"#define I2C_NAMES {{{', '.join(json.dumps(u) for u in us)}}}")
        if cls == "UART":
            out += [f"#define BAUD {baud}"] + ([f"#define CONSOLE BUS_{console}"] if console else [])
    out += ["", "#ifdef BOARD_TABLES", f"#define BUS_PIN_COUNT {len(bus)}"]
    pull = {"up": "PULL_UP", "down": "PULL_DOWN", None: "NO_PULL"}
    mode = {"GPIO_Output": "OUTPUT", "GPIO_Input": "INPUT", "GPIO_Analog": "ANALOG"}
    if chip.family == "stm32":
        header = vendor[f"{chip.facts['header']}.h"].decode("utf-8", "replace")
        f1 = chip.facts["series"] == "stm32f1"
        out.append("#define PIN_TABLE" + _rows([f"{{GPIO{p[1]}, {p[2:]}, {mode[d['function']]}, {pull[d['pull']]}, {d['on']}, {d['rest']}}}" for p, d in plain]))
        rows = []
        for p, d in bus:                            # on an F1 a line that the chip listens to is a plain input
            listens = f1 and d["line"] in ("RX", "MISO")
            rows.append(f"{{GPIO{p[1]}, {p[2:]}, {'INPUT' if listens else 'ALTERNATE'}, {pull[d['pull']]}, {0 if f1 else d['how']}, {int(d.get('open_drain', False))}}}")
        out.append("#define BUS_PIN_TABLE" + _rows(rows))
        out += [f"#define {cls}_TABLE {', '.join(us)}" for cls, us in by.items() if us]
        divider = _divider(hz, spi_hz, 1, 8) - 1
        out.append(f"#define SPI_DIVIDER {divider}u    /* the clock divided by {2 << divider} */")
        clocks = [_enable(header, f"GPIO{port}") for port in sorted({p[1] for p, _ in ordered})] + [_enable(header, u) for us in by.values() for u in us]
        if f1:
            remaps = sorted({d["how"] for _, d in bus if d["how"]})
            jtag = {p for p, _ in ordered} & {"PA15", "PB3", "PB4"}       # JTAG's after reset; SWD stays
            clocks.append(_enable(header, "AFIO"))
            if jtag:
                remaps.append("AFIO_MAPR_SWJ_CFG_JTAGDISABLE")
            if {p for p, _ in ordered} & {"PD0", "PD1"} and chip.name[9:10].upper() in SMALL_F1:
                remaps.append("AFIO_MAPR_PD01_REMAP")               # they are the crystal's pins until told otherwise
            if remaps:
                clocks.append(f"AFIO->MAPR = {' | '.join(remaps)};")
        if clocks:                                  # a peripheral answers two clocks after it is switched on
            last = next(c for c in reversed(clocks) if c.startswith("RCC"))
            clocks.append(f"(void){last.split(' ')[0]};")
        out.append("#define BOARD_CLOCKS" + (" \\\n    " + " \\\n    ".join(clocks) if clocks else ""))
    elif chip.family == "avr":
        drives = [p for p, d in bus if d["line"] in ("SCK", "MOSI")]
        if drives and plan.select_free:
            drives.append(AVR[chip.name]["select"])                 # an output there can't end the SPI master's work
        out.append("#define BUS_PINS" + "".join(f" \\\n    {reg}{p[1]} |= 1 << {p[2:]};" for reg, ps in
                                                (("PORT", [p for p, d in bus if d["pull"]]), ("DDR", drives)) for p in ps))
        n = _divider(hz, spi_hz, 1, 7)                              # divided by 2, 4, 8... 128: SPR1 and SPR0, and SPI2X halves
        out.append(f"#define SPI_RATE {(n - 1) // 2 if n < 7 else 3}")
        out.append(f"#define SPI_TWICE {int(n % 2 and n < 7)}")
        out.append("#define PIN_TABLE" + _rows([f"{{&PORT{p[1]}, {p[2:]}, {mode[d['function']]}, {pull[d['pull']]}, {d['on']}, {d['rest']}}}" for p, d in plain]))
    else:
        out.append("#define PIN_TABLE" + _rows([f"{{{p[4:]}, {mode[d['function']]}, {pull[d['pull']]}, {d['on']}, {d['rest']}}}" for p, d in plain]))
        out.append("#define BUS_PIN_TABLE" + _rows([f"{{{p[4:]}, {d['how']}, {pull[d['pull']]}}}" for p, d in bus]))
        out += [f"#define {cls}_TABLE {', '.join(u.lower() for u in us)}" for cls, us in by.items() if us] + [f"#define SPI_HZ {spi_hz}u"]
    return "\n".join([*out, "#endif", "#endif", ""])


def _pins_json(plan: Plan, S: _Sch, chip: Chip, hz: int) -> str:
    """The pin map in the form that check(firmware_pins=...) and run_firmware read."""
    part = next(n for n in S.part_names if chip_of([n]))
    pins = {p: {"function": d["function"], **({"label": d["label"]} if d["label"] else {}), **({"pull": d["pull"]} if d["pull"] else {})}
            for p, d in sorted(plan.pins.items(), key=lambda x: _order(x[0]))} | plan.yours
    head = {"mcu": part, **({"sysclk_hz": hz} if chip.family == "stm32" else {})}
    rows = ",\n".join(f"  {json.dumps(p)}: {json.dumps(d, ensure_ascii=False)}" for p, d in pins.items())
    return json.dumps(head, ensure_ascii=False)[:-1] + ',\n "pins": {\n' + rows + "\n }}\n"


# ----------------------------------------------------------------------------- what each chip's compiler needs
def _flash_of(S: _Sch) -> tuple[int, str, str | None]:
    """An RP2040 board's flash: (bytes, where that is from, what to say when nothing on the board says)."""
    if any(PICO.search(n) for n in S.part_names):
        return 2 << 20, "the Pico's own flash", None
    for ref, info in S.parts.items():
        m = FLASH_CHIP.search(str(info.get("value", "")))
        if m and ref != S.mcu:
            if mbit := MBIT.get(int(m[1] or m[2])):
                return mbit << 17, f"{ref}, {info['value']}", None
    return 2 << 20, "nothing on the board says", "No flash chip's size is told by the schematic: taken as 2 MB (PICO_FLASH_SIZE_BYTES in CMakeLists.txt)"


def _recipe(chip: Chip, S: _Sch, name: str, hz: int, vendor: dict, plan: Plan) -> tuple[dict, dict, str]:
    """({file: text or bytes}, facts for boardman.json, the command that writes the program to a chip)."""
    if chip.family == "rp2040":
        size, where, unsaid = _flash_of(S)
        if unsaid:
            plan.problems.append(unsaid)
        board = "pico_w" if any(re.search(r"PICO_?W", n, re.I) for n in S.part_names) else "pico"
        text = (DATA / "rp2040" / "CMakeLists.txt").read_text(encoding="utf-8").format(name=name, board=board, flash=size, flash_from=where)
        return {"CMakeLists.txt": text}, {"flash": size, "ram": chip.ram}, f"picotool load -x build/{name}.elf"
    common = ["-Isrc", "-Os", "-g", "-Wall", "-Wextra", "-ffunction-sections", "-fdata-sections"]
    if chip.family == "avr":
        flags = [f"-mmcu={chip.name}", f"-DF_CPU={hz}UL", *common]
        return ({"cc.flags": "\n".join(flags) + "\n", "ld.flags": "-Wl,--gc-sections\n-lm\n"}, {"compiler": "avr-gcc", **chip.limits()},
                f"avrdude -c <programmer> -p {AVR[chip.name]['programmer']} -U flash:w:build/firmware.elf:e")
    f = chip.facts
    machine = [*MACHINE[f["core"]], "-mthumb"]
    if f["line"] == SINGLE_PRECISION:
        machine = [m.replace("fpv5-d16", "fpv5-sp-d16") for m in machine]
    define = f["header"].upper().replace("X", "x")          # stm32f072xb: STM32F072xB
    flags = [*machine, f"-D{define}", *common, "-isystemvendor"]
    link = (DATA / "stm32" / "link.ld").read_text(encoding="utf-8").format(chip=chip.name, flash_kb=chip.flash // 1024, ram_at=f["ram_at"],
                                                                         ram_kb=chip.ram // 1024, stack=STACK[chip.ram < 8192])
    ld = ["-T", "link.ld", "-specs=nano.specs", "-specs=nosys.specs", "-Wl,--gc-sections", "-Wl,-Map=build/firmware.map", "-lm"]
    target = f["series"] + ("" if f["series"] == "stm32l0" else "x")
    return ({"cc.flags": "\n".join(flags) + "\n", "ld.flags": "\n".join(ld) + "\n", "link.ld": link, **{f"vendor/{n}": b for n, b in vendor.items()}},
            {"compiler": "arm-none-eabi-gcc", **chip.limits()},
            f'openocd -f interface/stlink.cfg -f target/{target}.cfg -c "program build/firmware.elf verify reset exit"')


def _readme(name: str, source: str, chip: Chip, flash: str, crystal_hz: float | None) -> str:
    fuses = (f"\nA new {chip.name} runs on its internal oscillator. For the board's {crystal_hz / 1e6:g} MHz crystal set its low fuse once:\n"
             f"`avrdude -c <programmer> -p {AVR[chip.name]['programmer']} -U lfuse:w:{next(f for hz, f in AVR[chip.name]['fuses'] if crystal_hz >= hz)}:m`. Without the crystal working, a chip with this fuse stops answering.\n"
             if chip.family == "avr" and crystal_hz else "")
    alone = ("`cmake -G Ninja -S . -B build` and `cmake --build build`, with PICO_SDK_PATH set." if chip.family == "rp2040" else
             f"make a folder `build`, then `{'avr-gcc' if chip.family == 'avr' else 'arm-none-eabi-gcc'} @cc.flags src/*.c "
             f"{'' if chip.family == 'avr' else 'vendor/*.c vendor/*.s '}@ld.flags -o build/firmware.elf`.")
    return (f"# Firmware for {name}\n\nStarted by boardman from {source}, for its {chip.name}. The program is `src/main.c`; `src/board.h` says what it can call.\n\n"
            f"- Compile, check the pins and run on the simulated board: boardman's `run_firmware` with this folder.\n"
            f"- Compile without boardman: {alone}\n- Write it to a real chip, from this folder: `{flash}`\n{fuses}\n"
            f"`src/board.c`, `src/board.h`, `src/board_pins.h` and `pins.json` go together. When the schematic changes, `create(firmware=...)` writes them anew;\n"
            f"it stops when you have edited one of them, and never touches `src/main.c` or files of your own.\n")


# ----------------------------------------------------------------------------- the tool
def _sha(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()       # git may have changed the line ends


def _own_program(folder: Path) -> list[str]:
    """The sources in src/ that aren't boardman's."""
    src = folder / "src"
    return sorted(p.relative_to(folder).as_posix() for p in src.rglob("*") if p.suffix in fw_build.COMPILED and p != src / "board.c")


def _write(folder: Path, files: dict, facts: dict, overwrite: bool) -> list[str]:
    """Write the project; src/main.c only when there is no program yet. Refuses, before anything is written, to replace or remove a
    file that isn't as boardman left it."""
    if not (folder / fw_build.OWN).is_file() and (theirs := [p.name for k in fw_build.KINDS[1:] for m in k.marks for p in folder.glob(m)]):
        raise FileExistsError(f"{folder} holds a project of your own ({', '.join(theirs)}): give out_dir a new folder, or build that one with run_firmware")
    before = {n: h for n, h in fw_build.own_facts(folder).get("written", {}).items() if (folder / n).resolve().is_relative_to(folder)}
    data = {n: t.encode("utf-8") if isinstance(t, str) else t for n, t in files.items()}
    if _own_program(folder):
        del data["src/main.c"]
    now = {n: _sha((folder / n).read_bytes()) for n in {*data, *before} if (folder / n).is_file()}
    changed = [n for n in sorted(now) if now[n] != before.get(n) and (n not in data or now[n] != _sha(data[n]))]
    for n in {"README.md", ".gitignore"} & {*changed}:          # words of theirs, on which nothing hangs
        changed.remove(n)
        data.pop(n, None)
    if changed and not overwrite:
        raise FileExistsError(f"{', '.join(changed)} in {folder} {'is' if len(changed) == 1 else 'are'} not as boardman wrote "
                              f"{'it' if len(changed) == 1 else 'them'}: move your changes to a file of your own, or give overwrite=True to lose them")
    for n in {*before} & {*now} - {*data}:                       # another chip's start-up code and the like
        if n not in ("README.md", ".gitignore"):
            (folder / n).unlink()
    facts["written"] = {n: _sha(b) for n, b in data.items() if n != "src/main.c"}
    data[fw_build.OWN] = (json.dumps(facts, indent=1) + "\n").encode()
    for name, text in data.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text)
    return sorted(n for n in data if not n.startswith("vendor/"))


def _calls(h: str, plan: Plan) -> list[str]:
    """board.h's functions that this board has."""
    out, on = [], True
    for ln in h.splitlines():
        if m := re.match(r"#if (UART|I2C|SPI)_COUNT", ln):
            on = bool(units(plan, m[1]))
        elif ln.startswith("#endif"):
            on = True
        elif on and (m := re.match(r"((?:void|bool|int|uint32_t) \w+\(.*?\));", ln)):
            out.append(m[1])
    return out


@mcp.tool()
def create_firmware(schematic: str, out_dir: str | None = None, pins: dict | None = None, mcu: str | None = None, settings: dict | None = None,
                    overwrite: bool = False) -> dict:
    """Start a firmware project for the board's microcontroller, set up from its schematic, that compiles and runs as it stands:
    run_firmware(schematic, elf=<out_dir>) does both. In C, with the same few functions on every chip (`calls`): LEDs and buttons with their
    level, serial ports, I2C and SPI on the pins the board wires, chip selects, outputs and inputs by what is at the far end. A pin that
    the schematic doesn't settle is in `undecided` with why, and left alone; settle it with pins={'PA3': 'GPIO_Output', 'PC10': 'UART4_TX',
    'PB1': {'function': 'GPIO_Input', 'pull': 'up', 'on': 0}, 'PA8': 'none'}. `problems`: what the board or the chip lacks; `to_install`: what this
    computer lacks to compile it.
    Called again after the schematic changed, it renews its own files, keeps your program and the `pins` and `settings` you gave (None takes
    one back), and refuses to write over a file you edited (overwrite=True does). out_dir: default <project>/firmware.
    settings: {'baud': 115200, 'spi_hz': 1000000}, those being the defaults.
    Chips: STM32 F030, F042, F072, F103, F401, F405, F407, F411, F412, F429, F439, F746, F777, H753, L072 (arm-none-eabi-gcc;
    ST's start-up code and register names are fetched once from ST's GitHub and checked), ATmega328P and ATtiny85 (avr-gcc), RP2040
    (Pico SDK). ADC, PWM, USB and a faster clock than the internal oscillator are the program's to set up; such a pin given in `pins`
    ('PB0': 'TIM3_CH3', 'PA1': 'ADC_IN1') goes into the pin file, so that the check, the bench and the simulator know it."""
    S = _Sch(schematic, mcu)
    chip = chip_of(S.part_names)
    if chip is None:
        raise ValueError(f"no firmware project can be created for {S.mcu} ({S.part_names[0]}), only for {supported()}. "
                         "A project made elsewhere (CubeMX, PlatformIO, Zephyr...) compiles with run_firmware(build={'only': True})"
                         + (", and it runs on this board as well" if any(map(renode_cpu, S.part_names)) else f"; no simulator here has the chip (Renode: {RENODE_FAMILIES})"))
    folder = (Path(out_dir) if out_dir else Path(schematic).parent / "firmware").resolve()
    before = fw_build.own_facts(folder)
    settled = {p: w for p, w in {**(before.get("pins") or {} if before.get("mcu") == chip.name else {}), **(pins or {})}.items() if w is not None}
    settings = {k: v for k, v in {**(before.get("settings") or {}), **(settings or {})}.items() if v is not None}
    if bad := [k for k, v in settings.items() if k not in SETTINGS or isinstance(v, bool) or not isinstance(v, int) or v <= 0]:
        raise ValueError(f"settings: {', '.join(bad)}: it takes whole numbers above 0 for " + "; ".join(f"{k} ({v})" for k, v in SETTINGS.items()))
    vendor = vendor_files(chip) if chip.family == "stm32" else {}
    plan = plan_pins(S, chip, schematic, settled)
    if chip.note:
        plan.problems.insert(0, chip.note)
    source, name = Path(schematic).name, re.sub(r"\W+", "_", Path(schematic).stem, flags=re.ASCII).strip("_") or "firmware"
    hz, crystal_hz = STM32_HZ.get(chip.facts.get("series"), 125_000_000), None
    if chip.family == "avr":
        clock = CHIPS[chip.name]["clock"]
        fitted, crystal_hz = _crystal(S, clock["crystal_pins"])
        if fitted and not crystal_hz:
            plan.problems.append(f"{fitted}'s value gives no frequency: write it there (16MHz). Until then the program is timed for the internal {clock['internal_hz'] / 1e6:g} MHz")
        if crystal_hz and crystal_hz < MAIN_CRYSTAL_HZ:
            crystal_hz = None                   # a watch crystal: a timer's, not the program's clock
        hz = int(crystal_hz or clock["internal_hz"])
    console, baud = _console(S, plan, _refs_on(S)), _baud(chip, hz, settings.get("baud"))
    recipe, facts, flash = _recipe(chip, S, name, hz, vendor, plan)
    text = {n: (DATA / d / n).read_text(encoding="utf-8") for n, d in (("main.c", "common"), ("board.h", "common"), ("board.c", chip.family))}
    files = {**{f"src/{n}": t for n, t in text.items()}, "src/board_pins.h": _pins_h(plan, chip, name, source, hz, baud, settings.get("spi_hz", SPI_HZ), console, vendor),
             "pins.json": _pins_json(plan, S, chip, hz), "README.md": _readme(name, source, chip, flash, crystal_hz),
             ".gitignore": f"build/\n{fw_build.LOG}\n", **recipe}
    kept, missing = _own_program(folder), fw_tools.missing_for(chip.family)
    written = _write(folder, files, {"mcu": chip.name, **facts, **({"pins": settled} if settled else {}), **({"settings": settings} if settings else {})},
                     overwrite)
    return {"dir": str(folder), "mcu": f"{S.mcu} {S.part_names[0]}", "clock_hz": hz, "console": console and {"uart": console, "baud": baud},
            "pins": [{"pin": p, "name": f"BUS_{d['unit']}" if d.get("unit") else d["name"], "function": d["function"], "net": d["net"], "pull": d["pull"], "why": d["why"]}
                     for p, d in sorted(plan.pins.items(), key=lambda x: _order(x[0]))],
            "undecided": [{"pin": p, **d} for p, d in sorted(plan.undecided.items(), key=lambda x: _order(x[0]))],
            "left": plan.left, "problems": plan.problems, **({"to_install": missing} if missing else {}), "calls": _calls(text["board.h"], plan), "files": written,
            "program": f"{', '.join(kept)} (yours, kept)" if kept else "src/main.c", "to_a_real_chip": flash}
