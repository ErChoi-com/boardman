"""Are the gates of a chip its Verilog? A proof by Yosys, for every input and for all time, where a test can only try some.

Three parts. Each register of the Verilog is found among the gates by its name. Each pair has the same clock, the same edge and the same
reset. And whatever the registers hold and the pins get, both come to the same outputs and the same next values: for that the registers are
taken out, so nothing is left that has a clock, and it doesn't matter how many clocks there are. So the gates do what the Verilog does from
whatever state the registers wake up in, which in a chip is any. A start value in the Verilog (`reg r = 1;`) isn't there in a chip: for a
register that has one, is read, and has no reset, the answer is "not checked".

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


def _starts(first: dict, module: dict, reset: str | None) -> set[str]:
    """The registers whose start value the Verilog gives, and that no reset brings there. first: the design as it was read; module: once Yosys
    has found which registers the clock resets."""
    init = {b: n if len(v["bits"]) == 1 else f"{n}[{i}]" for n, v in first["netnames"].items() for i, (b, x) in
            enumerate(zip(v["bits"], reversed(v["attributes"].get("init", "").rjust(len(v["bits"]), "x")))) if x in "01"}
    driven = {b: c["connections"]["A"][0] for c in module["cells"].values() if c["type"] in ("$_NOT_", "$not", "$logic_not") for b in c["connections"]["Y"][:1]}
    pin = module["ports"].get(reset, {}).get("bits", [None])[0]

    def by_reset(bit) -> bool:
        for _ in range(9):
            if bit == pin:
                return True
            bit = driven.get(bit)
        return False
    names = _names(module)
    brought = {n for c in _registers(module).values() if re.match(r"\$_SDFF", c["type"]) and by_reset(c["connections"]["R"][0]) for n in names[c["connections"]["Q"][0]]}
    return {init[b] for c in _registers(first).values() if not {"R", "S", "AD", "L"} & set(c["connections"]) for b in c["connections"]["Q"] if b in init} - brought


def _module(exe: Path, reads: list[str], top: str, more: list[str], cwd: Path, seconds: float, reset: str | None) -> dict:
    """The design as Yosys's JSON, its registers single bits, with all their names."""
    with tempfile.TemporaryDirectory(prefix="boardman-same-", ignore_cleanup_errors=True) as tmp:
        first, second, out = (Path(tmp) / f"{n}.json" for n in ("first", "second", "design"))
        bits = "simplemap t:$*ff* t:$*latch*"
        _said(exe, "\n".join([*reads, f"hierarchy -top {top}", "proc", f"delete {' '.join(f't:${c}' for c in WATCHERS)}", "flatten", *more, "memory_map",
                              "design -push-copy", "opt_clean", bits, f"write_json {_quoted(first)}", "design -pop", "setattr -unset init w:*", "opt -full",
                              "design -push-copy", bits, f"write_json {_quoted(second)}", "design -pop", "dffunmap", "opt_clean", "splitnets -ports", bits, "opt_clean",
                              f"write_json {_quoted(out)}"]), cwd, seconds)
        first, second, module = (json.loads(f.read_text(encoding="utf-8"))["modules"][top] for f in (first, second, out))
    module["starts"] = _starts(first, second, reset)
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


def same(design: list[str], gates: list[str], top: str, cwd: Path, more: list[str] = (), seconds: float = SECONDS, reset: str | None = None) -> dict:
    """The verdict {status, passed, why?, registers} on gates against design, each as Yosys's lines that read it. more: Yosys's commands
    for both, once they are flat. reset: the pin that resets the chip."""
    exe = yosys()
    a, b = (_module(exe, reads, top, list(more), cwd, seconds, reset) for reads in (design, gates))
    for n, p in a["ports"].items():         # a pad: the gates have the way out as a pin of its own (layout.EXPOSE)
        if p["direction"] == "inout" and b["ports"].get(n, p)["direction"] == "input":
            p["direction"] = "input"
    if {n: p["direction"] for n, p in a["ports"].items()} != {n: p["direction"] for n, p in b["ports"].items()}:
        return verdict([], f"their pins differ: {', '.join(sorted(a['ports'].keys() ^ b['ports'].keys())[:SHOWN])}")
    if starts := sorted(a.pop("starts"), key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)]):
        return verdict([], f"{len(starts)} registers have a start value and no reset, and a chip has no start values: {_some(starts)}")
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
