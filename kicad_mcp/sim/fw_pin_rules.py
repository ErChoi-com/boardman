"""What check(firmware_pins=...) knows beyond names and nets: whether the chip has a function on that pin at all, and whether a pin's
direction, pull and clock fit what the board has on it.

A chip's functions are ST's pin data (fw_chips, the table that create(firmware=...) sets projects up from) together with the alternate
functions that KiCad's symbol lists. A function whose kind neither knows (a name of the user's own, a chip without data) is given back as
not checked, by its name.
"""
from __future__ import annotations

import re

from . import stm32_clocks
from .fw_chips import chip_of
from .fwsim import CHIPS

LOOSE = {"GPIO", "SYS", "DEBUG", "RCC", "RTC", "PWR", "CRS"}        # spelled in many ways: never called wrong
UNIT = re.compile(r"([A-Z0-9]*?[A-Z])(\d*)_(.+)")
SPI_NAMES = {"TX": "MOSI", "RX": "MISO"}                  # the RP2040's own words for them
# a far part's data outputs on SPI, by name, for the many symbols that call them two-way
FAR_OUT = {"MISO", "CIPO", "SDO", "DO", "DOUT", "SO"}
TWO_WAY = ("bidirectional", "passive", "unspecified")       # a pin of a plain output type is the contention check's
CLOCK_WORDS = {"SCK", "SCLK", "CLK", "SPC"}
DEBUG_PINS = {"PA13": ("SWDIO", "JTMS", "TMS"), "PA14": ("SWCLK", "SWDCLK", "JTCK", "TCK")}      # every STM32's


def _known(function: str, stm32: bool = True) -> tuple[str, str, str] | None:
    """(kind, unit's number, line) in one spelling: USART2_TX and UART2_TX, ADC_IN0 and ADC1_INP0, TIM2_CH1_ETR and TIM2_CH1. On an
    STM32 ADC1 is a converter, elsewhere its input 1."""
    if not stm32 and (m := re.fullmatch(r"ADC(\d+)", function.upper())):
        return "ADC", "", f"IN{m[1]}"
    m = UNIT.fullmatch(function.upper())
    if not m:
        return None
    kind, n, line = m.groups()
    kind = {"USART": "UART", "UARTE": "UART", "TWI": "I2C", "TWIM": "I2C", "TWIS": "I2C", "SPIM": "SPI", "DEBUG": "SYS"}.get(kind, kind)
    if kind == "USB":
        line = line.rsplit("_", 1)[-1]                    # USB_OTG_FS_DM, USB_DM
    elif kind == "SPI":
        line = SPI_NAMES.get(line, line)
    elif kind == "ADC":
        line = line.replace("INP", "IN")
    elif kind == "UART":
        line = {"TXD": "TX", "RXD": "RX"}.get(line, line)
    elif re.match(r"CH\d_ETR$", line):
        line = line[:3]
    return kind, n, line


def _same(a: tuple, b: tuple) -> bool:
    """The number may be left out where the chip has one of a kind: ADC and ADC1, SPI and SPI0."""
    return a[0] == b[0] and a[2] == b[2] and (a[1] == b[1] or "" in (a[1], b[1]) and {a[1], b[1]} <= {"", "0", "1"})


def functions(S, alts: dict[str, set]) -> dict[str, set]:
    """{pin: the functions that the chip has there, as _known spells them}. Without data for the chip every set is empty.
    alts: pin number -> the alternate functions of its symbol."""
    chip = chip_of(S.part_names)
    out = {}
    for pin, (num, _) in S.gpio.items():
        named = {f"{u}_{ln}" for u, ln, _ in chip.functions(pin)} if chip else set()
        out[pin] = {k for f in named | set(alts.get(num, ())) if (k := _known(f))}
        if chip and chip.family != "stm32" and (n := CHIPS["rp2040" if chip.family == "rp2040" else chip.name]["adc"]["channels"].get(pin)) is not None:
            out[pin].add(("ADC", "", f"IN{n}"))
    return out


def _stm32(S) -> bool:
    return any(n.upper().startswith("STM32") for n in S.part_names)


def has(S, there: dict[str, set], pin: str, function: str) -> bool:
    """Whether the chip has the function on the pin. there: functions()'s."""
    f = _known(function, _stm32(S))
    return bool(f) and any(_same(f, k) for k in there.get(pin, ()))


