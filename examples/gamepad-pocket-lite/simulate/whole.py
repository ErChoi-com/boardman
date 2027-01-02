"""The gamepad's whole circuit in step with its finished program: boardman's co-simulation, with the parts that boardman has no model of.

    python simulate/whole.py build/zephyr/zephyr.elf        # every button, stick, trigger and motor once, against a simulated computer: a minute

    with Gamepad(elf) as g:
        g.key("A"); g.axis("LX", -0.5); g.run(0.02); print(g.volts("MUX_OUT"))

engine "live": the circuit is turned into a small program and runs inside the chip's simulator. "exact": ngspice, in step with it, slowly.
Needs boardman with the nRF52840's radio (main since 1 January 2027) and Renode. Added here: the two sticks (on plugs, so the drawing has
only their wires), the two magnet sensors, the 74HC4051, the stick's own switches, the lithium cell and the two motors on their wires.
What a part's own datasheet doesn't say is marked "assumed". The antenna, the charger and the wires' own resistance are not in it."""
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOARDMAN = Path(os.environ.get("BOARDMAN", HERE.parents[2]))
sys.path.insert(0, str(BOARDMAN))
from kicad_mcp.sim import cosim, cosim_live_chips, usb_overlay  # noqa: E402
from kicad_mcp.sim.backend_renode import RenodeBackend  # noqa: E402
from kicad_mcp.sim.cosim_live import LiveCosim  # noqa: E402

LITE = Path(os.environ.get("LITE", HERE.parent))
SELECT = {"STICK_RX": 0, "PAIR_R": 1, "TRIGGER_R": 2, "STICK_RY": 3, "TRIGGER_L": 4, "STICK_LY": 5, "PAIR_L": 6, "STICK_LX": 7}      # ../design/pins.py
# axis -> its net, where it rests, where it ends up (right and down count up). The sticks lie a quarter turn round in the case. Shares of the supply, assumed
AXES = {"LX": ("STICK_LY", 0.515, 0.38), "LY": ("STICK_LX", 0.49, 0.38), "RX": ("STICK_RY", 0.485, 0.38), "RY": ("STICK_RX", 0.5, 0.38),
        "LT": ("TRIGGER_L", 0.5, 0.27), "RT": ("TRIGGER_R", 0.495, -0.28)}
KEYS = dict(A="SW1", B="SW2", X="SW3", Y="SW4", UP="SW5", DOWN="SW6", LEFT="SW7", RIGHT="SW8", L="SW9", R="SW10", SELECT="SW11", START="SW12", HOME="SW13",
            LS="J3", RS="J4")
MOTORS = {"M3": "MOTOR_L", "M4": "MOTOR_R"}
SPREAD = None           # a random.Random: every resistor, capacitor and coil of the next gamepad gets a value of its own, as edges.py has them


