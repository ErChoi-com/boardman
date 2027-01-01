"""Whole-board co-simulation: the circuit in ngspice and the firmware in Renode, run in lockstep.

A stick pushed to 30 % moves a pot's wiper in ngspice; the RC filter on the wiper settles; the pin's
voltage goes to the ADC of the chip Renode runs; the firmware reads it, puts it in its report and
prints the report; the rumble level the firmware sets comes back out as a PWM on a timer pin, which
ngspice switches into the motor's MOSFET, and the motor's current pulls on the 5 V and 3.3 V rails.

Neither simulator's time model changes. An orchestrator alternates fixed slices of virtual time:

    ngspice  [t, t+dt]  with the pins driven as the firmware left them at t (GPIO levels, pulls,
                        a PWM as a PULSE source: its edges are simulated, not averaged)
    Renode   [t, t+dt]  with the inputs ngspice ended the slice on (pin levels through Schmitt
                        thresholds, ADC voltages scaled to the ADC's reference)

so each side sees the other one slice late. The slice is chosen from the firmware's own tick (half
of it by default) and can be set; `measure_slices` reports what a slice size costs and gains.

What is modelled comes from the schematic (KiCad's netlist) and the Renode plan (bench.plan_bench).
Figures a schematic doesn't carry (a motor's winding, the USB host's cable, an LDO's PSRR) are
stand-ins from typical datasheets, listed in STANDINS and in every Board's `standins`, so a result
can be traced to them. What can't be co-simulated is listed in NOT_MODELLED.
"""
from __future__ import annotations

import json
import math
import random
import re
import struct
import time
import zlib
from pathlib import Path

from . import bench as B
from ..checks.check_voltages import _rail_volts
from .peers import HidHost
from .cosim_spice import SpiceError, Stepper
from .firmware import _ground as is_ground, p_channel
from ..calc import regulator_name
from ..checks import simulate as SIM
from ..sch.netlist import parts_and_nets

# ----------------------------------------------------------------------------- stand-in figures
STANDINS = {
    "usb_host_volts": (5.0, 4.75, 5.25, "USB 2.0 port voltage at the host connector (nominal, min, max)"),
    "usb_cable_ohms": (0.2, 0.1, 0.3, "VBUS + GND round trip of a 1 m USB cable"),
    "usb_cable_henry": (1e-6, 0.5e-6, 1.5e-6, "VBUS loop inductance of a 1 m USB cable"),
    "polyfuse_ohms": (0.5, 0.25, 1.0, "polyfuse resistance at room temperature, untripped"),
    "motor_ohms": (20.0, 16.0, 24.0, "10 mm coin vibration motor (ERM) winding"),
    "motor_henry": (200e-6, 100e-6, 300e-6, "coin ERM winding inductance"),
    "motor_ke": (1.2e-3, 1.0e-3, 1.4e-3, "coin ERM back-EMF constant, V per rad/s"),
    "motor_tau": (0.03, 0.02, 0.05, "coin ERM mechanical time constant, s"),
    "mosfet_vto": (1.05, 0.7, 1.4, "logic-level N-MOSFET (AO3400A class) threshold, V"),
    "mosfet_kp": (11.0, 8.0, 14.0, "N-MOSFET transconductance, A/V^2 (about 40 mOhm at 3.3 V gate)"),
    "mosfet_ciss": (630e-12, 500e-12, 800e-12, "N-MOSFET input capacitance"),
    "mosfet_crss": (45e-12, 30e-12, 60e-12, "N-MOSFET reverse transfer capacitance"),
    "ldo_psrr_db": (40.0, 30.0, 50.0, "small LDO (XC6206 class) ripple rejection near 20 kHz"),
    "ldo_rout": (0.15, 0.1, 0.25, "LDO load regulation, ohms"),
    "ldo_iq": (1e-6, 0.5e-6, 3e-6, "LDO quiescent current"),
    "mcu_idd": (0.022, 0.018, 0.026, "STM32F0 at 48 MHz, running, A"),
    "gpio_ron": (40.0, 30.0, 60.0, "STM32 GPIO output resistance (0.4 V at 8 mA is 50 ohms)"),
    "gpio_pull_ohms": (40e3, 25e3, 55e3, "STM32 internal pull-up / pull-down"),
    "pin_farad": (5e-12, 5e-12, 5e-12, "pin capacitance"),
    "switch_ohms": (0.1, 0.05, 0.2, "tact switch contact resistance"),
    "switch_bounce_s": (0.0, 0.0, 0.003, "tact switch bounce: none nominally, up to 3 ms in seeded cases"),
    "pot_end_ohms": (0.01, 0.005, 0.02, "thumbstick pot end resistance, as a share of the track"),
    "ferrite_ohms": (0.2, 0.05, 0.6, "ferrite bead's DC resistance (what it does at high frequency is left out)"),
}
LATER_STANDINS = ("ferrite_ohms",)     # added since: drawn apart, or every seed's part values would move
TOLERANCE = {"R": 0.01, "C": 0.10, "L": 0.20, "pot": 0.20}   # JLCPCB basic-part classes; pots are +-20 %
NO_LOAD = "a connector or protection part: carries no load at these levels"
INSTRUMENT_OHMS = 50.0          # of a source on the bench that someone puts on a net, as a signal generator's
LINK_OHMS = 1e-3                # a 0 ohm link
ZENER_VOLTS = re.compile(r"(?:^|[^\d.])(\d{1,3})(?:V(\d+)|(\.\d+)?\s*V(?![\d]))|[ABCD](\d{1,3})V?$", re.I)   # BZT52C3V3, 5.1V, C5V6; C12
LED_VF = {"red": 1.8, "orange": 1.9, "yellow": 1.9, "green": 2.2, "blue": 2.9, "white": 2.9}  # at 2 mA
SCHMITT = (0.3, 0.45, 0.398)    # STM32F0 I/O: VIL = 0.3 VDD, VIH = 0.45 VDD + 0.398 V (worst-case thresholds)
IO_FIGURES = {"mcu_idd": "idd_amp", "gpio_ron": "ron_ohms", "gpio_pull_ohms": "pull_up_ohms", "pin_farad": "pin_farad"}
VDD_PINS = ("VDD", "VDDIO", "VCC", "VDDIO2", "IOVDD", "3V3")
VDDA_PINS = ("VDDA", "AVCC", "ADC_AVDD", "ADC_VREF")
MODULE_USB = (5.0, 200.0)       # a Pico's USB socket: volts on VBUS; ohms from 3V3 to ADC_VREF on the module
RIPPLE_SPAN = 20                # slices over which an analog input's ripple is judged
RIPPLE_MOVES = 15               # slices of them it has to move in: a level that steps now and then is no ripple
RIPPLE_TURNS = 5                # turns up or down in them from which it is too fast: 8 slices a period (4 is ten)
RIPPLE_STEP = 1 / 1024          # of the reference: swings smaller than this don't count
PWM_SAME = (0.002, 0.0015)      # a measured PWM within this (share of its frequency, duty) of the last one is that one
LINK_S = 6.0                    # seconds of the firmware alone in which a second device has to get its radio link

