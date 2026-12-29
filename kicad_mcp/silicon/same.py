"""Are the gates of a chip its Verilog? A proof by Yosys, for every input and for all time, where a test can only try some.

Three parts. Each register of the Verilog is found among the gates by its name. Each pair has the same clock, the same edge and the same
reset. And whatever the registers hold and the pins get, both come to the same outputs and the same next values: for that the registers are
taken out, so nothing is left that has a clock, and it doesn't matter how many clocks there are. So the gates do what the Verilog does from
whatever state the registers wake up in, which in a chip is any. A start value in the Verilog (`reg r = 1;`) isn't there in a chip: for a
register that has one, is read, and isn't surely set by the chip's reset, the answer is "not checked".

"Not proven" isn't "different": a register that the tools moved or renamed has no partner, and then the answer is "not checked".
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from ..checks.verdict import verdict
from .fpga import WATCHERS, _quoted
from .planted import _said, yosys

SECONDS = 300.0
SHOWN = 6
REGISTER = re.compile(r"\$_(?:S?DFFE?|DFFSR|DLATCH|ALDFFE?|FF)_(\w*?)_?$")
NAME = "boardman_register_"


def _starts(exe: Path, first: dict, kept: Path, top: str, cwd: Path, seconds: float, clock: str | None, reset: str | None, active: int) -> list[str]:
    """The registers whose start value the Verilog gives, and that the chip's own reset doesn't surely set. first: the design as it was read;
    kept: the same for Yosys. It is simplified with the reset held: a register then is a constant (its reset doesn't wait for the clock), or gets
    one with each clock of the chip."""
    names = _names(first)
    init = {b for v in first["netnames"].values() for b, x in zip(v["bits"], reversed(v["attributes"].get("init", "").rjust(len(v["bits"]), "x"))) if x in "01"}
    starts, seen, brought = {b for c in _registers(first).values() for b in c["connections"]["Q"] if b in init}, [], set()
    if starts and first["ports"].get(reset, {}).get("direction") in ("input", "inout"):
        text, out = kept.read_text(encoding="utf-8"), kept.with_suffix(".json")
        for other in ("01", "10"):          # and with the other start values, as one that begins and goes on with the same is a constant too
            kept.write_text(re.sub(r"(?m)^(\s*attribute \\init \d+')([01x]+)$", lambda m: m[1] + m[2].translate(str.maketrans("01", other)), text), encoding="utf-8")
            _said(exe, f"read_rtlil {_quoted(kept)}\nsetattr -set keep 1 a:init\nconnect -set {reset} 1'b{active}\nopt -fine\nsimplemap t:$*ff* t:$*latch*\nwrite_json {_quoted(out)}", cwd, seconds)
            module = json.loads(out.read_text(encoding="utf-8"))["modules"][top]
            pin, later = module["ports"].get(clock, {}).get("bits"), _names(module)
            seen.append({n: b for b, its in later.items() if b in ("0", "1") for n in its})
            for c in _registers(module).values():
                at = c["connections"]
                if set(at) == {"C", "D", "Q"} and at["C"] == pin and at["D"][0] in ("0", "1"):
                    brought |= later[at["Q"][0]]
        brought |= {n for n, b in seen[0].items() if seen[1].get(n) == b}
    lost = {min(names[b], key=lambda n: (len(n), n)) for b in starts if not names[b] & brought}
    return sorted(lost, key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)])


def _open(module: dict, pads: bool) -> str:
    """What of the gates nothing drives, or of either may let go of its wire: the proof takes both for whatever suits. pads: whether what the
    pads give out, and when, are pins of their own (layout.EXPOSE)."""
    names, inout = _names(module), {b for p in module["ports"].values() if p["direction"] == "inout" for b in p["bits"]}
    lets_go = {b for c in module["cells"].values() if c["type"] in ("$tribuf", "$_TBUF_") for b in c["connections"]["Y"]} - (inout if pads else set())
    # and a z that isn't in one of those
    lets_go |= {n for n, p in module["ports"].items() if p["direction"] == "output" and "z" in p["bits"]}
    lets_go |= {n for n, c in module["cells"].items() if any("z" in bits for way, bits in c["connections"].items() if c["port_directions"].get(way) == "input")}
    return _some(sorted({min(names.get(b, {str(b)}), key=lambda n: (len(n), n)) for b in lets_go}))


def _undriven(module: dict) -> str:
    """The wires that something reads and nothing drives, or what reads them."""
    names, reads = _names(module), {}
    made = {"0", "1", *(b for p in module["ports"].values() if p["direction"] != "output" for b in p["bits"])}
    for n, p in module["ports"].items():
        if p["direction"] == "output":
            reads.update(dict.fromkeys(p["bits"], n))
    for n, c in module["cells"].items():
        if c["type"] != "$tribuf":
            for port, bits in c["connections"].items():
                if c["port_directions"].get(port) == "output":
                    made.update(bits)
                else:
                    reads.update(dict.fromkeys(bits, n))
    return _some(sorted({min(names.get(b, {by}), key=lambda n: (len(n), n)) for b, by in reads.items() if b not in made}))


def _module(exe: Path, reads: list[str], top: str, more: list[str], cwd: Path, seconds: float, gates: bool, **pins) -> dict:
    """The design as Yosys's JSON, its registers single bits, with all their names."""
    with tempfile.TemporaryDirectory(prefix="boardman-same-", ignore_cleanup_errors=True) as tmp:
        first, out, kept = (Path(tmp) / n for n in ("first.json", "design.json", "kept.il"))
        bits = "simplemap t:$*ff* t:$*latch*"
        _said(exe, "\n".join([*reads, f"hierarchy -top {top}", "proc", f"delete {' '.join(f't:${c}' for c in WATCHERS)}", "flatten", *more, "memory_map", "opt_clean",
                              f"write_rtlil {_quoted(kept)}", "design -push-copy", "tribuf", "opt_clean", bits, f"write_json {_quoted(first)}", "design -pop",
                              # what is left open may become what suits in the Verilog, never in the gates: they are what is there
                              "setattr -unset init w:*", *(["opt_expr", "opt_clean"] if gates else ["opt -full"]),
                              "dffunmap", "opt_clean", "splitnets -ports", bits, "opt_clean", f"write_json {_quoted(out)}"]), cwd, seconds)
        first, module = (json.loads(f.read_text(encoding="utf-8"))["modules"][top] for f in (first, out))
        if open_ := _open(first, bool(more)):
            raise LookupError(f"an output that lets go of its wire can't be compared: {open_}")
        if gates and (open_ := _undriven(first)):
            raise LookupError(f"nothing in the gates drives {open_}")
        module["starts"] = [] if gates else _starts(exe, first, kept, top, cwd, seconds, **pins)
    module["cells"] = {c: v for c, v in module["cells"].items() if v["type"].startswith("$") or v["connections"]}       # a supply's pad has no signal
    if strange := sorted({v["type"] for v in module["cells"].values() if not v["type"].startswith("$")}):
        raise ValueError(f"it isn't known here what {_some(strange)} does")
    return module


def _names(module: dict) -> dict:
    """{a wire's number in Yosys: its names}."""
    out: dict = {}
    for name, net in module["netnames"].items():
        for i, bit in enumerate(net["bits"]):
            out.setdefault(bit, set()).add(name if len(net["bits"]) == 1 else f"{name}[{i + net.get('offset', 0)}]")
    return out


def _registers(module: dict) -> dict:
    return {c: v for c, v in module["cells"].items() if re.match(r"\$_\w*(?:FF|LATCH)", v["type"])}


def _moves(module: dict, cell: dict, to: dict) -> tuple:
    """What the register does besides its next value: (its kind with edge, reset level and reset value, {what: the pin or register that drives it})."""
    pins = {p["bits"][0]: n for n, p in module["ports"].items() if p["direction"] != "output"}
    return cell["type"], {p: pins.get(b[0]) or to.get(b[0]) or b[0] for p, b in sorted(cell["connections"].items()) if p not in "DQ"}


def _still(module: dict, partners: dict) -> dict:
    """The module without its registers: what each holds is a pin that comes in, and its next value one that goes out. No names but the pins'."""
    ports, cells = dict(module["ports"]), dict(module["cells"])
    for c, k in partners.items():
        pins = cells.pop(c)["connections"]
        ports[f"{NAME}{k}"] = {"direction": "input", "bits": pins["Q"]}
        ports[f"{NAME}{k}_next"] = {"direction": "output", "bits": pins["D"]}
    return {**module, "ports": ports, "cells": cells, "netnames": {n: {"hide_name": 0, "bits": p["bits"], "attributes": {}} for n, p in ports.items()}}


def same(design: list[str], gates: list[str], top: str, cwd: Path, more: list[str] = (), seconds: float = SECONDS, clock: str | None = None, reset: str | None = None, active: int = 0) -> dict:
    """The verdict {status, passed, why?, registers} on gates against design, each as Yosys's lines that read it. more: Yosys's commands
    for both, once they are flat. clock, reset: the chip's pins for them; active: the level that resets."""
    exe = yosys()
    try:
        a, b = (_module(exe, reads, top, list(more), cwd, seconds, reads is gates, clock=clock, reset=reset, active=active) for reads in (design, gates))
    except LookupError as e:
        return verdict([], str(e.args[0]))
    for n, p in a["ports"].items():         # a pad: the gates have the way out as a pin of its own (layout.EXPOSE)
        if p["direction"] == "inout" and b["ports"].get(n, p)["direction"] == "input":
            p["direction"] = "input"
    if {n: p["direction"] for n, p in a["ports"].items()} != {n: p["direction"] for n, p in b["ports"].items()}:
        return verdict([], f"their pins differ: {', '.join(sorted(a['ports'].keys() ^ b['ports'].keys())[:SHOWN])}")
    if starts := a.pop("starts"):
        return verdict([], f"{len(starts)} registers have a start value that the reset doesn't surely replace, and a chip has no start values: {_some(starts)}")
    b.pop("starts")
    names, ra, rb = (_names(a), _names(b)), _registers(a), _registers(b)
    by_name = {n: c for c, v in rb.items() for n in names[1].get(v["connections"]["Q"][0], ())}
    pairs: dict = {}
    for c, v in ra.items():
        its = {by_name[n] for n in names[0].get(v["connections"]["Q"][0], ()) if n in by_name}
        if len(its) == 1:
            pairs[c] = its.pop()
    told = {c: min(names[0].get(ra[c]["connections"]["Q"][0], {c}), key=len) for c in ra}
    left, lost = set(rb) - set(pairs.values()), sorted(told[c] for c in set(ra) - set(pairs))
    if twice := sorted(told[c] for c, g in pairs.items() if list(pairs.values()).count(g) > 1):
        return {**verdict([], f"{len(twice)} registers of the Verilog are fewer among the gates: {_some(twice)}"), "registers": len(rb)}
    if left or lost:
        return {**verdict([], f"{len(left)} of the gates' {len(rb)} registers have no partner by name in the Verilog, and {len(lost)} of its {len(ra)} none among the gates"
                          + (f": {_some(lost)}" if lost else "")), "registers": len(rb)}
    number = {c: i for i, c in enumerate(pairs)}
    to_a = {ra[c]["connections"]["Q"][0]: f"{NAME}{i}" for c, i in number.items()}
    to_b = {rb[pairs[c]]["connections"]["Q"][0]: f"{NAME}{i}" for c, i in number.items()}
    wrong, unknown = [], []
    for c, g in pairs.items():
        x, y = _moves(a, ra[c], to_a), _moves(b, rb[g], to_b)
        if any(isinstance(v, int) for v in (*x[1].values(), *y[1].values())):       # Yosys's own number: the two count each for itself
            unknown.append(told[c])
        elif x != y:
            wrong.append(told[c])
    if wrong:
        return {**verdict([{"registers": sorted(wrong)}], f"{len(wrong)} registers have another clock, edge or reset than in the Verilog: {_some(sorted(wrong))}"), "registers": len(rb)}
    if unknown:
        return {**verdict([], f"what clocks or resets {len(unknown)} registers goes through other gates than in the Verilog, and wasn't compared: {_some(sorted(unknown))}"), "registers": len(rb)}
    with tempfile.TemporaryDirectory(prefix="boardman-same-", ignore_cleanup_errors=True) as tmp:
        f = Path(tmp) / "both.json"
        f.write_text(json.dumps({"modules": {"gold": _still(a, number), "gate": _still(b, {pairs[c]: i for c, i in number.items()})}}), encoding="utf-8")
        # for every 0 and 1 first; then, for what the Verilog leaves open (x), with that in mind
        said = _said(exe, "\n".join([f"read_json {_quoted(f)}", "equiv_make gold gate both", "hierarchy -top both", "opt_clean", "equiv_struct", "equiv_simple", "equiv_simple -undef",
                                     "equiv_status"]), cwd, seconds)
    if "Equivalence successfully proven" in said:
        return {**verdict([]), "registers": len(rb)}
    back = {f"{NAME}{i}": told[c] for c, i in number.items()}
    open_ = sorted({back.get(n, n) for n in re.findall(r"Unproven \$equiv \S+: \\(\S+?)(?:_next)?_gold", said)})
    return {**verdict([], f"not proven for {len(open_) or 'some'} outputs or registers: {_some(open_)}"), "registers": len(rb)}


def _some(names: list[str]) -> str:
    return ", ".join(names[:SHOWN]) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")