class Board(cosim.Board):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        net = {n.rsplit("/", 1)[-1]: n for p in self.parts.values() for n in (x["net"] for x in (p.get("pins") or {}).values())}
        n = self.named = {short: cosim._node(full) for short, full in net.items()}
        v33, vbat, add = self.vdd, n["VBAT"], self.lines.append
        # the cell, 3.9 V behind 0.15 ohm of its own and 0.1 of wires (assumed), and the radio board's regulator, which wants 0.1 V over its output (assumed)
        cell = self._src("vcell", 3.9)
        self.cell = cell
        self.lines += [f"Bcell cell_s 0 V=v({cell[1:]})", f"Vi_cell cell_s cell_r 0", f"Rcell cell_r {n['CELL+']} 0.25"]
        at = next(i for i, x in enumerate(self.lines) if x.startswith("Bsupply "))
        self.lines[at] = f"Bsupply {v33}_s 0 V=min(v(supply),v({vbat})-0.1)"
        add(f"Bregin {vbat} 0 I=(v({v33}_s)-v({v33}))/0.05")
        # a 10 k track in each axis: 2.5 k behind its finger at the middle (Hallpi's are magnets with an amplifier, stiffer than this)
        for j, side in (("J3", "L"), ("J4", "R")):
            for axis in "XY":
                w, pos = n[f"STICK_{side}{axis}"], self._src(f"vpos_{side}{axis}", 0.5)
                add(f"B{side}{axis}a {v33} {w} I=(v({v33})-v({w}))/(10000*(1-v({pos[1:]}))+50)")
                add(f"B{side}{axis}b {w} 0 I=v({w})/(10000*v({pos[1:]})+50)")
                self.sticks[f"STICK_{side}{axis}"] = {"source": pos, "part": j, "axis": axis.lower()}
            self._switch(j, net[f"BTN_{side}S"], "GND")
        # the magnet sensors give a share of their supply, 10 k out (their data sheet)
        for u, side in (("U5", "L"), ("U6", "R")):
            pos = self._src(f"vpos_T{side}", 0.5)
            add(f"B{u} hall{side}_s 0 V=v({v33})*v({pos[1:]})")
            add(f"R{u} hall{side}_s {n[f'HALL_{side}']} 10000")
            self.sticks[f"TRIGGER_{side}"] = {"source": pos, "part": u, "axis": "x"}
        # 74HC4051: eight switches of 90 ohm at 3.3 V, 4 pF at each input and 25 pF at the common leg (its datasheet), the track's 30 pF (assumed)
        out = n["MUX_OUT"]
        for name, k in SELECT.items():
            on = "*".join(f"min(1,max(0,{f'v({m})-1.15' if k >> i & 1 else f'2.15-v({m})'}))" for i, m in enumerate(n["MUX_" + c] for c in "ABC"))
            self.lines += [f"Bmux{k} {n[name]} {out} I=(v({n[name]})-v({out}))*({on})/90", f"Cmux{k} {n[name]} 0 4p"]
        add(f"Cmux {out} 0 55p")
        # coin motors, sold as 3 V, 70 mA running; the turning part as boardman's own model has it
        for m, pin in MOTORS.items():
            m = m.lower()
            a, b, j = vbat, n[pin], 0.03 * 9e-5 / 1257
            self.lines += [f"R{m} {a} {m}_1 30", f"Vi_{m} {m}_1 {m}_2 0", f"L{m} {m}_2 {m}_3 0.0003", f"B{m}emf {m}_3 {b} V=0.0012*v({m}_w)",
                           f"B{m}t 0 {m}_w I=0.0012*i(vi_{m})", f"C{m}j {m}_w 0 {j:.6g}", f"R{m}f {m}_w 0 {1257 / 9e-5:.6g}"]
            self.save |= {f"i(vi_{m})", f"v({b})", f"v({m}_w)"}
        modelled = {"J2", "J3", "J4", "M3", "M4", "U5", "U6", "U8"}
        self.skipped = [x for x in self.skipped if x[0] not in modelled]
        if SPREAD:
            self.lines = [spread(x, SPREAD) for x in self.lines]
        self.save |= {"i(vi_cell)", f"v({vbat})", f"v({out})"} | {f"v({n[x]})" for x in [*SELECT, "MUX_A", "MUX_B", "MUX_C", "RUMBLE_L", "RUMBLE_R"]}


def spread(line, r):
    """One line of the circuit with its part somewhere in its range, mostly at one end."""
    m = re.fullmatch(r"([RCL])(\S*) (\S+) (\S+) ([\d.eE+-]+)(.*)", line)
    if not m:
        m = re.fullmatch(r"(Bmux)(\d) (\S+) (\S+) (I=.*/)90()", line)
        return f"Bmux{m[2]} {m[3]} {m[4]} {m[5]}{r.choice((50, 300))}" if m else line
    kind, name, value = m[1], m[2], float(m[5])
    lo, hi = {"R": (0.985, 1.015), "C": (0.76, 1.24), "L": (0.33, 3)}[kind]
    lo, hi = {"cell": (0.8, 3.6), "m3": (0.73, 1.5), "m4": (0.73, 1.5), "U5": (0.7, 1.4), "U6": (0.7, 1.4)}.get(name, (lo, hi)) if kind == "R" else (lo, hi)
    lo, hi = (0.4, 1.2) if kind == "C" and value > 5e-6 and value < 1e-3 else (lo, hi)
    return f"{kind}{name} {m[3]} {m[4]} {value * (r.choice((lo, hi)) if r.random() < 0.75 else r.uniform(lo, hi)):.6g}{m[6]}"