NOT_MODELLED = [
    "USB on a chip usb_overlay.py doesn't cover: no enumeration, polling or trip over the wire. The report "
    "is read where the firmware prints it on its debug UART, and a host's output report (rumble) is written "
    "into the firmware's variables in RAM. On a covered chip (STM32F042, STM32F072) both go over the "
    "simulated USB; its supply and cable are in the circuit, but D+ and D- are not.",
    "Renode's ADC reference is fixed at the platform's VDDA: the pin voltage is scaled by the simulated "
    "VDDA before it is handed over, which is what a ratiometric ADC sees.",
    "Each side sees the other one slice late (the slice is half the firmware's tick by default).",
    "An analog input holds its voltage for a slice: ripple with a period of only a few slices is read as noise "
    "(give slice_s a tenth of the ripple's period to see it as it is); a run where that happens says so in `noticed`.",
    "A single pulse from a pin that starts and ends inside one slice never reaches the circuit (a repeating one "
    "does, by its measured frequency and duty).",
    "A switching regulator has no model: with no USB connector and no linear regulator on the board the MCU's rail "
    "is fed directly, otherwise what it feeds has no supply (see each Board's skipped).",
    "A switch's bounce shorter than a slice reaches the firmware only as the level at the slice's end.",
    "Chips other than the MCU and the parts in this module's list (TVS arrays, headers, ESD diodes) "
    "are left out; each Board lists what it skipped and why.",
    "Temperature: everything runs at 27 C; a polyfuse never trips.",
    "A pot is an ideal linear track with end resistance; a stick's springs, dead zone and wear are not.",
    "A Zener breaks down at its nominal voltage with 5 ohm; a TVS, or a Zener whose value gives no voltage, only conducts forward.",
    "The MCU's pins are switches and pulls (40 ohm, 40 k) with 5 pF, and its supply current a fixed 22 mA, each the chip's own figure where its data has it: "
    "no I/O protection diodes, no current that changes with what the firmware does.",
    "A level change on a pin is a step at the start of a slice and a PWM edge takes 20 ns; ringing faster "
    "than that is not seen. A switch's bounce edges are on ngspice's breakpoints only the first time that "
    "switch moves (a PWL source hands ngspice no corners after its last point).",
]


def _node(net: str) -> str:
    """A net's node in ngspice, which takes neither + nor - in a name and doesn't tell upper from lower case: a name that
    loses something gets a sum of the whole one, so SENSE+ and SENSE- stay two nodes."""
    n = net.lstrip("/")
    if is_ground(n):
        return "0"
    return "n_" + re.sub(r"[^A-Za-z0-9]", "_", n).lower() + ("" if re.fullmatch("[A-Z0-9_]+", n) else f"_{zlib.crc32(n.encode()):08x}")


def _value(text: str, kind: str = "") -> float | None:
    """A part value as KiCad writes it: 10k, 4k7, 100n, 2u2, 1M (mega, as on a schematic), 1meg, 0R47.
    One reader for every check (simulate.kicad_value)."""
    return SIM.kicad_value(text, kind)


def elf_symbols(path: str) -> dict:
    """{name: (address, size)} of a 32-bit ELF's symbol table (stdlib only)."""
    data = Path(path).read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 1:
        raise ValueError(f"{path} is not a 32-bit ELF file")
    e = "<" if data[5] == 1 else ">"
    shoff, = struct.unpack_from(e + "I", data, 0x20)
    shentsize, shnum = struct.unpack_from(e + "HH", data, 0x2E)
    secs = [struct.unpack_from(e + "10I", data, shoff + i * shentsize) for i in range(shnum)]
    out = {}
    for s in secs:
        if s[1] != 2:               # SHT_SYMTAB
            continue
        strtab = secs[s[6]]
        for off in range(s[4], s[4] + s[5], 16):
            name_i, value, size, _info, _other, _shndx = struct.unpack_from(e + "IIIBBH", data, off)
            if name_i:
                end = data.index(b"\0", strtab[4] + name_i)
                out[data[strtab[4] + name_i:end].decode("latin-1")] = (value, size)
    return out


