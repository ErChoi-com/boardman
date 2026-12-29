"""The board's nets: their volts where the circuit is simulated, else only the levels at the chip's pins."""
from __future__ import annotations

from ...cosim_live import LiveCosim
from ..events import AMPS, VOLTS, Batch, Event
from ..source import Source

MOVED = 0.02                    # of the supply: less isn't told
MOVED_A = 0.05                  # of the most a current was so far
CROWDED = 8                     # a net with more parts than this is a bus: it explains nothing


class CircuitSource(Source):
    order = 20

    @classmethod
    def fits(cls, run):
        return run.circuit is not None

    def open(self):
        from ....sch.netlist import parts_and_nets
        c, self.at = self.run.circuit, None
        wired = {n.lstrip("/"): pins for n, pins in parts_and_nets(c.bench.schematic)[1].items()}
        parts = {n: {r for r, *_ in pins} - {c.board.mcu_ref} for n, pins in wired.items() if c.node(n) != "0"}
        # what a part passes on from one net to the next; a supply moves nothing, whatever hangs on it
        small = {n: refs for n, refs in parts.items() if len(refs) <= CROWDED and not any(str(kind).startswith("power") for *_, kind in wired[n])}
        self.nets = {n: f"v({c.node(n)})" for n in wired}
        pins = {}
        for pin, q in c.plan["pins"].items():
            pins.setdefault(q["net"].lstrip("/"), []).append(f"pin:{pin}")
        self.needs = {n: (f"put:net:{n}", *(f"part:{r}" for r in sorted(refs)), *pins.get(n, ()), *(f"net:{m}" for m, others in small.items() if m != n and refs & others))
                      for n, refs in parts.items()}
        self.gives = {n: (f"net:{n}", *pins.get(n, ())) for n in parts}
        self.told, self.before, self.moving, self.most = {}, {}, set(), {}
        self._rows()                    # what was before isn't told
        self.cannot = [f"{ref} isn't in the simulated circuit: {why}" for ref, why in c.board.skipped]

    def close(self):
        pass

    def _rows(self) -> list:
        """The slices since the last time, with the moment the firmware could see each."""
        c, live = self.run.circuit, isinstance(self.run.circuit, LiveCosim) and self.run.circuit.live
        key = (id(c.board), id(c.trace))
        if self.at is None or self.at[0] != key:
            self.at = (key, c.trace[-1]["t"] if len(c.trace) else 0.0)
            return []
        new = []
        for k in range(len(c.trace) - 1, -1, -1):
            row = c.trace[k]
            if row["t"] <= self.at[1] + 1e-12:
                break
            new.append((c.t_renode0 + row["t"] - (0 if live else c.slice), row["v"]))
        if new:
            self.at = (key, c.trace[-1]["t"])
        return new[::-1]

    def take(self):
        c, out, last = self.run.circuit, Batch(), None
        least = MOVED * c.supply_volts() if len(c.trace) else 0.05
        for t, row in self._rows():
            last = row
            for net, needs in self.needs.items():
                if q := row.get(self.nets[net]):
                    self._net(out.events, t, net, needs, q, least)
            for label, src in c.board.currents.items():
                if q := row.get(f"i({src})"):
                    amps, was = q["mean"], self.told.get(src)
                    self.most[src] = most = max(self.most.get(src, 1e-4), abs(amps))
                    if was is None or abs(amps - was) > MOVED_A * most:
                        self.told[src] = amps
                        if was is not None:
                            out.events.append(Event(AMPS, f"amps:{label}", t, f"{label}: {was * 1e3:.3g} → {amps * 1e3:.3g} mA", value=amps, was=was,
                                                    needs=tuple(f"net:{n}" for n, x in self.needs.items() if f"part:{label.split(' ')[0]}" in x)))
        if last:
            out.now = {"circuit:engine": {k: v for k, v in c.live_info().items() if k in ("engine", "error")} if isinstance(c, LiveCosim) else {"engine": "exact"},
                       **{f"net:{n}": [round(q[k], 4) for k in ("last", "min", "max")] for n, v in self.nets.items() if (q := last.get(v))}}
        return out

    def _net(self, events: list, t: float, net: str, needs: tuple, q: dict, least: float):
        """Told when it begins to move and where it comes to rest; of one that swings within a slice, its mean."""
        was = self.before.get(net, q["last"])
        v = q["mean"] if q["max"] - q["min"] > abs(q["last"] - was) + least else q["last"]
        self.before[net] = q["last"]
        told = self.told.setdefault(net, v)
        rests = abs(q["last"] - was) < least / 4 or v == q["mean"]
        if abs(v - told) <= least:
            if rests:
                self.moving.discard(net)
            return
        if net in self.moving and not rests:
            return
        self.told[net] = v
        (self.moving.discard if rests else self.moving.add)(net)
        events.append(Event(VOLTS, f"net:{net}", t, f"{net}: {told:.2f} → {v:.2f} V", value=round(v, 4), was=round(told, 4), needs=needs, gives=self.gives[net]))


class LevelSource(Source):
    """The live run on ideal inputs: a net at a pin of the chip has the level there, or the volts that were given."""
    order = 20

    @classmethod
    def fits(cls, run):
        return run.circuit is None

    def open(self):
        self.cannot = ["This run has no circuit: only the nets at the chip's pins have a level, and it is an ideal one. Switch the bench to Circuit for real voltages."]

    def close(self):
        pass

    def take(self):
        b = self.run.bench
        now, volts = {}, {a["pin"]: b.volts[a["pin"]] for a in b.plan["analog"]}
        for pin, d in b.last.get("pins", {}).items():
            v = volts.get(pin, None if d.get("level") is None else (d["duty"] if d.get("duty") is not None else d["level"]) * b.top)
            if v is not None:
                now[f"net:{b.plan['pins'][pin]['net'].lstrip('/')}"] = [round(v, 3)]
        return Batch(now=now)
