"""Property tests of a board's firmware, generated from the design, at two layers.

logic     the firmware's own C, built for this PC against mocked registers (regs.h routes every
          register through tw_reg when TW_HOST is defined) and called through two hooks the firmware
          provides: tw_setup() (its hardware setup) and tw_tick(adc[32], report[64]) (one 1 ms step;
          the button pins are read from the mocked GPIO input registers). Fast: many cases.
embedded  the real ELF in Renode (firmware.run_firmware): pins driven, the report read from the
          debug UART, registers read off the bus. Slow: a few long cases.

What is generated from where:
  inputs     the schematic: buttons (switches on MCU pins, their pressed level), and the pin map's
             ADC pins (sticks)
  rules      the HID report descriptor (each field's size and logical range), what calibration
             finds (each input's own field), the pin map (each pin's mode and pull after setup),
             and the intent (debounce time, PWM caps)
  contracts  `tw-rule:` lines in the firmware source, for what only the firmware knows:
             tw-rule: BTN_START + BTN_SELECT => PA6 = max     (those inputs held: PA6's PWM duty is its cap)
             tw-rule: BTN_A => Button 1 = 1                    (a report field's value)
Every property names the template it fills (kicad_mcp/properties.py) and the mistake it catches.

intent["firmware"]: {"dir": "../firmware", "elf": "out/gamepad.elf", "pins": "pins.json",
  "hid": {"source": "usb.c", "array": "hid_report_desc"}, "report": {"uart": "usart1", "prefix": "HID "},
  "host_sources": ["hal.c", "logic.c", "tw_host.c"], "rule_sources": ["logic.h"],
  "pin_helpers": {"mode": "pin_mode", "pull": "pin_pull", "af": "pin_af"},
  "debounce_ms": 5, "pwm_max": {"PA6": 0.6}}
Register layout: STM32 (not F1) GPIO and general-purpose timers. The addresses come from Renode's CPU
files: where they aren't available (no Renode, another chip) the properties that need them are not
checked, with the reason, and the firmware isn't blamed for what couldn't be driven or read.
"""
from __future__ import annotations

import ctypes
import functools
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import firmware as FW
from . import hid_report as H
from . import properties as P

# STM32 GPIO (all but F1) and timer register offsets (RM0091 and every later STM32 reference manual)
GPIO = {"MODER": 0x00, "OTYPER": 0x04, "OSPEEDR": 0x08, "PUPDR": 0x0C, "IDR": 0x10, "AFRL": 0x20, "AFRH": 0x24}
GPIO_CONFIG = ("MODER", "OTYPER", "OSPEEDR", "PUPDR", "AFRL", "AFRH")
TIM = {"CR1": 0x00, "CCMR1": 0x18, "CCMR2": 0x1C, "CCER": 0x20, "PSC": 0x28, "ARR": 0x2C}
TIM_CCR1 = 0x34
ADC_F0 = {"CFGR1": 0x0C, "CFGR2": 0x10, "SMPR": 0x14}   # STM32F0 / G0 / L0 ADC configuration
MODE = {"in": 0, "out": 1, "periph": 2, "analog": 3}
PULL = {None: 0, "up": 1, "down": 2}
# functions a pin carries with no MODER setting (STM32 "additional functions"): leave the pin's mode alone
NO_MODE = re.compile(r"^(USB_(DM|DP|OTG\w*)|SYS_SW\w+|SWD\w*|OSC\w*|RCC_OSC\w*|BOOT0|NRST)$", re.I)
ADC_FN = re.compile(r"^ADC\d*_IN(\d+)$", re.I)
TIM_FN = re.compile(r"^TIM(\d+)_CH(\d)$", re.I)
RULE = re.compile(r"tw-rule:\s*([\w+ ]+?)\s*=>\s*([\w ]+?)\s*=\s*(max|-?\d+(?:\.\d+)?)", re.I)
SETTLE_MS = 30                  # after a step, ms until the report must show it (debounce + a UART line)
TOL = 1                         # report counts an axis may differ from its calibration curve
LOGIC_SEEDS = range(60)
EMBEDDED_CASES = 3
SHRINK_RUNS = 8                 # Renode replays allowed to shrink one failure (each is a simulator start)


class Missing(Exception):
    """A rule needs data the design does not give: reported as missing data, never as a pass."""


# ----------------------------------------------------------------------------- the spec
def spec(schematic: str, intent: dict, root: Path) -> dict:
    """What the generator knows about the board: inputs, rules, limits, register map."""
    fwi = intent.get("firmware")
    if not isinstance(fwi, dict):
        raise Missing("intent has no 'firmware' section (dir, elf, pins, hid, report)")
    d = (root / fwi.get("dir", ".")).resolve()
    S = FW._Sch(schematic, None)
    pins = FW.read_firmware(str(d / fwi.get("pins", "pins.json")))["pins"]
    _, buttons = FW._leds_buttons(S)
    label = {p: v.get("label") for p, v in pins.items()}
    btn = [{"ref": r, "pin": b["pin"], "pressed": b["pressed"], "label": label.get(b["pin"]) or r}
           for r, b in sorted(buttons.items()) if b["pin"] in pins]
    axes = [{"pin": p, "label": v.get("label") or p, "channel": int(ADC_FN.match(v["function"]).group(1))}
            for p, v in sorted(pins.items()) if ADC_FN.match(v.get("function") or "")]
    missing, not_generated = [], []
    missing += [f"{r} on {b['pin']}: a button the schematic wires to a pin the pin map doesn't list, so it is "
                "not pressed in any test" for r, b in sorted(buttons.items()) if b["pin"] not in pins]
    part = next((n for n in S.part_names if FW.renode_cpu(n)), None)
    cpu = FW.renode_cpu(part) if part else None
    bases = FW.renode_bases(cpu) if cpu else {}
    ports = {k[-1]: a for k, (t, a) in bases.items() if re.fullmatch(r"gpioPort[A-K]", k) and "STM32_GPIO" in t}
    gap = _map_gap(S.part_names[0], cpu, bases)
    no_regs = None if ports else f"the pin addresses of {S.part_names[0]} aren't available: {gap}"
    undriven = sorted({b["pin"][:2] for b in btn if b["pin"][1] not in ports})
    no_pins = None
    if undriven:
        no_pins = no_regs or f"Renode's {cpu}.repl has no addresses for {', '.join(undriven)}, where buttons are"
    missing += [m for m in dict.fromkeys((no_regs, no_pins)) if m]
    hid = fwi.get("hid") or {}
    try:
        desc = H.parse(H.descriptor_from_c((d / hid["source"]).read_text(encoding="utf-8"), hid.get("array")))
    except (KeyError, OSError, ValueError) as e:
        raise Missing(f"HID report descriptor: {e}") from e
    fields = desc["input"]
    outs = [f for f in desc["output"] if not f["const"]]
    out_max = outs[0]["max"] if len(outs) == 1 and outs[0]["size"] <= 8 else 0
    if outs and not out_max:
        not_generated.append("host output reports other than one field of up to 8 bits: no host output is driven")
    pwm, no_pwm = {}, {}
    for pin, cap in (fwi.get("pwm_max") or {}).items():
        m = TIM_FN.match((pins.get(pin) or {}).get("function", ""))
        t = bases.get(f"timer{m.group(1)}") if m else None
        if not m or not t:
            why = (f"the address of its timer isn't available: {gap or f'{cpu}.repl has no timer{m.group(1)}'}"
                   if m else "the pin map gives it no timer")
            no_pwm[pin] = f"PWM on {pin}: {why}, so its duty can't be read"
            missing.append(no_pwm[pin])
            continue
        pwm[pin] = {"cap": float(cap), "arr": t[1] + TIM["ARR"], "ccr": t[1] + TIM_CCR1 + 4 * (int(m.group(2)) - 1),
                    "timer": t[1]}
    adc = None
    if axes:
        t = bases.get("adc")
        if t and "STM32F0_ADC" in t[0]:
            adc = t[1]
        else:
            missing.append(f"ADC configuration registers: {gap or f'no STM32F0-style ADC in {cpu}.repl'}, so the "
                           "ADC setup is not checked for being set once")
    if not fwi.get("pwm_max"):
        missing.append("intent firmware.pwm_max: no PWM caps given, so no output limit is checked")
    if "debounce_ms" not in fwi:
        missing.append("intent firmware.debounce_ms: not given, so glitches shorter than it are not generated")
    rules = []
    for src in fwi.get("rule_sources", []):
        for m in RULE.finditer((d / src).read_text(encoding="utf-8", errors="replace")):
            ins = [w.strip() for w in m.group(1).split("+")]
            refs = [next((b["ref"] for b in btn if w in (b["label"], b["ref"])), None) for w in ins]
            if None in refs:
                raise Missing(f"{src}: tw-rule names {ins}, but not all are buttons on the board")
            rules.append({"text": m.group(0), "inputs": refs, "output": m.group(2).strip(), "value": m.group(3)})
    if not rules:
        not_generated.append("board-specific behaviour: no `tw-rule:` lines in the firmware, so none is checked")
    return {"buttons": btn, "axes": axes, "pins": pins, "ports": ports, "fields": fields, "pwm": pwm, "out_max": out_max,
            "adc": adc, "no_pins": no_pins, "no_regs": no_regs, "no_pwm": no_pwm,
            "debounce": float(fwi.get("debounce_ms", 0)), "rules": rules, "dir": d, "fw": fwi, "vref": 3.3,
            "missing": missing, "not_generated": not_generated, "schematic": schematic}