# ----------------------------------------------------------------------------- the circuit
class Board:
    """The board's circuit as ngspice lines, built from KiCad's netlist and the Renode plan.

    seed None: every part at its nominal value and every stand-in at its typical figure. A seed draws
    each part within its tolerance and each stand-in within its range, the same way every time.
    override: {ref: value text} replaces a part's value (a planted mistake, a what-if).
    instruments: nets that get a source of the bench's own, off until Cosim.put() turns it on."""

    def __init__(self, schematic: str, plan: dict, intent: dict | None = None, seed: int | None = None,
                 override: dict | None = None, standins: dict | None = None, instruments=()):
        self.schematic, self.plan, self.seed = str(schematic), plan, seed
        self.rng = random.Random(seed) if seed is not None else None
        self.parts, nets = parts_and_nets(self.schematic)
        self.override = dict(override or {})
        for given, known, what in ((self.override, self.parts, "part"), (standins or {}, STANDINS, "stand-in figure")):
            if wrong := sorted(set(given) - set(known)):
                raise KeyError(f"no {what} {', '.join(map(repr, wrong))}; there are {', '.join(sorted(known))}")
        self.intent = intent if intent is not None else _intent(self.schematic)
        self.standins = {}
        figures = {k: v[:3] for k, v in STANDINS.items()}
        for k, name in IO_FIGURES.items():      # the chip's own, where its data file has them
            if (plan.get("io") or {}).get(name):
                figures[k] = tuple(plan["io"][name])
        for k, (nom, lo, hi) in figures.items():
            v = (standins or {}).get(k)
            rng = random.Random(f"{k}{seed}") if k in LATER_STANDINS else self.rng     # a seed goes on meaning the same board
            self.standins[k] = float(v) if v is not None else (nom if self.rng is None else rng.uniform(lo, hi))
        self.values: dict = {}          # ref -> the value used (after tolerance)
        self.skipped: list = []         # (ref, why)
        self.unsure: list = []          # (ref, why): in the circuit, on a guess
        self.unconnected: list = []     # (MCU pin, why): wired on the board, not in the circuit
        self.lines: list = [".options method=gear rshunt=1e9 reltol=1e-3"]
        self.models: dict = {}
        self.sources: dict = {}         # input source element -> its value at the start
        self.pwl: set = set()           # the sources among them that are PWL (switches: bounce)
        self.save: set = set()
        self.sticks: dict = {}          # net of a wiper -> {"source", "part", "axis"}
        self.switches: dict = {}        # ref -> control source
        self.mcu_ref = plan.get("mcu")
        self.vdd = self.vdd_net = None  # the MCU's supply node and its net
        self.ldos: dict = {}            # a modelled regulator's output net -> (its input net, the input's volts, its own)
        self.vdda = None
        self.fed: set = set()           # the nodes with a source
        self.assumed: list = []         # supplies that stand for a part without a model, in words
        self.usb_out = None             # the net a module's own USB socket puts 5 V on
        self.module = False             # the MCU part is a board of its own with a regulator (a Pico)
        self.pins: dict = {}            # MCU pin -> {node, net, ...}
        self.rails = {}                 # net -> volts (from the intent)
        self.host = None                # source of the USB host's voltage
        self.currents: dict = {}        # label -> zero-volt source that measures it
        self.instruments: dict = {}     # net -> (the source that turns it on, the one that sets its volts)
        for net, v in (self.intent.get("rails") or {}).items():
            try:
                self.rails[net.lstrip("/")] = float(v.get("nom") if isinstance(v, dict) else v)
            except (TypeError, ValueError):
                pass
        for ref in sorted(self.parts, key=_ref_key):
            self._part(ref, self.parts[ref])
        if self.host is None:           # no USB connector: a bench supply where the board's power comes in
            for net, volts in self._feeds(plan.get("vcc")).items():
                self._supply(net, volts)
        elif self.module:               # a Pico makes its 3V3 itself, whatever else is plugged in
            self._supply(self.vdd_net, self.nominal(plan.get("vcc")))
        else:
            for net in (str(n).lstrip("/") for n in self.intent.get("sources") or []):          # a battery that the intent says is there
                if net in self.rails and _node(net) not in self.fed | {"0"} and any(n.lstrip("/") == net for n in nets):
                    self._supply(net, self.rails[net])
            # USB is there, but what makes the MCU's supply from it has no model (a battery charger)
            for net, volts in self._feeds(plan.get("vcc")).items():
                if _node(net) not in self.fed and (maker := self._unmodelled_maker(net)):
                    self._supply(net, volts)
                    self.assumed.append(f"{net} is held at {volts:g} V, as {maker}, which makes it, has no model")
        if self.usb_out and _node(self.usb_out) not in self.fed | {"0"}:
            self._supply(self.usb_out, MODULE_USB[0])
        for i, net in enumerate(sorted({n.lstrip("/") for n in instruments})):
            on, level, n = self._src(f"von_put{i}"), self._src(f"vset_put{i}"), _node(net)
            self.instruments[net] = (on, level)
            self.lines.append(f"Bput{i} {n} 0 I=v({on[1:]})*(v({n})-v({level[1:]}))/{INSTRUMENT_OHMS:g}")
        for net in self.rails:
            if _node(net) != "0" and any(n.lstrip("/") == net for n in nets):
                self.save.add(f"v({_node(net)})")

    def _feeds(self, vcc: float | None) -> dict:
        """{net: volts} that need a source: where the MCU's rail comes from, back through its regulators, then the
        inputs of the other regulators. An input several regulators share gets what the most demanding one needs."""
        needs: dict = {}
        for i, v, _ in self.ldos.values():
            needs[i] = max(v, needs.get(i, v))
        out: dict = {}
        if self.vdd not in (None, "0"):
            net, seen = self.vdd_net, set()
            while net in self.ldos and net not in seen:
                seen.add(net)
                net = self.ldos[net][0]
            out[net] = needs[net] if net != self.vdd_net else self.nominal(vcc)
        out.update({i: v for i, v in needs.items() if i not in self.ldos and i not in out})
        return {n: v for n, v in out.items() if _node(n) != "0"}

    def _unmodelled_maker(self, net: str) -> str | None:
        """The part left out of the circuit whose output this net is."""
        return next((ref for ref, _ in self.skipped for d in (self.parts[ref].get("pins") or {}).values() if d.get("type") == "power_out" and d["net"].lstrip("/") == net), None)

    def nominal(self, vcc: float | None) -> float:
        """The volts the MCU's rail is meant to have. vcc: the plan's, which may be no more than the chip's usual one."""
        net = self.vdd_net or ""
        return (self.rails.get(net) or (self.ldos[net][2] if net in self.ldos else None)
                or _rail_volts(net.rsplit("/", 1)[-1]) or vcc or 3.3)

    def _supply(self, net: str, volts: float):
        """A source of `volts` behind 50 mOhm on a net; the first is the one Cosim.supply() moves."""
        name = "supply" if self.host is None else f"supply_{_node(net)}"
        src, n = self._src(f"v{name}", volts), _node(net)
        self.fed.add(n)
        self.host = self.host or src
        self.lines += [f"B{name} {n}_s 0 V=v({src[1:]})", f"R{name} {n}_s {n} 0.05"]
        self.values[name] = volts

    # -- helpers
    def _draw(self, nominal: float, tol: float) -> float:
        return nominal if self.rng is None else nominal * (1 + self.rng.uniform(-tol, tol))

    def _pins(self, p: dict) -> dict:
        return {k: (x.get("name") or k, x["net"]) for k, x in (p.get("pins") or {}).items()}

    def _by_name(self, p: dict) -> dict:
        out = {}
        for _num, (name, net) in self._pins(p).items():
            out.setdefault(re.sub(r"_\{(\w+)\}", r"\1", name.upper()), net)        # V_{OUT} is VOUT
        return out

    def _src(self, name: str, value: float = 0.0, pwl: bool = False) -> str:
        """An input from the orchestrator: a PULSE source reshaped between slices (a level, a PWM),
        or for a switch a PWL one (bounce). Its node has the element's name without the V."""
        name = name.lower()
        self.sources[name] = value
        if pwl:
            self.pwl.add(name)
            self.lines.append(f"{name} {name[1:]} 0 pwl(0 0 1000 0)")
        else:
            self.lines.append(f"{name} {name[1:]} 0 pulse(0 0 0 1n 1n 500 1000)")
        return name

    # -- one part
    def _part(self, ref: str, p: dict):
        lib = (p.get("lib") or "").lower()
        value = self.override.get(ref, p.get("value") or "")
        pins = self._pins(p)
        nets = [net for _k, (_n, net) in sorted(pins.items())]
        kind = lib.split(":")[-1]
        S = self.standins
        if ref == self.mcu_ref:
            return self._mcu(ref, p)
        if not pins:
            return self.skipped.append((ref, "no pins in the netlist"))
        if p.get("dnp"):
            return self.skipped.append((ref, "not fitted (do not populate)"))
        if kind.startswith("led"):
            return self._led(ref, p, value)
        if re.fullmatch(r"r(_.*)?", kind) and "pot" not in kind and len(pins) == 2:
            v = _value(value, "R")
            if v is None:
                return self.skipped.append((ref, f"resistor value {value!r} not understood"))
            v = self._draw(v, TOLERANCE["R"]) or LINK_OHMS
            self.values[ref] = v
            return self.lines.append(f"R{ref} {_node(nets[0])} {_node(nets[1])} {v:.6g}")
        if re.fullmatch(r"c(p)?(_.*)?", kind) and len(pins) == 2:
            v = _value(value, "C")
            if not v:
                return self.skipped.append((ref, f"capacitor value {value!r} not understood"))
            v = self._draw(v, TOLERANCE["C"])
            self.values[ref] = v
            return self.lines.append(f"C{ref} {_node(nets[0])} {_node(nets[1])} {v:.6g}")
        if re.fullmatch(r"l(_.*)?", kind) and len(pins) == 2:
            v = _value(value, "L")
            if not v:
                return self.skipped.append((ref, f"inductor value {value!r} not understood"))
            v = self._draw(v, TOLERANCE["L"])
            self.values[ref] = v
            return self.lines.append(f"L{ref} {_node(nets[0])} {_node(nets[1])} {v:.6g}")
        if lib.startswith("device:polyfuse") or lib.startswith("device:fuse"):
            self.values[ref] = S["polyfuse_ohms"]
            return self.lines.append(f"R{ref} {_node(nets[0])} {_node(nets[1])} {S['polyfuse_ohms']:.6g}")
        if lib.startswith("device:ferritebead") and len(pins) == 2:
            self.values[ref] = S["ferrite_ohms"]
            return self.lines.append(f"R{ref} {_node(nets[0])} {_node(nets[1])} {S['ferrite_ohms']:.6g}")
        if lib.startswith("device:d") or lib.startswith("diode:"):
            by = self._by_name(p)
            if "A" not in by or "K" not in by or len(pins) != 2:
                return self.skipped.append((ref, "a diode with other than one A and one K pin"))
            said = f"{lib} {(p.get('fields') or {}).get('Description', '')} {p.get('description', '')}"
            zener = re.search(r"zener|tvs|transient", said, re.I)
            m = ZENER_VOLTS.search(value) if zener and zener[0].lower() == "zener" else None
            if zener and not m:
                self.unsure.append((ref, f"no breakdown voltage in {value!r}: it only conducts forward and clamps nothing"))
            if m:
                vz = float(m[4] or f"{m[1]}{m[3] or '.' + (m[2] or '0')}")
                self.values[ref] = vz
                self.models[f"DZ_{ref}"] = f".model DZ_{ref} D(IS=2.5e-9 N=1.75 RS=5 CJO=50p BV={vz:g} IBV=5m)"
                return self.lines.append(f"D{ref} {_node(by['A'])} {_node(by['K'])} DZ_{ref}")
            schottky = "schottky" in said.lower() or re.search(r"58\d\d|bat|ss\d|sk\d", value, re.I)
            model = "DSCH" if schottky else "DSI"
            self.models[model] = (".model DSCH D(IS=1e-5 N=1.1 RS=0.05 CJO=50p)" if schottky
                                  else ".model DSI D(IS=2.5e-9 N=1.75 RS=0.1 CJO=4p)")
            return self.lines.append(f"D{ref} {_node(by['A'])} {_node(by['K'])} {model}")
        if lib.startswith("motor:motor_dc"):
            by = self._by_name(p)
            a, b = by.get("+"), by.get("-")
            if a is None or b is None:
                return self.skipped.append((ref, "motor without + / - pins"))
            r, ell, ke, tau = S["motor_ohms"], S["motor_henry"], S["motor_ke"], S["motor_tau"]
            # speed node w (volts = rad/s): Kt i into J, friction b = Kt * I_run / w_run; tau = J / b
            b_fric = 9e-5 / 1257.0
            j = tau * b_fric
            m = ref.lower()
            self.currents[ref] = f"vi_{m}"
            self.save.add(f"i(vi_{m})")
            self.values[ref] = r
            # The ammeter stays off the supply's node. There ngspice can solve its current as what is left of the current in
            # the rail's capacitors, C/step * V: with 5 uF and a picosecond's step that is rounded to 1 nA, more than the
            # 1 pA it must settle to, and each smaller step it then tries makes it worse, until it gives up or crawls.
            self.lines += [
                f"R{ref} {_node(a)} {m}_1 {r:.6g}",
                f"Vi_{m} {m}_1 {m}_2 0",
                f"L{ref} {m}_2 {m}_3 {ell:.6g}",
                f"B{ref}emf {m}_3 {_node(b)} V={ke:.6g}*v({m}_w)",
                f"B{ref}t 0 {m}_w I={ke:.6g}*i(vi_{m})",
                f"C{ref}j {m}_w 0 {j:.6g}",
                f"R{ref}f {m}_w 0 {1 / b_fric:.6g}",
            ]
            return None
        if lib.startswith("transistor_fet:"):
            by = self._by_name(p)
            if not {"G", "D", "S"} <= set(by):
                return self.skipped.append((ref, "FET without G / D / S pins"))
            pch = p_channel({**p, "value": value})
            if pch is None:
                self.unsure.append((ref, "neither its symbol nor its value says N- or P-channel: taken as N-channel"))
            vto, kp = S["mosfet_vto"], S["mosfet_kp"]
            name = "QP" if pch else "QN"
            self.models[name] = (f".model {name} {'pmos' if pch else 'nmos'}(level=1 vto={-vto if pch else vto:.4g} "
                                 f"kp={kp:.4g})")
            self.models["DBODY"] = ".model DBODY D(IS=1e-12 N=1.2 RS=0.05 CJO=100p)"
            g, d, s = _node(by["G"]), _node(by["D"]), _node(by["S"])
            body = f"D{ref}b {d} {s} DBODY" if pch else f"D{ref}b {s} {d} DBODY"
            self.lines += [f"M{ref} {d} {g} {s} {s} {name}", body,
                           f"C{ref}gs {g} {s} {S['mosfet_ciss'] - S['mosfet_crss']:.6g}",
                           f"C{ref}gd {g} {d} {S['mosfet_crss']:.6g}"]
            return None
        if lib.startswith("regulator_linear:"):
            return self._ldo(ref, p, value)
        if lib.startswith("switch:sw_push") or lib.startswith("switch:sw_tactile"):
            if len(pins) != 2:
                return self.skipped.append((ref, "switch with other than 2 pins"))
            return self._switch(ref, nets[0], nets[1])
        by = self._by_name(p)
        if "potentiometer" in kind and {"1", "2", "3"} <= set(p.get("pins") or {}):     # KiCad's: 2 is the wiper
            by = {n: p["pins"][k]["net"] for n, k in (("A", "1"), ("W", "2"), ("B", "3"))}
        if {"X_A", "X_W", "X_B"} <= set(by) or {"A", "W", "B"} <= set(by):
            return self._stick(ref, p, value, by)
        if "VBUS" in by and lib.startswith("connector") and "usb" in lib and self.host is None:
            return self._usb(ref, by)
        if lib.startswith("connector") or lib.startswith("power_protection") or "mounting" in lib:
            return self.skipped.append((ref, NO_LOAD))
        self.skipped.append((ref, f"no model for {p.get('lib')} {value}"))

    def _led(self, ref: str, p: dict, value: str):
        by = self._by_name(p)
        if "A" not in by or "K" not in by:
            return self.skipped.append((ref, "LED without A / K pins"))
        colour = next((c for c in LED_VF if c in value.lower()), "red")
        vf = LED_VF[colour]
        isat = 2e-3 * math.exp(-vf / (2 * 0.025852))     # Vf at 2 mA with n = 2: Is = I exp(-Vf / (n Vt))
        self.models[f"LED_{colour}"] = f".model LED_{colour} D(IS={isat:.4g} N=2 RS=10 CJO=10p)"
        self.values[ref] = vf
        self.lines.append(f"D{ref} {_node(by['A'])} {_node(by['K'])} LED_{colour}")

    def _switch(self, ref: str, a: str, b: str):
        src = self._src(f"vsw_{ref}", 0.0, pwl=True)
        self.models["SWPB"] = f".model SWPB SW(VT=0.5 VH=0.1 RON={self.standins['switch_ohms']:.4g} ROFF=1e9)"
        self.switches[ref] = src
        self.lines.append(f"S{ref} {_node(a)} {_node(b)} {src[1:]} 0 SWPB")

    def _stick(self, ref: str, p: dict, value: str, by: dict):
        track = _value(re.sub(r"(?i)thumbstick|joystick|pot", "", value), "R") or 10e3
        end = self.standins["pot_end_ohms"]
        for axis, (a, w, b) in {"x": ("X_A", "X_W", "X_B"), "y": ("Y_A", "Y_W", "Y_B"), "": ("A", "W", "B")}.items():
            if not {a, w, b} <= set(by):
                continue
            r = self._draw(track, TOLERANCE["pot"])
            self.values[f"{ref}{axis}"] = r
            src = self._src(f"vpos_{ref}{axis}", 0.5)
            pos = src[1:]
            na, nw, nb = _node(by[a]), _node(by[w]), _node(by[b])
            e = end * r
            # wiper at fraction x of the track from B: R (1 - x) from A to W, R x from W to B
            self.lines += [f"B{ref}{axis}a {na} {nw} I=(v({na})-v({nw}))/({r:.6g}*(1-v({pos}))+{e:.6g})",
                           f"B{ref}{axis}b {nw} {nb} I=(v({nw})-v({nb}))/({r:.6g}*v({pos})+{e:.6g})"]
            self.sticks[by[w].lstrip("/")] = {"source": src, "part": ref, "axis": axis or "x"}
        if {"SW_A", "SW_B"} <= set(by):
            self._switch(ref, by["SW_A"], by["SW_B"])

    def _usb(self, ref: str, by: dict):
        S = self.standins
        self.host = self._src("vhost", S["usb_host_volts"])
        self.currents["usb"] = "vi_usb"
        self.save.add("i(vi_usb)")
        vbus = _node(by["VBUS"])
        self.fed.add(vbus)
        self.lines += ["Vi_usb host usb_1 0",
                       f"R{ref}cable usb_1 usb_2 {S['usb_cable_ohms']:.6g}",
                       f"L{ref}cable usb_2 {vbus} {S['usb_cable_henry']:.6g}"]

    def _ldo(self, ref: str, p: dict, value: str):
        by = self._by_name(p)
        vi = by.get("VI") or by.get("VIN") or by.get("IN")
        vo = by.get("VO") or by.get("VOUT") or by.get("OUT")
        if vi is None or vo is None:
            return self.skipped.append((ref, "regulator without VI / VO pins"))
        part = (self.intent.get("parts") or {}).get(ref, {})
        vset = self.rails.get(vo.lstrip("/"))
        if vset is None:
            fields = p.get("fields") or {}
            vset, where = regulator_name.volts(value, str(p.get("lib") or "").split(":")[-1], fields.get("Description") or p.get("description") or "")
            named = _rail_volts(vo.rsplit("/", 1)[-1])
            if named is not None and (vset is None or "number" in where):       # the net says it plainly, the number in a code
                vset, where = named, f"its output net's name {vo}"
            if vset is None:
                vset = 3.3
                self.unsure.append((ref, "nothing says its output voltage (no intent, a net like +5V or a fixed part's number): taken as 3.3 V"))
            elif vset <= 0:
                return self.skipped.append((ref, f"a regulator for {vset:g} V by {where}: only positive ones are simulated"))
            elif "number" in where:
                self.unsure.append((ref, f"{vset:g} V, read from {where}"))
        vdo = float(part.get("vdo", 0.25))
        imax = float(part.get("i_max", 0.2))
        S = self.standins
        k = 10 ** (-S["ldo_psrr_db"] / 20)
        vin_nom = self.rails.get(vi.lstrip("/"), vset + 1.7)
        self.ldos[vo.lstrip("/")] = (vi.lstrip("/"), vin_nom, vset)
        m = ref.lower()
        nvi, nvo = _node(vi), _node(vo)
        self.values[ref] = vset
        self.currents[ref] = f"vi_{m}"
        self.save.add(f"i(vi_{m})")
        # output: the set voltage, plus the input's ripple through the PSRR, never above the input less its
        # dropout (vdo at i_max, in proportion below that); the input carries the output current plus Iq.
        # The min, max and abs are smoothed over about 10 mV / 1 mA: a hard corner stalls ngspice's time step.
        reg = f"({vset:.6g}+{k:.4g}*(v({nvi})-{vin_nom:.6g}))"
        # dropout grows with the current it sources only (a smooth max(i, 0)): with abs(i), a sinking current
        # would lower the output too, and the loop through Rout has a second, runaway solution
        drop = f"(v({nvi})-{vdo / imax:.6g}*(i(vi_{m})+sqrt(i(vi_{m})*i(vi_{m})+1e-6))/2)"
        smin = f"(({reg}+{drop}-sqrt(({reg}-{drop})*({reg}-{drop})+1e-4))/2)"
        self.lines += [
            f"B{ref} {m}_o 0 V=({smin}+sqrt({smin}*{smin}+1e-4))/2",
            f"Vi_{m} {m}_o {m}_r 0",                # off the rail's node, as the motor's
            f"R{ref}o {m}_r {nvo} {S['ldo_rout']:.6g}",
            f"F{ref} {nvi} 0 Vi_{m} 1",
            f"I{ref}q {nvi} 0 {S['ldo_iq']:.6g}",
        ]

    # -- the MCU
    def _mcu(self, ref: str, p: dict):
        by = self._by_name(p)
        vdd = next((by[n] for n in VDD_PINS if n in by), None)
        if vdd is None:
            return self.skipped.append((ref, "MCU without a VDD pin"))
        self.vdd, self.vdd_net = _node(vdd), vdd.lstrip("/")
        self.vdda = _node(next((by[n] for n in VDDA_PINS if n in by), vdd))
        S = self.standins
        self.module = "VSYS" in by and "3V3" in by
        if self.module:                 # its USB plugged in: 5 V on VBUS, through its Schottky to VSYS
            self.models["DSCH"] = ".model DSCH D(IS=1e-5 N=1.1 RS=0.05 CJO=50p)"
            self.skipped.append((ref, "its regulator's input current: 3V3 is a steady source, VSYS and VBUS carry only the board's loads"))
            if "VBUS" in by:
                self.usb_out = by["VBUS"].lstrip("/")
                self.save |= {f"v({_node(by[n])})" for n in ("VBUS", "VSYS") if _node(by[n]) != "0"}
                self.lines.append(f"D{ref}s {_node(by['VBUS'])} {_node(by['VSYS'])} DSCH")
            if self.vdda != self.vdd:
                self.lines.append(f"R{ref}ref {self.vdd} {self.vdda} {MODULE_USB[1]:g}")
        self.save.update({f"v({self.vdd})", f"v({self.vdda})"})
        self.lines.append(f"I{ref}dd {self.vdd} 0 {S['mcu_idd']:.6g}")
        mapped = any(q.get("function") for q in self.plan["pins"].values())
        for pin, q in self.plan["pins"].items():
            fn = str(q.get("function") or "")
            if not self.plan.get("simulator") and (why := self._bus_pin(q, fn, mapped)):
                self.unconnected.append((pin, why))
                continue
            n, m = _node(q["net"]), pin.lower().replace(".", "_")
            self.pins[pin] = {"node": n, "net": q["net"], "function": fn, "drv": f"vdrv_{m}",
                              "oe": f"voe_{m}", "pu": f"vpu_{m}", "pd": f"vpd_{m}"}
            self.save.add(f"v({n})")
            for s in ("drv", "oe", "pu", "pd"):
                self._src(f"v{s}_{m}", 0.0)
            # the pin's high side (to VDD) and low side (to ground) as conductances the firmware's state sets:
            # push-pull through gpio_ron when driven, the weak pull otherwise. Smooth in the controls, which
            # change with 20 ns edges, where a switch element flips in one step and can stall ngspice.
            vd, ron, rp = self.vdd, S["gpio_ron"], S["gpio_pull_ohms"]
            self.lines += [
                f"B{m}h {vd} {n} I=(v({vd})-v({n}))*(v(oe_{m})*v(drv_{m})/{ron:.6g}+v(pu_{m})/{rp:.6g})",
                f"B{m}l {n} 0 I=v({n})*(v(oe_{m})*(1-v(drv_{m}))/{ron:.6g}+v(pd_{m})/{rp:.6g})",
                f"C{m}pin {n} 0 {S['pin_farad']:.3g}",
            ]

    @staticmethod
    def _bus_pin(q: dict, fn: str, mapped: bool) -> str | None:
        """Why one of Renode's pins stays out of the circuit, or None. mapped: the firmware's pin file says what its pins are."""
        if fn.startswith(("GPIO", "ADC")) or re.match(r"TIM\d+_CH|PWM\d", fn):
            return None
        if fn:
            return f"{fn}: no waveform reaches the pin"
        if q.get("usb"):
            return "USB"
        return "the firmware's pin file doesn't list it" if mapped else None

    def netlist(self) -> list:
        return [f"* boardman co-simulation of {Path(self.schematic).stem}"] + self.lines + sorted(self.models.values())

    def summary(self) -> dict:
        return {"seed": self.seed, "values": self.values, "skipped": self.skipped, "standins": self.standins,
                "unsure": self.unsure, "unconnected": self.unconnected,
                "rails": self.rails, "sticks": self.sticks, "switches": self.switches, "pins": sorted(self.pins)}