def prompt_circuit(text: str) -> str:
    """boardman's LiveCircuit gives the circuit a look every half millisecond. This program turns the switch chip 5 us before it measures, so here the
    circuit also follows at once when the chip moves one of its pins, and is looked at again 3 us later."""
    for a, b in (("circuit.Advance(circuit.t + slice);", "due += slice; if(due > circuit.t) circuit.Advance(due);"),
                 ("timer.Limit = (ulong)", "due = 0; origin = Chip().Now; Watch();\n            timer.Limit = (ulong)"),
                 ("        private double Now(int block, int i)", """        private NrfChip Chip() => NrfChip.Of(machine, null);

        private void Watch()
        {
            if(watching) return;
            watching = true;
            var nrf = NrfPins.Of(Chip());
            nrf.Changed += (pin, _) => Moved();
            foreach(var port in pins.Select(p => p.Port).Distinct())
            {
                machine.SystemBus.SetHookBeforePeripheralWrite<uint>((IBusPeripheral)port, (value, offset) => { Moved(); return value; });
            }
        }

        private void Moved()
        {
            if(busy || circuit == null) return;
            last = Chip().Now + 3 * NrfChip.Us;
            again = false;
            if(!leaving)
            {
                leaving = true;                 // what the chip drives now comes into the circuit when the register has its new value
                Catch(false);
                Chip().After(NrfChip.Us / 20, () => { leaving = false; lock(sync) { if(circuit != null) { busy = true; Outputs(); busy = false; } } });
            }
            if(!waiting)
            {
                waiting = true;
                Chip().After(3 * NrfChip.Us, Settled);
            }
        }

        private void Settled()
        {
            if(Chip().Now < last) { Chip().After(last - Chip().Now, Settled); return; }
            Catch(true);
            if(!again) { again = true; last += 4 * NrfChip.Us; Chip().After(4 * NrfChip.Us, Settled); return; }     // HOME's line rises slowly: the program waits 8 us
            waiting = again = false;
        }

        private void Catch(bool tell)
        {
            lock(sync)
            {
                if(circuit == null) return;
                busy = true;
                var from = System.Diagnostics.Stopwatch.GetTimestamp();
                var now = (Chip().Now - origin) * 1e-12;
                if(now > circuit.t) circuit.Advance(now);
                if(tell) { Inputs(); Outputs(); }
                catches++;
                spent += (System.Diagnostics.Stopwatch.GetTimestamp() - from) / (double)System.Diagnostics.Stopwatch.Frequency;
                busy = false;
            }
        }

        private bool watching, waiting, again, leaving, busy;
        private ulong last;
        private double due;
        private ulong origin;
        public int catches;

        private double Now(int block, int i)"""),
                 ("                Inputs();\n                var w =", "                busy = true; Inputs(); busy = false;\n                var w =")):
        if text.count(a) != 1:
            raise RuntimeError(f"boardman's LiveCircuit.cs has changed: {a!r}")
        text = text.replace(a, b)
    return text


def told_pins(pins):
    """A PWM that stops with the chip has no share of time high: boardman says "NaN" or "Infinity" then, which its own snapshot can't take."""
    return {k: {a: 0 if a in ("hz", "duty") and isinstance(b, str) else b for a, b in v.items()} for k, v in AS_TOLD(pins).items()}


def with_usb(cpu, fw_pins, wired, usb_pins=()):
    """The radio board's own USB socket isn't in the drawing. bench.cable(True) plugs a simulated computer into it."""
    return AS_LAID(cpu, fw_pins, wired, ("D+", "D-"))


AS_LAID = usb_overlay.overlay
AS_TOLD = RenodeBackend._as_told
RenodeBackend._as_told = staticmethod(told_pins)