def _words(name) -> set[str]:
    return {w for w in re.split(r"[/\s()_,.]+", re.sub(r"[~_]\{|\}", "", str(name).upper())) if w}


def _function_rules(S, fw: dict, there: dict[str, set]) -> tuple[list, list, list]:
    kinds = {k[0] for fs in there.values() for k in fs} - LOOSE
    findings, warnings, unasked, at = [], [], [], {}
    for pin, d in sorted(fw["pins"].items()):
        f = _known(d["function"], _stm32(S))
        if pin not in there or d["function"].upper().startswith("GPIO"):
            continue
        here = f and any(_same(f, k) for k in there[pin])
        if here or d["role"]:
            at.setdefault(f, []).append(pin)
        if here or f and f[0] in LOOSE:
            continue
        if not f or f[0] not in kinds or f[0] == "SPI" and f[2] in ("CS", "CSN", "NSS") and not any(k[2] == f[2] for fs in there.values() for k in fs):
            unasked.append(f"{pin} {d['function']}")
            continue
        other = sorted(p for p, fs in there.items() if any(_same(f, k) for k in fs))
        findings.append({"check": "function", "pin": pin, "ok": False,
                         "why": f"{S.part_names[0]} has no {d['function']} on {pin}" + (f"; it is on {' or '.join(other)}" if other else "; it has none at all")})
    for f, pins in at.items():
        if len(pins) > 1 and f[1]:
            where, what = " and ".join(pins), fw["pins"][pins[0]]["function"]
            if fw["pins"][pins[0]]["role"]:
                findings.append({"check": "function", "pin": pins[0], "pins": pins, "ok": False, "why": f"firmware puts {what} on {where}: one of them is meant to be something else"})
            else:
                warnings.append({"check": "function", "pin": pins[0], "why": f"firmware has {what} on {where}"})
    unknown = [{"check": "function", "why": f"not checked whether the chip has these there, as its data doesn't know them: {', '.join(unasked)}"}] if unasked else []
    return findings, warnings, unknown


def _board_rules(S, fw: dict, leds: dict, buttons: dict) -> tuple[list, list]:
    """The pin's direction and pull against the LEDs, buttons, programmer and SPI parts on its net."""
    findings, warnings = [], []
    lines = {p: (_known(d["function"]) or ("", "", ""))[::2] for p, d in fw["pins"].items() if d["role"] and p in S.gpio}
    clocks = {S.gpio[p][1] for p, line in lines.items() if line == ("SPI", "SCK")}

    def fail(check, pin, why):
        findings.append({"check": check, "pin": pin, "ok": False, "why": why})

    for ref, b in sorted(buttons.items()):
        d, pin = fw["pins"].get(b["pin"]), b["pin"]
        if not d:
            continue
        net = S.gpio[pin][1]
        idle = "up" if b["pressed"] == "low" else "down"
        if d["dir"] == "out":
            if b["via"]:
                warnings.append({"check": "direction", "pin": pin, "why": f"{pin} is an output in firmware, and {ref} is a button on {net}: it can't be read"})
            else:
                fail("direction", pin, f"{pin} is an output in firmware, and the button {ref} joins {net} to {'ground' if b['pressed'] == 'low' else 'the supply'}: "
                                       "pressed, it shorts the pin")
        elif d["dir"] == "analog" or d["function"].upper().startswith("ADC"):
            warnings.append({"check": "direction", "pin": pin, "why": f"{pin} is analog in firmware, and {ref} on {net} is a button: a digital read of it gives 0"})
        elif d["dir"] == "in" and d["pull"] and d["pull"] != idle:
            holds = {("down" if S.ground(o) else "up") for n, _ in S.through_r(net) for r, _ in S.nets.get(n, []) if S.head(r) == "R" and S.two_pin(r)
                     for o in S.two_pin(r) if o != n and S.supply(o)}
            if idle in holds:
                warnings.append({"check": "pull", "pin": pin, "why": f"firmware pulls {pin} {d['pull']} against the board's resistor on {net}"})
            else:
                fail("pull", pin, f"firmware pulls {pin} {d['pull']}, and {ref} pulls {net} {b['pressed']} when pressed: the pin reads the same either way. It needs a pull {idle}")
    for ref, led in sorted(leds.items()):
        d = fw["pins"].get(led["pin"])
        others = [r for r, _ in S.others(S.gpio[led["pin"]][1], S.gpio[led["pin"]][0])]
        if d and d["dir"] == "in" and all(S.head(r) in ("R", "D", "LED", "C", "TP") for r in others):
            fail("direction", led["pin"], f"{ref} is an LED on {led['pin']}, which the firmware has as an input: it never lights")
    for pin, d in sorted(fw["pins"].items()):
        if pin not in S.gpio:
            continue
        num, net = S.gpio[pin]
        far = [(r, p, S.pin(r, p)) for r, p in S.others(net, num)]
        if lines.get(pin, ("",))[0] == "I2C" and d["pull"] == "down":
            fail("pull", pin, f"firmware pulls {pin} down, and an I2C line ({d['function']}) has to rest high")
        if d["dir"] == "out":
            for r, p, info in far:
                mine = {q.get("net", "").lstrip("/") for q in S.parts[r].get("pins", {}).values() if _words(q.get("name")) & CLOCK_WORDS}
                if _words(info.get("name")) & FAR_OUT and info.get("type") in TWO_WAY and mine & clocks:
                    fail("direction", pin, f"{pin} is an output in firmware and meets {r}.{p} ({info.get('name')}), which answers on {net}")
        if pin in DEBUG_PINS and d["function"].upper().startswith("GPIO") and _stm32(S):
            says = _words(net) | {w for _, _, info in far for w in _words(info.get("name"))}
            if says & set(DEBUG_PINS[pin]):
                fail("direction", pin, f"firmware takes {pin} as {d['function']}, and the board wires it to the programmer ({net}): the chip can't be reached there any more")
            else:
                warnings.append({"check": "direction", "pin": pin, "why": f"{pin} is the programmer's {DEBUG_PINS[pin][0]} after reset; as {d['function']} the chip is only reached while held in reset"})
    return findings, warnings