def _ref_key(ref: str):
    m = re.match(r"([A-Za-z_]+)(\d*)", ref)
    return (m.group(1), int(m.group(2) or 0)) if m else (ref, 0)


def _intent(schematic: str) -> dict:
    from ..sch.hierarchy import project_root
    f = Path(project_root(schematic)).parent / "intent.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


# ----------------------------------------------------------------------------- the lockstep
class Cosim:
    """A board's circuit (ngspice) and firmware (Renode) advanced together, slice by slice.

        c = Cosim(schematic, elf)
        c.stick("STICK_X", 0.3)         # wiper at 30 % of its track
        c.press("SW5")                  # through the switch, the pin's pull and the Schmitt input
        c.rumble(128)                   # the host's output report
        c.run(0.05)
        c.reports                       # [(t, [bytes])] as the USB host read them, else as the firmware printed them
        c.rail("+5V", since=0.01)       # min / max / mean of a rail's voltage

    The circuit can be restarted (new seed, new part values) while the firmware keeps running."""
    over_air = False                # whether reports come from a second device that the board has a radio link to

    def __init__(self, schematic: str, elf: str, firmware: str | None = None, *, seed: int | None = None,
                 override: dict | None = None, standins: dict | None = None, slice_s: float | None = None,
                 mips: float = 48, report: str = r"HID ((?:[0-9A-Fa-f]{2}(?: |$))+)", report_uart: str | None = None,
                 intent: dict | None = None, timer_clock_hz: float | None = None, warm_up_s: float = 0.2, chips=None, instruments=(),
                 peer: str | dict | None = None, link_s: float = LINK_S):
        self.schematic, self.elf = str(schematic), str(elf)
        self.bench = B.make_bench(self.schematic, self.elf, firmware, mips=mips, chips=chips, peer=peer)
        self.instruments = {n.lstrip("/") for n in instruments}
        try:
            self.plan = self.bench.plan
            self.intent = intent if intent is not None else _intent(self.schematic)
            self.symbols = elf_symbols(self.elf)
            self.report_re = re.compile(report)
            self.report_uart = report_uart
            self.timer_clock = timer_clock_hz       # of every timer; without it each has the one that it has in the simulator
            self.tick = self._warm_up(warm_up_s)
            # reports come from the USB host when it has the board configured as a HID device, unless a UART is
            # asked for; what stopped an enumeration is in bench.errors
            self.over_usb = report_uart is None and self._enumerated(warm_up_s + 0.3)
            self.over_air = self._linked(link_s)    # and from a simulated computer that the board has a radio link to
            self.slice = float(slice_s) if slice_s else (self.tick / 2 if self.tick else 0.5e-3)
            self.spice: Stepper | None = None
            self.board: Board | None = None
            self.restart_circuit(seed, override, standins)
        except BaseException:
            self.bench.close()
            raise

    # -- setup
    def _warm_up(self, limit: float) -> float | None:
        """Run the firmware alone until it has started its tick (its start-up: clocks, pins, timers),
        then hand over to the lockstep. Returns the tick's period, or None if none started in `limit`."""
        tick, t_end = None, self.bench.t + limit
        while tick is None and self.bench.t < t_end:
            self.bench.run(0.005)
            tick = self._firmware_tick()
        if tick:
            self.bench.run(min(4 * tick, 0.01))   # a few passes of its main loop: pins and pulls are set
        return tick

    def _enumerated(self, limit: float) -> bool:
        """Run the firmware alone until the USB host has configured it; False if it hasn't by `limit`."""
        if not self.plan["usb"]:
            return False
        while self.bench.t < limit and not self._configured():
            self.bench.run(0.005)
        if not self._configured():
            return False
        self.bench.run(0.005)           # the class requests after it, and the first report
        return "HID" in self.bench.state()["usb"]["interfaces"]

    def _linked(self, limit: float) -> bool:
        """Run the firmware alone until the second device has connected, paired and turned the reports on; False if there is none, or not by `limit`."""
        if not isinstance(self.bench.beside, HidHost):
            return False
        while self.bench.t < limit and not self.bench.beside.out["ready"]:
            self.bench.run(0.02)
        if not self.bench.beside.out["ready"]:
            self.bench.add_note(f"Co-simulation: no radio link with reports after {limit:g} s of the firmware alone: "
                                + ("; ".join(x["what"] for x in self.bench.beside.out["log"][-3:]) or "the computer heard nothing"))
        return self.bench.beside.out["ready"]

    def _configured(self) -> bool:
        return bool(self.bench.state().get("usb", {}).get("configured"))

    def _firmware_tick(self) -> float | None:
        """The firmware's SysTick period, if it set one up (its main loop's pace)."""
        load = self.bench.systick_load()
        clock = _repl_clock(self.plan)
        return (load + 1) / clock if load and clock else None

    def restart_circuit(self, seed: int | None = None, override: dict | None = None,
                        standins: dict | None = None):
        """A fresh circuit (seeded values, overrides) from now on; the firmware runs on."""
        if self.spice:
            self.spice.close()
            self.spice = None
        self.board = Board(self.schematic, self.plan, self.intent, seed, override, standins, self.instruments)
        if self.board.vdd is None:
            self.bench.add_error("Co-simulation: the MCU isn't in the circuit (no supply pin found on it), so the firmware sees "
                                 "none of the circuit's voltages and drives nothing. Don't trust this run's readings.")
        self._say_left_out()
        self.t = 0.0                    # circuit time; Renode's own time is bench.t
        self.t_renode0 = self.bench.t
        self.trace: list = []
        self.reports: list = []         # (t, [bytes])
        self.lines_seen: list = []      # (t, uart line)
        self._partial: dict = {}        # UART -> the line it is in the middle of
        _, self._cursor = self.bench.uart_since({})
        self._usb_cursor = self.bench.usb_total
        self._air_cursor = self.bench.beside.out["reports_total"] if isinstance(self.bench.beside, HidHost) else 0
        if self.over_air:
            self.reports = [(0.0, list(self.bench.beside.as_usb(r))) for r in self.bench.beside.out["reports"][-1:]]
        elif self.over_usb:               # the report the host holds now stands until the next one
            held = [e for e in self.bench.usb_events if e["event"] == "report"][-1:]
            self.reports = [(0.0, list(bytes.fromhex(e["data"]))) for e in held]
        # what each input source should be (a PULSE shape, or for a switch a PWL list), and what
        # ngspice was last told; only the differences go over at each slice
        self._want: dict = {k: self._level_shape(v) for k, v in self.board.sources.items()
                            if k not in self.board.pwl}
        self._want.update({k: [(0.0, v)] for k, v in self.board.sources.items() if k in self.board.pwl})
        self._sent: dict = {}
        self._levels: dict = {}         # pin -> last level handed to Renode
        self._supply_told = ""          # what was said of the MCU's supply already
        self._ripple: dict = {}         # analog pin -> [last volts, direction, turns in each of the last slices]

    def _say_left_out(self):
        """What the circuit lacks or guesses, where the user sees it: a part that isn't there conducts nothing."""
        b = self.board
        for what, rows in (("not in the circuit", [x for x in b.skipped if x[1] != NO_LOAD]), ("in the circuit on a guess", b.unsure),
                           ("MCU pins the circuit and the firmware don't share", b.unconnected)):
            if rows:
                self.bench.add_note(f"Co-simulation: {what}: " + "; ".join(f"{ref} ({why})" for ref, why in rows) + ".")
        for why in b.assumed:
            self.bench.add_note(f"Co-simulation: {why}.")

    @staticmethod
    def _level_shape(v: float) -> tuple:
        return ("level", float(v))

    @staticmethod
    def _shape(want: tuple) -> tuple:
        """The PULSE shape for what a source should do: a PWM, or a flat level (a step at the slice's start)."""
        if want[0] == "pwm":            # and between which levels, when not 0 and 1
            return (*(want[3:5] or (0.0, 1.0)), want[1], want[2], 20e-9)
        return (want[1], want[1], 1e3, 1.0, 1e-9)

    def _start_spice(self):
        tmax = self.slice / 10
        lines = self.board.netlist()
        self.spice = Stepper(lines, sorted(self.board.save), tstop=1e4, tmax=tmax, grid=self.slice)

    # -- inputs
    def stick(self, net: str, fraction: float):
        """A stick's axis: the wiper `fraction` of the way along its track (0 at the pot's B end)."""
        s = self.board.sticks.get(net.lstrip("/"))
        if s is None:
            raise KeyError(f"{net!r} is not a stick's wiper; sticks: {', '.join(sorted(self.board.sticks))}")
        if not 0 <= fraction <= 1:
            raise ValueError("fraction must be in 0..1")
        self._want[s["source"]] = self._level_shape(fraction)

    def press(self, ref: str, pressed: bool = True, bounce_s: float = 0.0, rng: random.Random | None = None):
        """Close (or open) a switch, with `bounce_s` of contact bounce before it settles."""
        src = self.board.switches.get(ref)
        if src is None:
            raise KeyError(f"{ref!r} is not a switch; switches: {', '.join(sorted(self.board.switches))}")
        final = 1.0 if pressed else 0.0
        now = self._want[src][-1][1]
        changes, t, level = [], self.t, final
        if bounce_s > 0:
            rng = rng or random.Random(0)
            while t < self.t + bounce_s:
                changes.append((t, level))
                level = 1.0 - level
                t += rng.uniform(0.02, 0.3) * bounce_s
        changes.append((max(t, self.t + bounce_s), final))
        pts = [(self.t, now)]
        for when, lvl in changes:                       # each change takes 100 ns
            if lvl != pts[-1][1]:
                pts += [(when, pts[-1][1]), (when + 1e-7, lvl)]
        self._want[src] = pts

    def put(self, net: str, volts: float | None, square: tuple | None = None):
        """What the outside puts on a net: a stick's wiper goes there as a share of its track; any other net needs an instrument,
        a source behind INSTRUMENT_OHMS (None: taken off again). square: (hertz, share high, low volts) makes it a square wave."""
        net = net.lstrip("/")
        if net in self.board.sticks and volts is not None:
            return self.stick(net, min(max(volts / self.board.nominal(self.plan.get("vcc")), 0.0), 1.0))
        if net not in self.board.instruments:
            raise KeyError(f"nothing can be put on {net!r}: it isn't one of the instruments {', '.join(self.board.instruments) or '(none)'}")
        on, level = self.board.instruments[net]
        self._want[on] = self._level_shape(volts is not None)
        if volts is not None:
            self._want[level] = ("pwm", square[0], square[1], square[2], float(volts)) if square else self._level_shape(volts)
        return None

    @staticmethod
    def node(net: str) -> str:
        """A net's name in ngspice."""
        return _node(net)

    def supply_volts(self) -> float:
        """The microcontroller's supply as the circuit has it now."""
        v = (self.trace[-1]["v"].get(f"v({self.board.vdd})") if self.trace else None) or {}
        return v.get("last") or self.board.nominal(self.plan.get("vcc"))

    def record(self, nets):
        """Keep these nets' voltages too; ngspice takes them only before the circuit's first step."""
        self.board.save |= {f"v({_node(n)})" for n in nets if _node(n) != "0"}

    def fed(self) -> float | None:
        """The volts supply() moves, as they are set now."""
        return self._want[self.board.host][1] if self.board.host else None

    def supply(self, volts: float):
        """The USB host's voltage at its connector."""
        if not self.board.host:
            raise KeyError("this board has no USB connector modelled as its supply")
        self._want[self.board.host] = self._level_shape(volts)

    def rumble(self, level: int, level_symbol: str = "usb_rumble_level", flag_symbol: str = "usb_rumble_new"):
        """The host's output report, one byte: over USB when the board is configured, over the air when it is linked (that byte all through the
        device's first output report), else by setting the
        firmware's rumble level variables in RAM."""
        if self.over_usb:
            self.bench.usb_report([int(level) & 0xFF])
            return
        if self.over_air and self.bench.beside.outputs:
            self.bench.peer_say(f"out {self.bench.beside.outputs[0]} {bytes([int(level) & 0xFF] * self.bench.beside.output_bytes()).hex()}")
            return
        for s in (level_symbol, flag_symbol):
            if s not in self.symbols:
                raise KeyError(f"the firmware has no symbol {s!r}")
        self.bench.write_memory(self.symbols[level_symbol][0], bytes([int(level) & 0xFF]))
        self.bench.write_memory(self.symbols[flag_symbol][0], bytes([1]))

    # -- one slice
    def _mcu_outputs(self):
        """The pins as the firmware left them: drive, pulls and PWMs, as the shapes of ngspice's sources."""
        pins = self.bench.last.get("pins", {})
        on, off = self._level_shape(1.0), self._level_shape(0.0)
        for pin, b in self.board.pins.items():
            q = pins.get(pin, {})
            mode, out = q.get("mode"), self._driven(q)
            pull = q.get("pull") if not out and mode != "analog" else None
            self._want[b["oe"]] = on if out else off
            self._want[b["pu"]] = on if pull == "up" else off
            self._want[b["pd"]] = on if pull == "down" else off
            if q.get("hz"):             # measured on the pin: the same waveform isn't started afresh each slice
                new, old = ("pwm", float(q["hz"]), float(q["duty"])), self._want.get(b["drv"], ("level",))
                same = old[0] == "pwm" and abs(old[1] / new[1] - 1) < PWM_SAME[0] and abs(old[2] - new[2]) < PWM_SAME[1]
                self._want[b["drv"]] = old if same else new
            elif mode == "af" and q.get("duty") is not None and "oe" not in q:
                self._want[b["drv"]] = ("pwm", self._pwm_hz(q.get("timer")), float(q["duty"]))
            else:
                self._want[b["drv"]] = on if out and q.get("level") and (mode == "out" or "oe" in q) else off

    @staticmethod
    def _driven(q: dict) -> bool:
        """Whether the chip drives this pin. A pin given to a peripheral is an output only while that puts something out: a
        timer's channel may as well be an input (an encoder, a capture)."""
        return bool(q.get("oe", q.get("mode") == "out" or (q.get("mode") == "af" and q.get("duty") is not None)))

    def _pwm_hz(self, timer: str | None) -> float:
        name = (timer or "").split()[0] if timer else None
        regs = (self.bench.regs or {}).get(name or "", {})
        if not regs:
            return 20e3
        clock = self.timer_clock or regs.get("HZ") or _repl_clock(self.plan) or 8e6
        return B.timer_hz(regs, clock, timer) or 20e3

    def _inputs_to_renode(self, vec: dict):
        """Pin voltages at the slice's end, read the way the chip reads them."""
        p, bd = self.plan, self.board
        vdd = (vec.get(f"v({bd.vdd})") or {}).get("last") or 3.3
        vdda = (vec.get(f"v({bd.vdda})") or {}).get("last") or vdd
        io = p.get("io")
        if io:                          # this simulator takes the pins' real volts and does its own ADC reference
            lo, hi = (io[k][0] * vdd + io[k][1] for k in ("vil", "vih"))
            self.bench.set_supply(vdd, vdda)
        else:
            vil, a, c = SCHMITT
            lo, hi = vil * vdd, a * vdd + c
        for an in p["analog"]:
            b = bd.pins.get(an["pin"])
            v = (vec.get(f"v({b['node']})") or {}).get("last") if b else None
            if v is None:
                continue
            # Renode's ADC reads against a fixed reference: hand it what a ratiometric ADC sees
            scaled = min(max(v if io else v * p["vref"] / vdda, 0.0), max(p["vref"], vdd) if io else p["vref"])
            self.bench.set(an["pin"], min(round(scaled, 4), max(p["vref"], vdd)))
        for btn in p["buttons"]:
            lvl = self._level(btn["pin"], vec, lo, hi)
            if lvl is not None:
                self.bench.set(btn["id"], (lvl == 1) == (btn["pressed_level"] == "high"))
        for d in p["digital"]:
            if d["pin"] not in bd.pins or self._driven(self.bench.last.get("pins", {}).get(d["pin"], {})):
                continue
            lvl = self._level(d["pin"], vec, lo, hi)
            if lvl is not None:
                self.bench.set(d["pin"], "high" if lvl else "low")

    def _level(self, pin: str, vec: dict, lo: float, hi: float):
        b = self.board.pins.get(pin)
        v = (vec.get(f"v({b['node']})") or {}).get("last") if b else None
        if v is None:
            return None
        prev = self._levels.get(pin, 1 if v > (lo + hi) / 2 else 0)
        lvl = 1 if v >= hi else 0 if v <= lo else prev
        self._levels[pin] = lvl
        return lvl

    def run(self, seconds: float):
        """Advance both sides by `seconds`, rounded to whole slices (at least one): slices stay on one grid,
        so every change starts on a breakpoint ngspice already has. A co-simulation can go on for 100000 slices
        (50 s at 0.5 ms each), or until ngspice's memory runs out, which it says."""
        for _ in range(max(1, round(float(seconds) / self.slice))):
            was, until = self.t, (round(self.t / self.slice) + 1) * self.slice
            self._mcu_outputs()
            if self.spice is None:
                self._start_spice()
            pulses, pwl = {}, {}
            for k, v in self._want.items():
                if self._sent.get(k) != v:
                    if k in self.board.pwl:
                        pwl[k] = v
                    else:
                        pulses[k] = self._shape(v)
                    self._sent[k] = v
            vec = self.spice.step(until, pulses=pulses, pwl=pwl)
            self.t = self.spice.t
            self._check_supply(vec)
            self._watch_ripple(vec)
            self._inputs_to_renode(vec)
            self.bench.run(self.t - was)        # what the circuit really ran: a slice of it can end late
            self.trace.append({"t": self.t, "v": vec})
            self._read_uart()
            self._read_usb()
        return self

    def _watch_ripple(self, vec: dict):
        """Says so when an analog input goes up and down faster than the slices can carry to the firmware."""
        for an in self.plan["analog"]:
            b = self.board.pins.get(an["pin"])
            v = vec.get(f"v({b['node']})") if b else None
            if not v:
                continue
            was = self._ripple.setdefault(an["pin"], [v["last"], 0, []])
            step, (last, way, turns) = RIPPLE_STEP * self.plan["vref"], was
            moves = max(last, v["max"]) - min(last, v["min"]) > step
            over, under = v["max"] - max(last, v["last"]), min(last, v["last"]) - v["min"]
            path = [last, v["last"]]
            if max(over, under) > step:                         # there and back inside the slice
                path.insert(1, v["max"] if over >= under else v["min"])
            n = 0
            for a, z in zip(path, path[1:]):
                if abs(z - a) > step:
                    n += bool(way) and (z > a) != (way > 0)
                    way = z - a
            was[:] = [v["last"], way, [*turns, (n, moves)][-RIPPLE_SPAN:]]
            turned = sum(n for n, _ in was[2])
            if len(was[2]) < RIPPLE_SPAN or turned < RIPPLE_TURNS or sum(m for _, m in was[2]) < RIPPLE_MOVES:
                continue
            # which PWM it comes from isn't known: of those fast enough to look like this, slices for the fastest show them all
            pwms = [w[1] for w in self._want.values() if w[0] == "pwm" and w[1] * self.slice > 1 / 10]
            period = 1 / max(pwms) if pwms else 2 * RIPPLE_SPAN * self.slice / turned
            period = min(period, 5 * self.slice)
            self.bench.add_note(f"Co-simulation: {an['net']} ripples faster than the {self.slice * 1e3:g} ms slices show the "
                                f"firmware, so an ADC reading is any point of the ripple: give slice_s about {period / 10:.1g}.")

    def _check_supply(self, vec: dict):
        """A rail with no source in the circuit would run the firmware on made-up voltages (after the first slice), and one that breaks
        down later stops a real chip, which the simulated one doesn't notice. Each is said once."""
        bd, row = self.board, vec.get(f"v({self.board.vdd})") if self.board.vdd else None
        if not row or self._supply_told == "off":
            return
        want = bd.nominal(self.plan.get("vcc"))
        if not self.trace:
            if not 0.5 * want <= row["last"] <= 1.5 * want:
                self._supply_told = "off"
                self.bench.add_error(f"Co-simulation: the MCU's rail {bd.vdd_net} is at {row['last']:.3g} V, not near {want:g} V: nothing "
                                  f"modelled in the circuit supplies it. Don't trust this run's voltages or readings.")
            return
        for way, bad, v in (("low", row["min"] < 0.5 * want, row["min"]), ("high", row["max"] > 1.5 * want, row["max"])):
            if bad and way not in self._supply_told:
                self._supply_told += way
                self.bench.add_error(f"Co-simulation: the MCU's rail {bd.vdd_net} went to {v:.3g} V at {self.t:.6g} s, where it should have {want:g} V. "
                                     "A real chip would " + ("reset there" if way == "low" else "be damaged") + "; the simulated one runs on.")

    def _read_usb(self):
        n, self._usb_cursor = self.bench.usb_total - self._usb_cursor, self.bench.usb_total
        for e in self.bench.usb_events[-n:] if n else []:
            if self.over_usb and e["event"] == "report":
                self.reports.append((e["t"] - self.t_renode0, list(bytes.fromhex(e["data"]))))
        if self.over_air and self.bench.beside.out["reports_total"] != self._air_cursor:
            self._air_cursor = self.bench.beside.out["reports_total"]
            since = self.reports[-1][0] if self.reports else -1.0
            self.reports += [(r["t"] - self.t_renode0, list(self.bench.beside.as_usb(r))) for r in self.bench.beside.out["reports"] if r["t"] - self.t_renode0 > max(since, 0.0)]

    def _read_uart(self):
        new, self._cursor = self.bench.uart_since(self._cursor)
        lines = []
        for uart, text in new.items():
            if self.report_uart in (None, uart):
                *whole, self._partial[uart] = (self._partial.get(uart, "") + text).split("\n")
                lines += whole
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            self.lines_seen.append((self.t, ln))
            m = None if self.over_usb or self.over_air else self.report_re.search(ln)
            if m:
                self.reports.append((self.t, [int(x, 16) for x in m.group(1).split()]))

    # -- reading the results
    def rail(self, net: str, since: float = 0.0, until: float | None = None) -> dict:
        """min / max / mean of a node's voltage (or a measured current) over the slices in [since, until]."""
        key = net if net.startswith(("v(", "i(")) else f"v({_node(net)})"
        rows = [r["v"].get(key) for r in self.trace if r["t"] > since + 1e-12 and (until is None or r["t"] <= until + 1e-12)]
        rows = [r for r in rows if r]
        if not rows:
            raise KeyError(f"nothing recorded for {net} ({key}) in that span")
        return {"min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
                "mean": sum(r["mean"] for r in rows) / len(rows), "last": rows[-1]["last"]}

    def current(self, label: str, **span) -> dict:
        src = self.board.currents.get(label)
        if src is None:
            raise KeyError(f"no measured current {label!r}; measured: {', '.join(self.board.currents)}")
        return self.rail(f"i({src})", **span)

    def close(self):
        if self.spice:
            self.spice.close()
            self.spice = None
        self.bench.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def measure_slices(schematic: str, elf: str, firmware: str | None = None, slices=(0.25e-3, 0.5e-3, 1e-3, 2e-3),
                   stick: str | None = None, button: str | None = None, rumble: int | None = 255,
                   **cosim) -> list[dict]:
    """What a slice size costs and gains, measured: for each slice, how long a stick move and a button
    press take to show in the report, the 5 V rail and the motor's current under rumble, and the wall
    time of 20 ms idle and 20 ms of rumble. Sticks and buttons default to the board's first."""
    rows = []
    for sl in slices:
        with Cosim(schematic, elf, firmware, slice_s=sl, **cosim) as c:
            stick_net = stick or next(iter(c.board.sticks), None)
            ref = button or next((b["ref"] for b in c.plan.get("buttons", [])), None)
            c.run(0.02)
            row: dict = {"slice_ms": sl * 1e3}

            def answered(before) -> float | None:
                """Milliseconds until the report changes; None for firmware that reports nothing in 50 ms."""
                t0 = c.t
                while c.t - t0 < 0.05:
                    c.run(sl)
                    if c.reports and c.reports[-1][1] != before:
                        return round((c.t - t0) * 1e3, 2)
                row["why_no_latency"] = "the firmware's reports never changed" if c.reports else "the firmware sent no report"
                return None
            if stick_net:
                before = c.reports[-1][1] if c.reports else None
                c.stick(stick_net, 0.8)
                row["stick_to_report_ms"] = answered(before)
                c.stick(stick_net, 0.5)
                c.run(0.01)
            if ref:
                before = c.reports[-1][1] if c.reports else None
                c.press(ref)
                row["button_to_report_ms"] = answered(before)
                c.press(ref, False)
                c.run(0.012)
            w = time.time()
            c.run(0.02)
            row["wall_s_20ms_idle"] = round(time.time() - w, 2)
            if rumble is not None and "usb_rumble_level" in c.symbols:
                c.rumble(rumble)
                c.run(0.005)
                t0, w = c.t, time.time()
                c.run(0.02)
                row["wall_s_20ms_rumble"] = round(time.time() - w, 2)
                for rail in c.board.rails:
                    if rail.startswith("+"):
                        r = c.rail(rail, since=t0)
                        row[f"{rail}_min"], row[f"{rail}_mean"] = round(r["min"], 4), round(r["mean"], 4)
                for label in c.board.currents:
                    if label in {ld["ref"] for ld in c.plan.get("loads", [])}:
                        row[f"{label}_mA"] = round(c.current(label, since=t0)["mean"] * 1e3, 2)
                c.rumble(0)
            rows.append(row)
    return rows


def _repl_clock(plan: dict) -> float | None:
    try:
        text = Path(plan["repl"]).read_text(encoding="utf-8")
    except (OSError, KeyError, TypeError):
        return None
    m = re.search(r"systickFrequency:\s*(\d+)", text)
    return float(m.group(1)) if m else None


__all__ = ["Board", "Cosim", "NOT_MODELLED", "STANDINS", "SpiceError", "elf_symbols", "measure_slices"]