def _map_gap(part: str, cpu: str | None, bases: dict) -> str | None:
    """Why Renode's CPU file gives no STM32 GPIO addresses for the part, or None when it does."""
    if cpu is None:
        return f"Renode has no CPU file for {part}"
    if not bases:
        try:
            FW.renode_exe()
        except FileNotFoundError:
            return ("the register addresses come from Renode's CPU files, and Renode isn't installed "
                    "(put it on PATH or set RENODE)")
        return f"Renode's platforms/cpus/{cpu}.repl wasn't found"
    if not any("STM32_GPIO" in t for t, _ in bases.values()):
        return f"Renode's {cpu}.repl has no STM32 GPIO ports of the known layout"
    return None


# ----------------------------------------------------------------------------- stimulus
def history(sp: dict, rng: random.Random, n=(4, 14), output: bool = False) -> list[tuple]:
    """A random history: presses and releases with contact bounce, glitches shorter than the
    debounce, everything at once, stick readings across the whole range (ends included), and with
    `output`, output reports from the host (the logic layer only: Renode has no USB host)."""
    refs = [b["ref"] for b in sp["buttons"]]
    db = max(1, int(sp["debounce"]))
    out = []
    for _ in range(rng.randint(*n)):
        k = rng.random()
        if k < 0.45 and refs:
            out.append(("press" if rng.random() < 0.6 else "release", rng.choice(refs), rng.randint(0, 3)))
        elif k < 0.6 and refs and sp["debounce"] >= 2:
            out.append(("blip", rng.choice(refs), rng.randint(1, db - 1)))
        elif k < 0.7 and refs:
            out.append(("all", rng.random() < 0.5, 0))
        elif k < 0.75 and output and sp["out_max"]:
            out.append(("out", rng.choice([0, sp["out_max"], rng.randint(0, sp["out_max"])]), 0))
        elif sp["axes"]:
            v = rng.choice([0.0, sp["vref"], rng.uniform(0, sp["vref"])])
            out.append(("adc", rng.choice(sp["axes"])["pin"], round(v, 3)))
    return out


def calibration(sp: dict) -> list[tuple]:
    """Each input alone: at rest first (the idle report), then every button pressed then released,
    every axis swept and centred."""
    h = [("all", False, 0)] + [("adc", a["pin"], sp["vref"] / 2) for a in sp["axes"]]
    for b in sp["buttons"]:
        h += [("press", b["ref"], 0), ("release", b["ref"], 0)]
    for a in sp["axes"]:
        h += [("adc", a["pin"], round(f * sp["vref"], 4)) for f in (0, 0.25, 0.5, 0.75, 1)]
        h.append(("adc", a["pin"], sp["vref"] / 2))
    return h


def held(sp: dict) -> dict:
    """The model's state before any step: nothing pressed, sticks centred, no host output."""
    return {"pressed": set(), "volts": {a["pin"]: sp["vref"] / 2 for a in sp["axes"]}, "out": 0}


def hold(sp: dict, st: dict, step: tuple) -> dict:
    """The model: what is held after one step (a glitch shorter than the debounce changes nothing)."""
    kind, what, arg = step
    if kind == "press":
        st["pressed"].add(what)
    elif kind == "release":
        st["pressed"].discard(what)
    elif kind == "all":
        st["pressed"] = {b["ref"] for b in sp["buttons"]} if what else set()
    elif kind == "adc":
        st["volts"][what] = arg
    elif kind == "out":
        st["out"] = what
    return {"pressed": set(st["pressed"]), "volts": dict(st["volts"]), "out": st["out"]}


def physical(sp: dict, hist: list[tuple]) -> list[dict]:
    """What is held after each step of a history."""
    st = held(sp)
    return [hold(sp, st, s) for s in hist]


# ----------------------------------------------------------------------------- the logic layer
_MOCK = r"""
#include <stdint.h>
#define N 8192
static uint32_t keys[N], vals[N];
static uint8_t used[N];
volatile uint32_t *tw_reg(uint32_t a)
{
    uint32_t h = (a >> 2) * 2654435761u % N;
    while (used[h] && keys[h] != a) h = (h + 1) % N;
    if (!used[h]) { used[h] = 1; keys[h] = a; vals[h] = 0; }
    return &vals[h];
}
void tw_mock_clear(void) { for (int i = 0; i < N; i++) used[i] = 0; }
uint32_t tw_mock_get(uint32_t a) { return *tw_reg(a); }
void tw_mock_set(uint32_t a, uint32_t v) { *tw_reg(a) = v; }
"""