def _clock_rules(S, fw: dict) -> tuple[list, list]:
    """The core's clock against the most that the symbol's description gives (KiCad has it from the maker), the APBs' against the datasheet's."""
    hz, info = fw.get("sysclk_hz"), S.parts[S.mcu]
    if not hz:
        return [], []
    findings, unknown = [], []
    m = re.search(r"(\d+(?:\.\d+)?)\s*MHz", f"{(info.get('fields') or {}).get('Description', '')} {info.get('description', '')}", re.I)
    if not m:
        unknown.append({"check": "clock", "why": f"the most that {S.part_names[0]} runs at is not known here: the firmware's {hz / 1e6:g} MHz is not checked"})
    elif hz > float(m[1]) * 1.001e6:
        findings.append({"check": "clock", "pin": None, "ok": False, "value": hz, "limit": float(m[1]) * 1e6,
                         "why": f"the firmware runs {S.part_names[0]} at {hz / 1e6:g} MHz; it takes {m[1]} at most"})
    if (given := [k for k in ("apb1_prescaler", "apb2_prescaler") if fw.get(k)]) and _stm32(S) and stm32_clocks.limits(S.part_names[0]) is None:
        unknown.append({"check": "clock", "why": f"the most that the APBs of {S.part_names[0]} take is not known here: {', '.join(given)} not checked"})
    for n, of, most in stm32_clocks.over(fw, S.part_names[0]):
        findings.append({"check": "clock", "pin": None, "ok": False, "value": of, "limit": most, "why": f"APB{n} runs at {of / 1e6:g} MHz with apb{n}_prescaler {fw[f'apb{n}_prescaler']}; it takes {most / 1e6:g} at most"})
    return findings, unknown


def check(S, fw: dict, has: dict[str, set], leds: dict, buttons: dict) -> tuple[list, list, list]:
    """(findings, warnings, not checked), in the form of firmware.check_pins. has: functions()'s; leds, buttons: firmware._leds_buttons'."""
    f1, w1, u1 = _function_rules(S, fw, has)
    f2, w2 = _board_rules(S, fw, leds, buttons)
    f3, u3 = _clock_rules(S, fw)
    return f1 + f2 + f3, w1 + w2, u1 + u3