class Gamepad(LiveCosim):
    def __init__(self, elf, engine="live", peer="ble_hid_host", **how):
        from shutil import copytree
        from tempfile import mkdtemp
        cosim.Board = Board
        bake = cosim_live_chips.BAKE
        if not (bake / "prompt").exists():
            mine = Path(mkdtemp()) / "bake"
            copytree(bake, mine)
            (mine / "prompt").touch()
            f = mine / "LiveCircuit.cs"
            f.write_text(prompt_circuit(f.read_text(encoding="utf-8")), encoding="utf-8")
            cosim_live_chips.BAKE = mine
        usb_overlay.overlay = with_usb
        super().__init__(str(LITE / "board/pocket.kicad_sch"), str(elf), peer=peer, **{"slice_s": 0.5e-3, "warm_up_s": 0.5, "link_s": 12, **how})
        for a in AXES:
            self.axis(a, 0)

    def _warm_up(self, limit):
        self.bench.set("VBAT_ADC", 1.95)
        return super()._warm_up(limit)

    def axis(self, name, share):
        net, rest, span = AXES[name]
        self.stick(net, rest + span * share)

    def key(self, name, down=True):
        self.press(KEYS[name], down)

    def text(self):
        """What the program wrote since the last call, as a debugger would fetch it from its memory (RTT)."""
        r, at = self.bench.backend._r, self.symbols["_SEGGER_RTT"][0] + 24
        word = lambda a: int(re.findall(r"0x[0-9A-Fa-f]+", r.cmd(f"sysbus ReadDoubleWord {a:#x}"))[-1], 16)
        buf, size, wr, rd = (word(at + 4 * i) for i in range(1, 5))
        if not size:
            return ""
        out = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})\b", r.cmd(f"sysbus ReadBytes {buf:#x} {size}")))
        r.cmd(f"sysbus WriteDoubleWord {at + 16:#x} {wr}")
        return ((out[rd:] + out[:wr]) if wr < rd else out[rd:wr]).decode(errors="replace")

    def battery(self, volts):
        self._want[self.board.cell] = self._level_shape(volts)

    def restart_circuit(self, *a, **k):
        super().restart_circuit(*a, **k)
        self.board.pwl  # noqa: B018

    def volts(self, net, **span):
        return self.rail(f"v({self.board.named[net]})", **span)


def every_one(elf):
    """Each button, stick and trigger alone: what the simulated computer is told. Then the motors, as the game would run them."""
    bad = []

    def check(good, *what):
        print("ok " if good else "BAD", *what, flush=True)
        good or bad.append(what)
    with Gamepad(elf) as g:
        g.run(1)
        said = g.bench.beside.out
        told = lambda: bytes.fromhex(said["reports"][-1]["data"])       # noqa: E731
        check(said["ready"] and said["encrypted"], "paired and encrypted")
        rest, seen = told()[12:], {}        # 12 bytes of sticks and triggers, then the buttons
        for k in KEYS:
            g.key(k)
            g.run(0.05)
            seen[k] = told()[12:]
            g.key(k, False)
            g.run(0.05)
            check(seen[k] != rest and told()[12:] == rest, k, seen[k].hex())
        check(len(set(seen.values())) == len(KEYS), "no two buttons say the same")
        fields = lambda: {n: said["reports"][-1]["fields"][f] for n, f in zip(AXES, ("X", "Y", "Z", "Rz", "Brake", "Accelerator"))}       # noqa: E731
        for a in AXES:
            for way in (1, -1) if a[1] != "T" else (1,):
                g.axis(a, way)
                g.run(0.1)
                there = fields()
                g.axis(a, 0)
                g.run(0.1)
                off = {n: (v - 32768) / 32768 if n[1] != "T" else v / 1023 for n, v in there.items()}
                check(abs(off[a]) > 0.95 and all(abs(v) < 0.1 for n, v in off.items() if n != a), a, way, {n: round(v, 2) for n, v in off.items()})
        for at, (strong, weak) in (("first", (0, 70)), ("second", (100, 0)), ("third", (100, 40))):
            t = g.t
            g.bench.peer_say("out 3 " + bytes([3, 0, 0, strong, weak, 12, 0, 0]).hex())
            g.run(0.35)
            for side, pct in (("3", strong), ("4", weak)):
                i = [1e3 * g.rail(f"i(vi_m{side})", since=t + x, until=t + y)["mean"] for x, y in ((0.04, 0.05), (0.1, 0.12), (0.3, 0.35))]
                check((i[0] > 60) == bool(pct) and (not pct or pct > 90 or i[1] < 60) and i[2] < 1, f"{at} rumble, {pct} %, motor M{side}: mA", *(round(x) for x in i))
        check(not g.bench.state()["errors"], "nothing reported", g.bench.state()["errors"])
    return bad


if __name__ == "__main__":
    sys.exit(bool(every_one(sys.argv[1])))
