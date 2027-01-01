"""A baked circuit inside the firmware's simulator, beside the chip: what cosim_live tells Renode or the JavaScript simulators for it.

Each class wraps a running backend from outside: `run_model` tries a model on its own, `start` lets the circuit drive the chip's pins from now on,
`stop` gives them back to the bench. What it changes in a simulator (polled registers kept, a longer quantum) lasts from start to stop."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from .backend_renode import RENODE_START_S, RenodeBackend, RenodeError, _mon_path
from .bench_worker import WorkerBackend
from .fwsim import SimError

BAKE = Path(__file__).resolve().parents[1] / "data" / "bake"
NAME = "liveCircuit"            # its name in Renode
QUANTUM_S = (0.001, 0.0001)     # virtual time between two meetings of the processor and Renode's clock when no timer needs one, live and
                                # Renode's own: each costs about as much as 100 us of running, and timers fire on time anyway
POLL_KEPT = 4                   # a register the firmware reads over and over, with no other access between, is really read every 4th time
USB_ISTR = 0x44                 # of BoardmanStm32Usb, the only USB model with a host
NO_OPERATING_POINT = "the baked circuit has no operating point"


class _Chip:
    def __init__(self, backend):
        self.backend = backend

    def _hold_off(self):
        """The bench goes on giving its inputs at every step; the circuit has the pins now, so they go nowhere."""
        self.backend.set_inputs = lambda *a, **k: []

    def _let_in(self):
        self.backend.__dict__.pop("set_inputs", None)


class RenodeChip(_Chip):
    """data/bake/LiveCircuit.cs, a peripheral of the machine."""

    def __init__(self, backend):
        super().__init__(backend)
        self._made = self._kept = None          # the Renode that has the object, and the one that keeps polled registers

    def _do(self, what: str, *text) -> str:
        """One call of the object in Renode that has the circuit; it is made at the first one."""
        r = self.backend._r
        if self._made is not r:
            for f in ("BakedCircuit.cs", "LiveCircuit.cs"):
                r.cmd(f"include {_mon_path(BAKE / f)}", RENODE_START_S)
            r.cmd(f'machine LoadPlatformDescriptionFromString "{NAME}: Miscellaneous.LiveCircuit @ sysbus"', RENODE_START_S)
            self._made = r
        return r.cmd(" ".join([f"sysbus.{NAME} {what}", *(f'"{t}"' for t in text)])).strip()

    def _file(self, name: str, what: dict | None = None) -> str:
        f = self.backend.dir.resolve() / name
        if what is not None:
            f.write_text(json.dumps(what), encoding="utf-8")
        return f.as_posix()

    def run_model(self, question: dict) -> dict:
        f = self._file("bake_try.json", question)
        self._do("Try", f)
        return json.loads(Path(f).read_text(encoding="utf-8"))

    def start(self, spec: dict):
        b, p, timers = self.backend, self.backend.plan, {}
        n_af = p.get("timer_n_af") or ()
        for q in spec["pins"]:
            own, q["timers"] = p["pins"][q["name"]], {}
            if own["timer"]:
                q["timers"]["-1"] = [*own["timer"], bool(own.get("timer_n"))]
            for key, t in p["timer_af"].items():
                at, af = key.split("@")
                if at == f"{q['port']}#{q['line']}":
                    q["timers"][af] = [*t, key in n_af]
            timers.update({t[0]: {"at": p["timers"][t[0]], "moe": t[0] in b._moe} for t in q["timers"].values() if t[0] in p["timers"]})
        # every pin of the circuit is held from now on: the hooks for pulls see to the others only
        mine = {q["name"] for q in spec["pins"]}
        b.set_inputs({d["pin"]: b._levels.get(d["pin"]) or 0 for d in p["digital"] if d["pin"] in mine}, dict(b._volts), frozenset())
        self._hold_off()
        if p["gpio_layout"] == "v2":
            free: dict = {q["port"]: [] for q in p["pins"].values()}
            for d in p["digital"] + p["analog"]:
                q = p["pins"][d["pin"]]
                if d["pin"] not in mine:
                    free[q["port"]].append(f"{q['line']} {({'up': 1, 'down': 2}).get(q['pull_external'], 0)}")
            for port, lines in free.items():
                self._do("Pulls", port, ";".join(lines))
        spec = {**spec, "timers": timers, "layout": p["gpio_layout"], "adc": p["adc"] or None, "schmitt": [0.3, 0.45, 0.398] if "io" not in p else [p["io"]["vil"][0], *p["io"]["vih"]]}
        if "ok" not in self._do("Attach", self._file("bake_live.json", spec)):
            raise RenodeError(NO_OPERATING_POINT)
        if not p.get("peer"):                   # a radio link has a time step of its own
            b._r.cmd(f'emulation SetGlobalQuantum "{QUANTUM_S[0]}"')
        for at in self._polled():
            b._r.cmd(f"cpu EnableReadCache {at} 1 {POLL_KEPT}")
        self._kept = b._r

    def _polled(self) -> list:
        """Registers firmware waits on and whose reading changes nothing: the pins' levels and the USB's events. Each real read
        leaves the simulated processor and costs as much as some 50 instructions."""
        b = self.backend
        out = [at for (_, name), at in zip(b._reg_index, b._addrs) if name == "IDR"]
        if b.plan["usb"]:
            got = b._r.py("print([int(q.RegistrationPoint.Range.StartAddress) for q in _bus.GetRegisteredPeripherals() "
                          "if q.Peripheral.GetType().Name == 'BoardmanStm32Usb'])")
            out += [int(at) + USB_ISTR for at in re.findall(r"\d+", got)]
        return out

    def stop(self):
        b = self.backend
        self._let_in()
        if b.process is None or self._made is not b._r:
            return
        self._do("Detach")
        if self._kept is b._r:                  # Renode has no way to end it: from a count no run reaches
            self._kept = None
            if not b.plan.get("peer"):
                b._r.cmd(f'emulation SetGlobalQuantum "{QUANTUM_S[1]}"')
            for at in self._polled():
                b._r.cmd(f"cpu EnableReadCache {at} {2 ** 62} {2 ** 62 + 1}")
        b._hooks.clear()                        # Pulls() took their place

    def set(self, changes: list):
        self._do("Set", ";".join(" ".join(repr(float(x)) for x in c) for c in changes))

    def rows(self) -> dict:
        f = self._file("bake_rows.bin")
        n, spent, state = re.search(r"(\d+) (\S+) (ok|failed)", self._do("Drain", f)).groups()
        return {"n": int(n), "spent": float(spent), "failed": state != "ok", "rows": Path(f).read_bytes()}


class WorkerChip(_Chip):
    """data/bake/live.mjs, in the worker process of avr8js or rp2040js."""

    def _do(self, do: str, **what) -> dict:
        return self.backend._call({"op": "live", "do": do, **what})

    def run_model(self, question):
        return self._do("try", q=question)

    def start(self, spec):
        self._hold_off()
        if not self._do("start", **spec)["ok"]:
            raise SimError(NO_OPERATING_POINT)

    def stop(self):
        self._let_in()
        if self.backend.process is not None:
            self._do("stop")
            self.backend._sent = ({}, {})

    def set(self, changes):
        self._do("set", changes=changes)

    def rows(self):
        r = self._do("rows")
        return {**r, "rows": base64.b64decode(r["rows"])}


def chip_of(backend):
    """The one for this backend, or None: its simulator can't run a circuit beside the firmware."""
    return next((cls(backend) for kind, cls in ((RenodeBackend, RenodeChip), (WorkerBackend, WorkerChip)) if isinstance(backend, kind)), None)