def host_build(sp: dict) -> ctypes.CDLL:
    srcs = sp["fw"].get("host_sources")
    if not srcs:
        raise Missing("intent firmware.host_sources: no sources to build for the PC (with tw_setup and tw_tick)")
    cc = next((c for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
    if cc is None:
        raise Missing("no C compiler (cc, gcc or clang) on PATH to build the firmware's logic for this PC")
    # one folder per set of sources: rebuilt only when they change, and never deleted while a loaded
    # library holds it (Windows locks a loaded DLL)
    h = hashlib.sha1((cc + _MOCK).encode())
    for f in sorted(Path(sp["dir"]).glob("*.[ch]")):
        h.update(f.name.encode() + f.read_bytes())
    work = Path(tempfile.gettempdir()) / "tw_host" / h.hexdigest()[:16]
    lib = work / ("fw.dll" if sys.platform == "win32" else "fw.so")
    if not lib.is_file():
        work.mkdir(parents=True, exist_ok=True)
        (work / "tw_mock.c").write_text(_MOCK, encoding="utf-8")
        tmp = work / f"build{os.getpid()}{lib.suffix}"
        r = subprocess.run([cc, "-DTW_HOST", "-shared", "-fPIC", "-O1", "-w", "-I", str(sp["dir"]), "-o", str(tmp),
                            str(work / "tw_mock.c"), *[str(sp["dir"] / s) for s in srcs]],
                           capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        if r.returncode:
            raise RuntimeError(f"building the firmware for this PC failed: {r.stderr[-1500:]}")
        os.replace(tmp, lib)
    try:
        L = ctypes.CDLL(str(lib))
    except OSError as e:    # e.g. a 32-bit compiler's DLL in a 64-bit Python
        raise RuntimeError(f"the firmware built for this PC won't load into this Python: {e}") from None
    L.tw_mock_get.restype = ctypes.c_uint32
    L.tw_mock_get.argtypes = [ctypes.c_uint32]
    L.tw_mock_set.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    L.tw_tick.restype = ctypes.c_int
    for need in ("tw_setup", "tw_tick", "tw_reset", "tw_output"):
        if not hasattr(L, need):
            raise Missing(f"the host build has no {need}(): add the tw_host.c hook")
    return L


class Host:
    """The firmware on this PC: setup, then 1 ms ticks with pins and ADC readings set in the mock."""

    def __init__(self, sp: dict, lib: ctypes.CDLL, reset: dict | None = None):
        self.sp, self.L, self.ms = sp, lib, 0
        lib.tw_mock_clear()
        for a, v in (reset or {}).items():
            lib.tw_mock_set(a, v)
        self.pressed, self.adc = set(), (ctypes.c_uint16 * 32)()
        for a in sp["axes"]:
            self.adc[a["channel"]] = 2048
        lib.tw_reset()
        lib.tw_setup()
        self.rep, self.seen = (ctypes.c_uint8 * 64)(), []
        self._pins()

    def _pins(self):
        idr = {}
        for b in self.sp["buttons"]:
            port, n = b["pin"][1], int(b["pin"][2:])
            high = (b["pressed"] == "high") == (b["ref"] in self.pressed)
            idr[port] = idr.get(port, 0) | (high << n)
        for port, base in self.sp["ports"].items():
            self.L.tw_mock_set(base + GPIO["IDR"], idr.get(port, 0))

    def tick(self, ms=1):
        for _ in range(int(ms)):
            n = self.L.tw_tick(self.adc, self.rep)
            self.ms += 1
            r = bytes(self.rep[:n])
            if not self.seen or self.seen[-1] != r:        # every report the host would get, as the UART prints them
                self.seen.append(r)
        return r

    def apply(self, step) -> dict:
        kind, what, arg = step
        self.seen = []
        if kind in ("press", "release", "blip"):
            for _ in range(arg if kind != "blip" else 0):     # contact bounce: the far state for 1 ms, back
                self._flip(what)
                self.tick()
                self._flip(what)
                self.tick()
            if kind == "blip":                          # the far state, shorter than the debounce, then back
                self._flip(what)
                self.tick(arg)
                self._flip(what)
            elif kind == "press":
                self.pressed.add(what)
            else:
                self.pressed.discard(what)
            self._pins()
        elif kind == "all":
            self.pressed = {b["ref"] for b in self.sp["buttons"]} if what else set()
            self._pins()
        elif kind == "adc":
            ch = next(a["channel"] for a in self.sp["axes"] if a["pin"] == what)
            self.adc[ch] = min(4095, round(arg / self.sp["vref"] * 4095))
        elif kind == "out":
            self.L.tw_output(bytes([what]), 1)
        rep = self.tick(SETTLE_MS)
        return {"report": rep, "pwm": self.pwm(), "seen": self.seen}

    def _flip(self, ref):
        self.pressed ^= {ref}
        self._pins()

    def pwm(self) -> dict:
        out = {}
        for pin, d in self.sp["pwm"].items():
            arr = self.L.tw_mock_get(d["arr"]) & 0xFFFF
            out[pin] = (self.L.tw_mock_get(d["ccr"]) & 0xFFFF) / (arr + 1) if arr else 0.0
        return out

    def regs(self) -> dict:
        return {a: self.L.tw_mock_get(a) for a in config_addrs(self.sp)}

    def run(self, hist) -> list[dict]:
        return [self.apply(s) for s in hist]


def config_addrs(sp: dict, chip: bool = False) -> list[int]:
    """The registers setup writes once and nothing should touch again: GPIO configuration of every
    port, the PWM timers' mode, prescaler and period, and (not on the chip: Renode's ADC model
    does not keep them) the ADC's configuration."""
    out = [b + GPIO[r] for b in sp["ports"].values() for r in GPIO_CONFIG]
    for d in sp["pwm"].values():
        out += [d["timer"] + o for k, o in TIM.items() if k != "CR1"]
    if sp["adc"] is not None and not chip:
        out += [sp["adc"] + o for o in ADC_F0.values()]
    return sorted(set(out))


# ----------------------------------------------------------------------------- the embedded layer
def renode_run(sp: dict, hist: list[tuple], snap: list[int] = ()) -> dict:
    """The ELF in Renode through `hist`: {obs: [{report, pwm}], boot: {addr: value} at t=0 and
    after setup, end: {addr: value} after the last step, errors}."""
    db, t, ev, obs_at, starts, down = 1e-3, 0.0, [], [], [], set()
    act = lambda ref, on: "press" if (ref in down) != on else "release"      # noqa: E731  - flip a button
    ev += [{"at": 0.0, "read": a} for a in snap]
    for a in sp["axes"]:
        ev.append({"at": 0.0, "adc": a["pin"], "volts": sp["vref"] / 2})
    t = 0.3                                        # boot and USB setup
    ev += [{"at": t, "read": a} for a in snap]
    for kind, what, arg in hist:
        starts.append(len(ev))
        if kind in ("press", "release"):
            for _ in range(arg):                       # contact bounce: the far state for 1 ms, back
                ev += [{"at": t, act(what, True): what}, {"at": t + db, act(what, False): what}]
                t += 2 * db
            ev.append({"at": t, kind: what})
            (down.add if kind == "press" else down.discard)(what)
        elif kind == "blip":
            ev += [{"at": t, act(what, True): what}, {"at": t + arg * db, act(what, False): what}]
            t += arg * db
        elif kind == "all":
            ev += [{"at": t, ("press" if what else "release"): b["ref"]} for b in sp["buttons"]]
            down = {b["ref"] for b in sp["buttons"]} if what else set()
        elif kind == "adc":
            ev.append({"at": t, "adc": what, "volts": arg})
        t += SETTLE_MS * db
        obs_at.append(len(ev))
        ev += [{"at": t, "read": d[k]} for d in sp["pwm"].values() for k in ("ccr", "arr")]
        t += db
    ev += [{"at": t, "read": a} for a in snap]
    fwi = sp["fw"]
    elf = sp["dir"] / fwi["elf"]
    with tempfile.TemporaryDirectory(prefix="tw_renode_") as out:
        r = FW.run_firmware(sp["schematic"], str(elf), firmware=str(sp["dir"] / fwi.get("pins", "pins.json")),
                            seconds=round(t + 0.01, 4), out_dir=out, inputs=ev)
    if r["errors"]:
        raise RuntimeError("Renode: " + "; ".join(r["errors"][:3]))
    applied = r["inputs"]
    uart, prefix = fwi["report"]["uart"], fwi["report"]["prefix"]
    offs, text = [], ""
    for e in applied:
        offs.append(len(text))
        text += e.get("uart", {}).get(uart, "")
    lines, pos = [], 0                                  # (end offset, report) of every whole report line
    for ln in text.splitlines(keepends=True):
        pos += len(ln)
        if ln.endswith("\n") and ln.startswith(prefix):
            lines.append((pos, _report_line(ln, prefix)))
    reads = [e for e in applied if "read" in e]
    n0, obs = len(snap), []
    for a, i in zip(starts, obs_at):
        lo, hi = offs[a], offs[i] if i < len(offs) else len(text)
        done = [r for end, r in lines if end <= hi]
        vals = [x["value"] for x in applied[i:i + 2 * len(sp["pwm"])]]
        pwm = {}
        for j, pin in enumerate(sp["pwm"]):
            ccr, arr = vals[2 * j] & 0xFFFF, vals[2 * j + 1] & 0xFFFF
            pwm[pin] = ccr / (arr + 1) if arr else 0.0
        obs.append({"report": done[-1] if done else None, "pwm": pwm,
                    "seen": [r for end, r in lines if lo < end <= hi]})
    return {"obs": obs, "reset": {a: reads[j]["value"] for j, a in enumerate(snap)},
            "boot": {a: reads[n0 + j]["value"] for j, a in enumerate(snap)},
            "end": {a: reads[-n0 + j]["value"] for j, a in enumerate(snap)} if n0 else {}}


def _report_line(line: str, prefix: str) -> bytes | None:
    m = re.match(re.escape(prefix) + r"((?:[0-9A-Fa-f]{2}\s)+)", line + " ")
    return bytes.fromhex(m.group(1)) if m else None


# ----------------------------------------------------------------------------- rules
def learn(sp: dict, cal_hist: list, cal_obs: list) -> dict:
    """From the calibration run: the idle report, each button's field(s) and pressed value(s),
    each axis's field and its curve. Raises AssertionError when an input has no field of its own."""
    fields = sp["fields"]
    names = [f["name"] for f in fields]
    vals = [H.decode(fields, o["report"]) if o["report"] else None for o in cal_obs]
    idle = vals[len(sp["axes"])]                        # after the rest step and the centred sticks
    assert idle is not None, "no report seen before the first press"
    own, i = {}, 1 + len(sp["axes"])
    for b in sp["buttons"]:
        on, off = vals[i], vals[i + 1]
        i += 2
        assert on is not None, f"{b['ref']} ({b['label']}): no report after pressing it"
        ch = {k: on[k] for k in range(len(on)) if on[k] != idle[k]}
        assert ch, f"{b['ref']} ({b['label']}) on {b['pin']}: pressing it changes no field of the report"
        assert off == idle, (f"{b['ref']} ({b['label']}): the report did not return to idle after release: "
                             f"{_diff(names, idle, off)}")
        own[b["ref"]] = ch
    axes = {}
    for a in sp["axes"]:
        seg = vals[i:i + 6]
        i += 6
        moved = {k for v in seg for k in range(len(v)) if v[k] != idle[k]}
        assert len(moved) == 1, (f"{a['pin']} ({a['label']}): sweeping it moved "
                                 f"{sorted(names[k] for k in moved) or 'no field'}, not exactly one")
        k = moved.pop()
        axes[a["pin"]] = {"field": k, "curve": [(f * sp["vref"], seg[j][k]) for j, f in enumerate((0, .25, .5, .75, 1))]}
    shared = {}
    for ref, ch in own.items():
        for k in ch:
            shared.setdefault(k, []).append(ref)
    for k, refs in shared.items():
        f = fields[k]
        if len(refs) > 1 and not (f["null"] or f["array"]):
            raise AssertionError(f"{', '.join(refs)} all land in {f['name']}, a field for one input")
    taken = list(axes.values())
    assert len({a["field"] for a in taken}) == len(taken), "two axes land in one field"
    return {"idle": idle, "own": own, "axes": axes, "shared": shared, "names": names}


def expected(sp: dict, cal: dict, state: dict) -> dict:
    """field index -> (lo, hi) the report must show for a held physical state (None: any in-range value)."""
    out = {k: (v, v) for k, v in enumerate(cal["idle"])}
    for k, refs in cal["shared"].items():
        on = [r for r in refs if r in state["pressed"]]
        if len(on) == 1:
            out[k] = (cal["own"][on[0]][k],) * 2
        elif len(on) > 1:
            out[k] = None
    for pin, ax in cal["axes"].items():
        v = _interp(ax["curve"], state["volts"][pin])
        out[ax["field"]] = (math.floor(v) - TOL, math.ceil(v) + TOL)
    return out


def _interp(curve, x):
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else y0
    return curve[0][1] if x < curve[0][0] else curve[-1][1]


def _diff(names, a, b) -> str:
    if b is None:
        return "no report"
    return ", ".join(f"{names[k]} {a[k]} -> {b[k]}" for k in range(len(a)) if a[k] != b[k]) or "same"


def check_obs(sp: dict, cal: dict, state: dict, ob: dict, where: str) -> None:
    """One observation against the model: the descriptor, each input's field, the PWM caps and
    the contracts."""
    rep = ob["report"]
    assert rep is not None, f"{where}: no report seen"
    bad = H.violations(sp["fields"], rep)
    assert not bad, f"{where}: report breaks its descriptor: {'; '.join(bad)}"
    vals = H.decode(sp["fields"], rep)
    for k, rng in expected(sp, cal, state).items():
        if rng is not None and not rng[0] <= vals[k] <= rng[1]:
            want = rng[0] if rng[0] == rng[1] else f"{rng[0]}..{rng[1]}"
            raise AssertionError(f"{where}: {cal['names'][k]} = {vals[k]}, expected {want} "
                                 f"(held: {sorted(state['pressed']) or 'nothing'})")
    for pin, duty in ob["pwm"].items():
        cap = sp["pwm"][pin]["cap"]
        assert duty <= cap + 1e-9, f"{where}: {pin} PWM duty {duty:.3f} is over its cap {cap}"
    for r in sp["rules"]:
        if all(i in state["pressed"] for i in r["inputs"]):
            out = r["output"]
            if out in ob["pwm"]:
                want = sp["pwm"][out]["cap"] if r["value"].lower() == "max" else float(r["value"])
                assert abs(ob["pwm"][out] - want) <= 0.01, f"{where}: {r['text']}: {out} duty is {ob['pwm'][out]:.3f}"
            else:
                k = cal["names"].index(out) if out in cal["names"] else None
                if k is None:
                    raise Missing(f"{r['text']}: no output {out!r} (a PWM pin or a report field)")
                assert vals[k] == float(r["value"]), f"{where}: {r['text']}: {out} is {vals[k]}"


def check_between(sp: dict, cal: dict, before: dict, after: dict, ob: dict, where: str) -> None:
    """Every report sent during one step: each field holds its value from before the step or its
    value after it, and changes at most once (no flicker from contact bounce, nothing from a glitch
    shorter than the debounce: for a glitch, before and after are the same)."""
    eb, ea = expected(sp, cal, before), expected(sp, cal, after)
    seq = [_fields_of(sp, r) for r in ob.get("seen", []) if r is not None]
    for k in range(len(cal["idle"])):
        if eb[k] is None or ea[k] is None:
            continue
        ok = lambda v: eb[k][0] <= v <= eb[k][1] or ea[k][0] <= v <= ea[k][1]     # noqa: E731
        vals = [v[k] for v in seq]
        stray = [v for v in vals if not ok(v)]
        flips = sum(1 for x, y in zip(vals, vals[1:]) if ok(x) and ok(y) and
                    (eb[k][0] <= x <= eb[k][1]) != (eb[k][0] <= y <= eb[k][1]))
        assert not stray and flips <= 1, (
            f"{where}: {cal['names'][k]} went {' -> '.join(map(str, _runs(vals)))} during the step "
            f"(before {_rng(eb[k])}, after {_rng(ea[k])}): "
            + ("a glitch or bounce got through the debounce" if flips > 1 or eb[k] == ea[k] else "a value it never had"))


def _runs(vals):
    return [v for i, v in enumerate(vals) if i == 0 or vals[i - 1] != v]


def _rng(r):
    return r[0] if r[0] == r[1] else f"{r[0]}..{r[1]}"


def check_history(sp, cal, hist, obs, layer) -> None:
    states = [held(sp)] + physical(sp, hist)
    for i, ob in enumerate(obs):
        where = f"{layer} step {i + 1} {hist[i]}"
        check_between(sp, cal, states[i], states[i + 1], ob, where)
        check_obs(sp, cal, states[i + 1], ob, where)


def pin_setup(sp: dict, regs: dict, reset: dict | None) -> None:
    """After setup every pin in the pin map has its mode and pull, and every other pin is as it
    was at reset (setup touched nothing it does not own). reset None: the PC mock's cleared registers."""
    bad, reset = [], reset or {}
    for port, base in sp["ports"].items():
        moder, pupdr = regs[base + GPIO["MODER"]], regs[base + GPIO["PUPDR"]]
        for n in range(16):
            pin = f"P{port}{n}"
            m, p = moder >> 2 * n & 3, pupdr >> 2 * n & 3
            d = sp["pins"].get(pin)
            if d is not None and not NO_MODE.match(d.get("function") or ""):
                want = _pin_dir(d)
                if want in MODE and m != MODE[want]:
                    bad.append(f"{pin} ({d.get('label')}) mode {m}, the pin map wants {MODE[want]} ({want})")
                if PULL.get(d.get("pull")) != p:
                    bad.append(f"{pin} ({d.get('label')}) pull {p}, the pin map wants {PULL.get(d.get('pull'))}")
            elif d is None:
                rm, rp = reset.get(base + GPIO["MODER"], 0) >> 2 * n & 3, reset.get(base + GPIO["PUPDR"], 0) >> 2 * n & 3
                if (m, p) != (rm, rp):
                    bad.append(f"{pin} is not in the pin map but setup changed it: mode {rm}->{m}, pull {rp}->{p}")
    assert not bad, "; ".join(bad[:8])


def _pin_dir(d: dict) -> str:
    return "analog" if ADC_FN.match(d.get("function") or "") else d["dir"]


def _fields_of(sp: dict, rep: bytes) -> list:
    return H.decode(sp["fields"], rep)


# ----------------------------------------------------------------------------- running properties
def _run(results: list, name: str, template: str, layer: str, catches: str, fn, skip: str | None = None,
         partly: str | None = None) -> None:
    """Run one property; a failure keeps the template, seed and (shrunk) case the template names.
    skip: why it can't be checked at all (not run). partly: what it leaves out; a failure still counts,
    but without one it isn't passed."""
    row = {"name": name, "template": template, "layer": layer, "catches": catches}
    try:
        if skip:
            raise Missing(skip)
        row.update(passed=True, cases=fn())
        if partly:
            row.update(passed=None, missing=f"partly checked: {partly}")
    except Missing as e:
        row.update(passed=None, missing=f"not checked: {e}")
    except P.PropertyFailure as e:
        if isinstance(e.__cause__, Missing):       # a template names whatever a case raised
            row.update(passed=None, missing=f"not checked: {e.__cause__}")
        else:
            row.update(passed=False, failure=str(e))
    except AssertionError as e:
        row.update(passed=False, failure=str(e))
    results.append(row)


def _why_unread(sp: dict, rule: dict) -> str | None:
    """Why the output a tw-rule names can't be compared with its value, or None when it can."""
    out, value = rule["output"], str(rule["value"])
    if out in sp["pwm"]:
        return None
    if out in sp["no_pwm"]:
        return sp["no_pwm"][out]
    if out not in [f["name"] for f in sp["fields"]]:
        return f"{rule['text'].strip()}: no output {out!r} (a PWM pin with a pwm_max, or a report field)"
    return f"{rule['text'].strip()}: 'max' is for a PWM pin, not a report field" if value.lower() == "max" else None


def _readable(sp: dict) -> tuple[dict, str | None]:
    """The spec with only the tw-rules whose output can be read (the others have a row of their own), so that one of
    them never ends a property before it reaches a real fault; and what a property over all of it leaves out."""
    why = {id(r): _why_unread(sp, r) for r in sp["rules"]}
    left = dict.fromkeys([*sp["no_pwm"].values(), *(w for w in why.values() if w)])
    return {**sp, "rules": [r for r in sp["rules"] if not why[id(r)]]}, "; ".join(left) or None


def _portless(sp: dict) -> str | None:
    """The pins of the pin map that a check of the pins' registers leaves out: their port has no address."""
    pins = [p for p in sorted(sp["pins"]) if re.fullmatch(r"P[A-K]\d+", p) and p[1] not in sp["ports"]]
    return f"{', '.join(pins)}: Renode's CPU file has no address for the port" if pins else None

def _pwm_rows(res: list, sp: dict, layer: str, name: str) -> None:
    """A not-checked row for each capped PWM pin whose timer can't be read."""
    for pin, why in sp["no_pwm"].items():
        cap = float(sp["fw"]["pwm_max"][pin])
        _run(res, name.format(pin=pin, cap=cap), "bounded", layer,
             "a duty over the cap", None, skip=why)


def logic_layer(sp: dict, reset: dict | None, seeds=LOGIC_SEEDS, lib=None) -> tuple[list, dict | None]:
    """The firmware's own C on this PC: every property the templates can state about it."""
    L = lib or host_build(sp)
    res, layer = [], "logic"
    new = lambda: Host(sp, L, reset)                                    # noqa: E731
    btns = [b["ref"] for b in sp["buttons"]]
    # every property drives the buttons, so none runs when their pins' addresses aren't known
    gap, no_regs = sp["no_pins"], sp["no_pins"] or sp["no_regs"]
    cal_hist = calibration(sp)
    cal_obs = None if gap else new().run(cal_hist)
    cal = None
    no_pwm, no_port = "; ".join(sp["no_pwm"].values()) or None, _portless(sp)
    unset = "; ".join(w for w in (no_port, no_pwm) if w) or None
    seen, left_out = _readable(sp)
    prop = functools.partial(_run, res, skip=gap)

    def found():
        nonlocal cal
        cal = learn(sp, cal_hist, cal_obs)
        return list(cal["own"]) + list(cal["axes"])
    prop("every input has a field of its own, and release clears it", "nothing_lost", layer,
         "a button or stick the firmware never reads, two buttons on one bit, an axis wired to the wrong field",
         lambda: P.nothing_lost(lambda _: found(), lambda r: None, seeds=[0],
                                expected=lambda _: btns + [a["pin"] for a in sp["axes"]]))
    if cal is None and not gap:
        return res, None

    def step_real(h, st):
        h.last = h.apply(st)
        return None

    def step_model(m, st):
        m["before"] = {k: (set(v) if isinstance(v, set) else dict(v) if isinstance(v, dict) else v)
                       for k, v in m.items() if k != "before"}
        hold(sp, m, st)
        return None
    steps = [P.Step("step", lambda r: (history(sp, r, (1, 1), output=True)[0],), step_real, step_model, compare=False)]

    def agree(h, m):
        check_between(sp, cal, m["before"], m, h.last, "logic")
        check_obs(seen, cal, m, h.last, "logic")
    prop("reports follow what is held (debounce, bounce, glitches, sticks, host output)", "stateful", layer,
         "a press lost or invented, a glitch shorter than the debounce getting through, release not clearing, "
         "one input moving another's field, a stick off its curve, PWM over its cap, a tw-rule broken",
         lambda: P.stateful(new, lambda: held(sp), steps, length=(4, 20), agree=agree, seeds=seeds), partly=left_out)
    prop("every report fits the HID descriptor", "postcondition", layer,
         "a value outside its field's logical range, a report of the wrong length",
         lambda: P.postcondition(lambda h: new().run(h), lambda r: history(sp, r, output=True),
                                 lambda h, obs: not any(H.violations(sp["fields"], o["report"]) for o in obs),
                                 seeds=seeds))

    def press_one(r):                          # a history, then some buttons held, then one more pressed
        h = history(sp, r)
        h += [("press", b, 0) for b in r.sample(btns, r.randint(0, len(btns) - 1))]
        free = [b for b in btns if b not in physical(sp, h)[-1]["pressed"]]
        return (h, r.choice(free)) if free else P.SKIP

    def fields_after(case):
        h, b = case
        return _fields_of(sp, (new().run(h) or [{"report": new().tick(SETTLE_MS)}])[-1]["report"]), b

    def only_own(before, after):
        (f0, b), (f1, _) = before, after
        moved = {k for k in range(len(f0)) if f0[k] != f1[k]}
        extra = moved - set(cal["own"][b])
        assert not extra, f"pressing {b} also changed {sorted(cal['names'][k] for k in extra)}"
        lost = [cal["names"][k] for k, v in cal["own"][b].items() if len(cal["shared"][k]) == 1 and f1[k] != v]
        assert not lost, f"pressing {b} with others held did not set {lost}"
        return True
    prop("pressing one button changes only its own field", "metamorphic", layer,
         "a press that sets another button's bit, moves an axis or clears a held button, or is lost "
         "while others are held",
         lambda: P.metamorphic(fields_after, press_one, change=lambda c: (c[0] + [("press", c[1], 0)], c[1]),
                               expect=only_own, seeds=seeds))

    for a in sp["axes"]:
        k, curve = (cal["axes"][a["pin"]]["field"], cal["axes"][a["pin"]]["curve"]) if cal else (0, [(0, 0)])
        sign = 1 if curve[-1][1] >= curve[0][1] else -1

        def axis(v, pin=a["pin"], k=k, sign=sign):
            return sign * _fields_of(sp, new().apply(("adc", pin, v))["report"])[k]
        prop(f"{a['label']} ({a['pin']}) moves its axis one way only", "monotonic", layer,
             "a stick that folds back or wraps at an end (overflow in scaling, a sign error)",
             lambda axis=axis: P.monotonic(axis, lambda r: tuple(sorted((r.uniform(0, sp["vref"]), r.choice(
                 [0.0, sp["vref"], r.uniform(0, sp["vref"])])))), seeds=range(24)))

    for pin, d in sp["pwm"].items():
        def peak(h, pin=pin):
            return max([o["pwm"][pin] for o in new().run(h)] or [0])
        prop(f"{pin} PWM stays under its cap of {d['cap']:.0%}", "bounded", layer,
             "a duty over the cap from the host, a button combination or an overflow",
             lambda peak=peak, d=d: P.bounded(peak, lambda r: history(sp, r, output=True) + [("all", True, 0)],
                                              hi=lambda h: d["cap"] + 1e-9, seeds=seeds))
        if sp["out_max"]:
            def duty(level, pin=pin):
                return new().apply(("out", level, 0))["pwm"][pin]
            prop(f"{pin} PWM rises with the host's level", "monotonic", layer,
                 "a level that wraps (a larger request giving less), a cap applied as a modulo",
                 lambda duty=duty: P.monotonic(duty, lambda r: tuple(sorted((r.randint(0, sp["out_max"]),
                                                                              r.randint(0, sp["out_max"])))),
                                               seeds=range(24)))

    _pwm_rows(res, sp, layer, "{pin} PWM stays under its cap of {cap:.0%}")
    if sp["out_max"]:
        for pin, why in sp["no_pwm"].items():
            prop(f"{pin} PWM rises with the host's level", "monotonic", layer, "a level that wraps", None, skip=why)

    cfg = config_addrs(sp)
    regs = lambda h: {a: L.tw_mock_get(a) for a in cfg}                 # noqa: E731

    def setup_after(hist):
        x = new()
        x.run(hist)
        return x
    prop("running setup again changes no pin, timer or PWM setting", "idempotent_in_place", layer,
         "setup that toggles a bit, ORs into a register twice, or depends on what ran before",
         lambda: P.idempotent_in_place(lambda x: L.tw_setup(), lambda r: setup_after(history(sp, r, output=True)),
                                       observe=regs, same_result=False, seeds=seeds),
         skip=no_regs, partly=unset)
    prop("nothing after setup touches a pin, timer or PWM setting", "postcondition", layer,
         "a loop that re-configures a pin, a PWM write that also changes the timer's mode or period",
         lambda: P.postcondition(lambda h: (regs(new()), regs(setup_after(h))), lambda r: history(sp, r, output=True),
                                 lambda h, ab: ab[0] == ab[1] or _cfg_diff(sp, *ab), seeds=seeds),
         skip=no_regs, partly=unset)
    prop("after setup every pin matches the pin map, and pins not in it are untouched", "postcondition",
         layer, "a pin left as input that should be analog or alternate, a missing pull-up, a pin "
         "the map does not use changed by setup",
         lambda: P.postcondition(lambda _: regs(new()), lambda r: 0,
                                 lambda _, rg: pin_setup(sp, rg, reset) or True, seeds=[0]), skip=no_regs,
         partly=no_port)
    prop("the same inputs give the same reports", "deterministic", layer,
         "state that leaks between runs (an uninitialised counter, a static not reset)",
         lambda: P.deterministic(lambda h: [(o["report"], o["pwm"]) for o in new().run(h)],
                                 lambda r: history(sp, r, output=True), seeds=range(20)))

    def end(presses):
        x = new()
        for p in presses:
            x.apply(p)
        return x.apply(("adc", sp["axes"][0]["pin"], sp["vref"] / 2))["report"] if sp["axes"] else x.tick(SETTLE_MS)
    if len(btns) >= 2:
        prop("pressing several buttons in any order ends the same", "order_independent", layer,
             "a press read only when another is or is not held, a combination that latches",
             lambda: P.order_independent(end, lambda r: [("press", b, r.randint(0, 2)) for b in
                                                         r.sample(btns, r.randint(2, min(5, len(btns))))], seeds=seeds))
    else:
        sp["not_generated"].append("order of presses: fewer than two buttons")

    def hostile(r):
        x = new()
        for _ in range(r.randint(5, 40)):
            for a in sp["axes"]:
                x.adc[a["channel"]] = r.choice([0, 0xFFF, 0x1000, 0xFFFF, r.randint(0, 0xFFFF)])
            for base in sp["ports"].values():
                L.tw_mock_set(base + GPIO["IDR"], r.getrandbits(16))
            if sp["out_max"] and r.random() < 0.3:
                L.tw_output(bytes([r.getrandbits(8)]), 1)
            rep = x.tick(r.randint(1, 8))
            bad = H.violations(sp["fields"], rep)
            assert not bad, f"after hostile input: {'; '.join(bad)}"
            for pin, d in sp["pwm"].items():
                assert x.pwm()[pin] <= d["cap"] + 1e-9, f"{pin} duty {x.pwm()[pin]:.3f} over its cap"
        return True
    prop("out-of-range ADC codes, random pin levels and host bytes stay in range", "never_crashes", layer,
         "an ADC code over 12 bits wrapping a stick, a table read past its end, an uncapped host byte",
         lambda: P.never_crashes(lambda r: hostile(r), lambda r: random.Random(r.random()), seeds=seeds),
         partly=no_pwm)

    def do_press(x, b):
        x.apply(("press", b, 0))
        return b

    def undo_press(x, b):
        x.apply(("release", b, 0))

    def snap(x):
        return bytes(x.rep[:H.report_bytes(sp["fields"])]), x.pwm(), regs(x)

    def state_free(r):
        h = history(sp, r)
        x = new()
        x.run(h)
        free = [b for b in btns if b not in x.pressed]
        return (x, r.choice(free)) if free else P.SKIP
    prop("press then release puts the report back", "undoes", layer,
         "a release that does not clear the bit (a latch), a press that changes something release leaves",
         lambda: P.undoes(do_press, undo_press, state_free, snapshot=snap, seeds=seeds))

    for r in sp["rules"]:
        def rule(h, r=r):
            x, st = new(), held(sp)
            for step in h + [("press", i, 0) for i in r["inputs"]]:
                ob = x.apply(step)
                hold(sp, st, step)
            check_obs(seen, cal, st, ob, f"logic, {r['text'].strip()}")
            return True
        prop(f"contract: {r['text'].strip()}", "postcondition", layer,
             "the board behaviour the firmware's own annotation promises, under any other input",
             lambda rule=rule: P.postcondition(lambda h: h, lambda rr: history(sp, rr, output=True),
                                               lambda h, _: rule(h), seeds=range(30)),
             skip=gap or _why_unread(sp, r))
    res += pin_helper_props(sp, L, new, regs)
    return res, cal


def _cfg_diff(sp: dict, a: dict, b: dict) -> bool:
    names = {base + o: f"GPIO{p}_{r}" for p, base in sp["ports"].items() for r, o in GPIO.items()}
    for pin, d in sp["pwm"].items():
        names.update({d["timer"] + o: f"{pin} timer {r}" for r, o in TIM.items()})
    if sp["adc"] is not None:
        names.update({sp["adc"] + o: f"ADC_{r}" for r, o in ADC_F0.items()})
    ch = [f"{names.get(k, hex(k))} {a[k]:#x} -> {b[k]:#x}" for k in a if a[k] != b[k]]
    raise AssertionError("changed after setup: " + "; ".join(ch))


# the pin helpers: each writes one field of one register for one pin
HELPER_FIELD = {"mode": ("MODER", 2), "pull": ("PUPDR", 2), "af": (None, 4)}


def _field_addr(base, kind, pin):
    reg, width = HELPER_FIELD[kind]
    if reg is None:
        reg = "AFRL" if pin < 8 else "AFRH"
    return base + GPIO[reg], width * (pin % 8 if kind == "af" else pin), width


def pin_helper_props(sp: dict, L, new, regs) -> list:
    """The firmware's own pin helpers (intent firmware.pin_helpers): one call sets one field of one
    pin, the same call twice is the call once, calls on different pins commute, and setting a field
    back restores the registers."""
    helpers = sp["fw"].get("pin_helpers") or {}
    res, layer = [], "logic"
    if not helpers:
        sp["not_generated"].append("pin helper isolation: intent firmware.pin_helpers names no helpers "
                                   "(mode, pull, af), so they are only checked through setup")
        return res
    skip = sp["no_pins"] or sp["no_regs"]
    fns = {}
    for kind, name in helpers.items():
        if kind not in HELPER_FIELD:
            raise Missing(f"firmware.pin_helpers: {kind!r} is not one of {sorted(HELPER_FIELD)}")
        f = getattr(L, name, None)
        if f is None:
            raise Missing(f"firmware.pin_helpers.{kind}: the host build has no {name}()")
        f.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        fns[kind] = f
    ports = sorted(sp["ports"].items())

    def call(r):
        kind = r.choice(sorted(fns))
        port, base = r.choice(ports)
        return kind, port, base, r.randrange(16), r.randrange(1 << HELPER_FIELD[kind][1])

    def apply(x, c):
        kind, _, base, pin, v = c
        fns[kind](base, pin, v)
        return x

    def fresh(r):
        x = new()
        for _ in range(r.randint(0, 6)):
            apply(x, call(r))
        return x, call(r)

    def isolated(case):
        x, c = case
        before = regs(x)
        apply(x, c)
        after = regs(x)
        kind, port, base, pin, v = c
        own = {}                                       # register -> this pin's bits in it
        for k in HELPER_FIELD:
            a, sh, w = _field_addr(base, k, pin)
            own[a] = own.get(a, 0) | ((1 << w) - 1) << sh
        bad = [f"{a:#x}: {before[a]:#010x} -> {after[a]:#010x}" for a in before
               if (before[a] ^ after[a]) & ~own.get(a, 0)]
        assert not bad, f"{kind} P{port}{pin} = {v} changed other pins or registers: {'; '.join(bad)}"
        addr, shift, width = _field_addr(base, kind, pin)
        got = (after[addr] >> shift) & ((1 << width) - 1)
        assert got == v, f"{kind} P{port}{pin} = {v} left its field at {got}"
        return True
    _run(res, "a pin helper changes only its own pin's field", "postcondition", layer,
         "a shift by the wrong width, a mask that clears the neighbouring pin, writing AFRL for pins 8..15 "
         "(the helper may also set its own pin's other fields, as an AF helper sets the mode)",
         lambda: P.postcondition(lambda c: c, fresh, lambda c, _: isolated(c), seeds=range(200)), skip=skip)
    _run(res, "a pin helper called twice is the helper called once", "idempotent_in_place", layer,
         "a helper that ORs or toggles instead of setting the field",
         lambda: P.idempotent_in_place(lambda c: apply(*c) and None, fresh, observe=lambda c: regs(c[0]),
                                       same_result=False, seeds=range(100)), skip=skip)

    def two(r):
        a, b = call(r), call(r)
        while (b[1], b[3]) == (a[1], a[3]):
            b = call(r)
        return [a, b]

    def setting(calls):
        x = new()
        for c in calls:
            apply(x, c)
        return tuple(sorted(regs(x).items()))
    _run(res, "helpers on different pins give the same registers in either order", "order_independent", layer,
         "a read-modify-write that loses the other pin's change",
         lambda: P.order_independent(setting, two, seeds=range(100)), skip=skip)

    order = [k for k in ("af", "pull", "mode") if k in fns]    # an AF helper may set the mode: mode last

    def do(x, c):
        kind, _, base, pin, v = c
        old = {}
        for k in order:
            addr, shift, width = _field_addr(base, k, pin)
            old[k] = (L.tw_mock_get(addr) >> shift) & ((1 << width) - 1)
        apply(x, c)
        return base, pin, old

    def undo(x, receipt):
        base, pin, old = receipt
        for k in order:
            fns[k](base, pin, old[k])
    _run(res, "setting a pin's fields back restores every register", "undoes", layer,
         "a helper that cannot clear a bit it set (OR without the mask)",
         lambda: P.undoes(do, undo, fresh, snapshot=lambda x: regs(x), seeds=range(100)), skip=skip)
    return res


# ----------------------------------------------------------------------------- the embedded layer
def _match(sp: dict, a: dict, b: dict) -> bool:
    """Two observations agree: every field equal (an axis within TOL: ADC rounding), PWM within 1 %."""
    if a["report"] is None or b["report"] is None:
        return a["report"] == b["report"]
    fa, fb = _fields_of(sp, a["report"]), _fields_of(sp, b["report"])
    axis_k = {k for k, f in enumerate(sp["fields"]) if f["size"] > 4 and not f["const"]}
    for k in range(len(fa)):
        if abs(fa[k] - fb[k]) > (TOL if k in axis_k else 0):
            return False
    return all(abs(a["pwm"][p] - b["pwm"][p]) <= 0.01 for p in a["pwm"])


def embedded_layer(sp: dict, cases: int = EMBEDDED_CASES, shrink_runs: int = SHRINK_RUNS,
                   logic_lib: ctypes.CDLL | None = None) -> tuple[list, dict]:
    """The real ELF in Renode: one run holding calibration and `cases` random histories (each from
    rest), with the registers read at reset, after setup and at the end. A failing history is
    re-run alone and shrunk (at most `shrink_runs` more runs). Returns (results, the run's reset
    register values, for the logic layer's untouched-pin check)."""
    res, layer = [], "embedded"
    no_pwm, no_port = "; ".join(sp["no_pwm"].values()) or None, _portless(sp)
    unset = "; ".join(w for w in (no_port, no_pwm) if w) or None
    seen, left_out = _readable(sp)
    rest = [("all", False, 0)] + [("adc", a["pin"], sp["vref"] / 2) for a in sp["axes"]]
    rng = [random.Random(P._seed_offset() + s) for s in range(cases)]
    hists = [history(sp, r, (6, 14)) for r in rng]
    cal_h = calibration(sp)
    full, spans = list(cal_h), []
    for h in hists:
        spans.append((len(full) + len(rest), len(full) + len(rest) + len(h)))
        full += rest + h
    snap = config_addrs(sp, chip=True)
    run = renode_run(sp, full, snap)
    obs = run["obs"]
    cal = None

    def found():
        nonlocal cal
        cal = learn(sp, cal_h, obs[:len(cal_h)])
        return list(cal["own"]) + list(cal["axes"])
    btns = [b["ref"] for b in sp["buttons"]]
    _run(res, "every input has a field of its own, and release clears it", "nothing_lost", layer,
         "a pin the real firmware never reads (wrong port clock, wrong pin mode), two buttons on one bit",
         lambda: P.nothing_lost(lambda _: found(), lambda r: None, seeds=[0],
                                expected=lambda _: btns + [a["pin"] for a in sp["axes"]]))
    if cal is None:
        return res, run["reset"]
    states = physical(sp, full)
    replays = 0

    def alone(h):                              # re-run one history on a fresh chip (a shrink step)
        nonlocal replays
        replays += 1
        o = renode_run(sp, rest + h)["obs"][len(rest):]
        check_history(seen, cal, h, o, layer)

    def case(i):
        a, b = spans[i]
        try:
            for j in range(a, b):
                where = f"embedded history {i} step {j - a + 1} {full[j]}"
                check_between(sp, cal, states[j - 1], states[j], obs[j], where)
                check_obs(seen, cal, states[j], obs[j], where)
        except AssertionError as e:
            def fails(h):
                if replays >= shrink_runs:
                    raise RuntimeError("shrink budget spent")
                try:
                    alone(h)
                except AssertionError:
                    return True
                return False
            if shrink_runs <= 0:
                raise AssertionError(f"{e}\n  history (not shrunk): {hists[i]}") from e
            small = P.shrink(hists[i], fails, budget=shrink_runs)
            raise AssertionError(f"{e}\n  shrunk to {len(small)} of {len(hists[i])} steps "
                                 f"({replays} chip runs): {small}") from e
        return True
    _run(res, "reports on the chip follow what is held (debounce, bounce, glitches, sticks)", "for_all", layer,
         "timing the PC build can't show: a debounce stretched or cut by the UART print, a pin read on the "
         "wrong port, an ADC channel swapped, the rumble timer misconfigured",
         lambda: P.for_all(lambda r, it=iter(range(cases)): next(it), case, seeds=range(cases)), partly=left_out)
    if logic_lib is not None:
        def logic(_):
            return Host(sp, logic_lib, run["reset"]).run(full)
        _run(res, "the chip gives what the PC build gives, step by step", "matches_reference", layer,
             "a difference between the PC build and the chip: compiler, register access, startup code, "
             "an interrupt that changes state, the ADC conversion",
             lambda: P.matches_reference(lambda _: obs, logic, lambda r: 0, seeds=[0],
                                         eq=lambda a, b: _first_mismatch(sp, full, a, b)),
             skip=sp["no_pins"], partly=no_pwm)
    _run(res, "after boot every pin matches the pin map, and pins not in it are untouched", "postcondition",
         layer, "the real setup missing a pin, the GPIO clock off for a port (writes lost), a pull wrong",
         lambda: P.postcondition(lambda _: run["boot"], lambda r: 0,
                                 lambda _, rg: pin_setup(sp, rg, run["reset"]) or True, seeds=[0]), skip=sp["no_regs"],
         partly=no_port)
    _run(res, "nothing after boot touches a pin, timer or PWM setting", "postcondition", layer,
         "a register snapshot after the run that differs from the one after boot: a pin re-configured, the "
         "timer's mode or period changed while running",
         lambda: P.postcondition(lambda _: (run["boot"], run["end"]), lambda r: 0,
                                 lambda _, ab: ab[0] == ab[1] or _cfg_diff(sp, *ab), seeds=[0]),
         skip=sp["no_regs"], partly=unset)
    for pin, d in sp["pwm"].items():
        _run(res, f"{pin} PWM on the chip stays under its cap of {d['cap']:.0%}", "bounded", layer,
             "a duty over the cap in the real timer registers (prescaler, period or compare wrong)",
             lambda pin=pin, d=d: P.bounded(lambda _: max(o["pwm"][pin] for o in obs), lambda r: 0,
                                            hi=lambda _: d["cap"] + 1e-9, seeds=[0]))
    _pwm_rows(res, sp, layer, "{pin} PWM on the chip stays under its cap of {cap:.0%}")
    runs = iter([run])   # deterministic calls this twice: the run above, then a fresh one

    def rerun(_):
        r = next(runs, None) or renode_run(sp, full, snap)
        return [(o["report"], round(o["pwm"].get(p, 0), 4)) for o in r["obs"] for p in sp["pwm"] or [None]]
    _run(res, "the same events on the chip give the same reports", "deterministic", layer,
         "behaviour that depends on something other than the inputs: uninitialised RAM, a race with an "
         "interrupt, a timing-dependent read",
         lambda: P.deterministic(rerun, lambda r: 0, seeds=[0]))
    return res, run["reset"]


def _first_mismatch(sp, full, a, b) -> bool:
    for i, (x, y) in enumerate(zip(a, b)):
        if not _match(sp, x, y):
            raise AssertionError(f"step {i + 1} {full[i]}: the chip reported {x['report'] and x['report'].hex(' ')} "
                                 f"PWM {x['pwm']}, the PC build {y['report'] and y['report'].hex(' ')} PWM {y['pwm']}")
    assert len(a) == len(b), f"{len(a)} observations on the chip, {len(b)} on the PC"
    return True
