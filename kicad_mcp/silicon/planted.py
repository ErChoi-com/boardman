"""Do a chip's tests test it? Small faults are planted in its Verilog, one at a time, and its test.py runs on each: a wire always 0,
always 1 or upside down. A fault that no test notices is a line the tests say nothing about.

Yosys chooses the places, evenly over the chip, and puts all the faults into one Verilog with an extra input that says which one is there. So
the chip is compiled once and hundreds of faults take seconds. A fault that no test noticed may change nothing that a pin ever shows:
Yosys tries to prove that, and only a proven one is left out of the count.

In a chip made of ready blocks (blocks.py) the faults go into what joins them and into its own Verilog: the blocks have had theirs.

What this can't say: that the tests ask for the right thing. A chip that does the wrong thing as its tests want scores full marks.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .build import FAULT_PORT, FAULT_WIDTH, VERILATOR_ENV, VERILATOR_NAMES, _find, _kept, _run, build, builds_dir, shortened
from . import blocks
from .description import Description, load
from .fpga import NO_FAULTS, WATCHERS, _quoted, _reads

FAULTS = 200                # of a chip with fewer places for one, all of them
ENOUGH = 0.95               # of the faults that change something. The share that studies of test benches ask for (arXiv 2608.12635)
SECONDS = 45.0              # for running the tests on them; what is not run by then is told
PROOF_S = 8.0               # for one proof that a fault changes nothing, and
PROOFS_S = 30.0             # for all of them: one that isn't proven by then counts as missed
HOLDS = re.compile(r"\$(?:\w*ff\w*|\w*latch\w*|sr|mem\w*)")          # Yosys's cells that hold something
SHOWN = 8
PATIENCE = 4                # times the work a test needs on the chip without a fault, before it counts as waiting for ever
YOSYS_HOW = "Linux: apt install yosys. Windows: in MSYS2, pacman -S mingw-w64-ucrt-x86_64-yosys"
ROUND = 6                   # cells from a register back to itself, at most, for it to count
SAYS = {"const0": "always 0", "const1": "always 1", "inv": "upside down", "cnot0": "upside down while another bit is 0", "cnot1": "upside down while another bit is 1"}
CHILD = """import sys
sys.path[0] = sys.argv[1]
sys.path.append("")
from kicad_mcp.silicon.planted import _child
_child(*sys.argv[2:])
"""


def yosys() -> Path:
    from .fpga_families import TOOLS_ENV
    return _find(TOOLS_ENV, ("yosys",), _find(VERILATOR_ENV, VERILATOR_NAMES).parent, YOSYS_HOW)


def _said(exe: Path, script: str, cwd: Path, seconds: float) -> str:
    with tempfile.TemporaryDirectory(prefix="boardman-yosys-", ignore_cleanup_errors=True) as tmp:
        f = Path(tmp) / "run.ys"
        f.write_text(script, encoding="utf-8")
        r = _run([exe, "-Q", "-T", "-s", f], cwd, seconds, exe)
    if r.returncode:
        errors = [ln for ln in (r.stdout + r.stderr).splitlines() if "ERROR" in ln]
        raise ValueError(f"Yosys: {shortened(chr(10).join(errors) or r.stderr or r.stdout, 'yosys')}")
    return r.stdout


def plant(desc: Description, many: int) -> tuple[Path, list[dict]]:
    """(the Verilog with the faults in it, [{at: file:line, line, fault}], the first of them being number 1)."""
    exe = yosys()
    h = hashlib.sha256(repr((9, many, desc.top, _run([exe, "-V"], desc.folder, 60, exe).stdout)).encode())
    for f in sorted(p for p in desc.folder.rglob("*") if p.suffix in (".v", ".sv", ".vh", ".svh", ".hex", ".mem", ".bin") and p.is_file()):
        h.update(f.as_posix().encode() + b"\0" + f.read_bytes())

    def make(d: Path):
        base, chosen = _quoted(d / "base.il"), d / "chosen.txt"
        own = [f"setattr -mod -set keep_hierarchy 1 {b} $paramod*\\\\{b} $paramod*\\\\{b}\\\\*" for b in blocks.ready(desc)]
        said = _said(exe, "\n".join([*_reads(desc), f"hierarchy -check -top {desc.top}", "proc", *own, f"delete {' '.join(f't:${c}' for c in WATCHERS)}", "flatten",
                              # a register that waits is one with an enable, not one that feeds itself: upside down it would swing with every clock
                              "opt_expr", "opt_dff -nosdff", "wreduce", "opt_clean -purge", f"write_rtlil {base}", f"write_json {_quoted(d / 'base.json')}", f"mutate -list {2 * many} -seed 1 {desc.top}",
                              f"scc -all_cell_types -max_depth {ROUND} -select", "select -list % t:$add t:$sub t:$mux t:$pmux t:$*dff* %u %u %u %u %i"]), desc.folder, 120)
        lines = [ln for ln in said.splitlines() if ln.startswith("mutate -mode ")]
        # a counter with a bit upside down often only counts in another order, and no pin shows that: there, bits are always 0 or always 1
        counts = {ln.strip().split("/", 1)[1] for ln in said.splitlines() if ln.startswith(f"{desc.top}/")}
        lines = [ln for ln in lines if ln.startswith("mutate -mode const") or re.search(r"-cell (\S+)", ln)[1] not in counts]
        lines = [ln for ln in lines if not re.search(r"-cell \$memrd\S* -port EN ", ln)][:many]     # Yosys can't write one that isn't always on
        chosen.write_text("\n".join(lines), encoding="utf-8")
        ctrl = [ln.replace("mutate ", f"mutate -ctrl {FAULT_PORT} {FAULT_WIDTH} {i} ", 1) for i, ln in enumerate(lines, 1)]
        if not ctrl:            # nothing to plant a fault in: a chip of wires
            raise ValueError(f"{desc.part} has no logic to plant a fault in")
        _said(exe, "\n".join([f"read_rtlil {base}", *ctrl, "pmuxtree", "opt_clean", f"write_verilog -noattr {_quoted(d / 'planted.v')}"]), desc.folder, 120)
        v = d / "planted.v"
        v.write_text(f"/* verilator lint_off {' */ /* verilator lint_off '.join((*NO_FAULTS, 'CASEOVERLAP', 'CASEINCOMPLETE', 'LATCH'))} */\n" + _once(v.read_text(encoding="utf-8")), encoding="utf-8")
    builds_dir().mkdir(parents=True, exist_ok=True)
    d = _kept(f"planted-{h.hexdigest()[:16]}", make)
    return d / "planted.v", [_told(desc, ln) for ln in (d / "chosen.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]


def _once(verilog: str) -> str:
    """Which fault it is, worked out once and kept, and not in each step of the clock: nearly twice as quick."""
    chosen = re.compile(rf"^  assign (\w+) = {FAULT_PORT} == ({FAULT_WIDTH}'h[0-9a-f]+);$", re.M)
    for name in (names := [m[1] for m in chosen.finditer(verilog)]):
        verilog = verilog.replace(f"  wire {name};\n", f"  reg {name};\n", 1)
    if len(names) != verilog.count(f"{FAULT_PORT} == "):
        raise ValueError("Yosys wrote the choice of a fault in another way than boardman knows")
    return chosen.sub(lambda m: f"  always @(posedge {FAULT_PORT}[{FAULT_WIDTH - 1}]) {m[1]} <= {FAULT_PORT}[{FAULT_WIDTH - 2}:0] == {m[2].replace(str(FAULT_WIDTH), str(FAULT_WIDTH - 1), 1)};", verilog)


def _told(desc: Description, line: str) -> dict:
    """Yosys's line of a fault in words: where it is and what is wrong there."""
    of = dict(re.findall(r"-(mode|port|portbit|wire|wirebit) (\S+)", line))
    places = re.findall(r"-src (.+?):(\d+)\.\d+(?:-\d+\.\d+)?(?= -|$)", line)
    out = {}
    if places:
        name, n = places[-1]            # the last is the narrowest
        f = desc.folder / name
        text = f.read_text(encoding="utf-8", errors="replace").splitlines() if f.is_file() else []
        out = {"at": f"{Path(name).name}:{n}", **({"line": text[int(n) - 1].strip()[:100]} if 0 < int(n) <= len(text) else {})}
    bit = f"{of['wire']}[{of.get('wirebit', 0)}]" if "wire" in of else f"bit {of.get('portbit', 0)} of {'the result' if of.get('port') in ('Y', 'Q') else 'an operand'}"
    return {**out, "fault": f"{bit} {SAYS.get(of.get('mode'), of.get('mode'))}"}


def _in_step(module: dict, desc: Description) -> set[str]:
    """The registers of a module of Yosys's JSON that move together, from the chip's own reset: they have it, and the same edge of one pin for a
    clock. A proof over several clocks takes all registers for such."""
    pins = {b for p in module["ports"].values() if p["direction"] == "input" for b in p["bits"]}
    reset = module["ports"].get(desc.reset, {}).get("bits")
    groups: dict = {}
    for n, c in module["cells"].items():
        if c["type"] in ("$adff", "$adffe") and c["connections"]["ARST"] == reset and int(c["parameters"]["ARST_POLARITY"], 2) == desc.reset_active and set(c["connections"]["CLK"]) <= pins:
            groups.setdefault((*c["connections"]["CLK"], int(c["parameters"]["CLK_POLARITY"], 2)), set()).add(n)
    return max(groups.values(), key=len, default=set())


def _wires(cell: dict) -> str:
    """The pins of a cell in Yosys's JSON, as Verilog has them in a module's head."""
    return ", ".join(f"{way} [{len(bits) - 1}:0] {p}" for p, way in cell["port_directions"].items() if (bits := cell["connections"].get(p)))


def _changes_nothing(exe: Path, planted: Path, desc: Description, line: str) -> bool:
    """Whether it is proven that the chip with this one fault (its line of Yosys's) does at every pin, for all time, what it does without. First with
    its registers taken out: whatever they hold, each gets the same next value, clock and reset, and each pin is the same. Then with those that move
    in step left in, as a counter may only count its own steps in another order: over all that both chips can come to from their reset. The ready
    blocks stay outside: what goes to them counts as a pin, and what comes from them may be anything."""
    base = _quoted(planted.with_name("base.il"))
    design = json.loads(planted.with_name("base.json").read_text(encoding="utf-8"))["modules"]
    cells = design[desc.top]["cells"]
    ready = [n for n, c in cells.items() if int(design.get(c["type"], {}).get("attributes", {}).get("keep_hierarchy", "0"), 2)]
    # a register is made a block whose inside nobody knows, and then goes outside like the ready ones
    holds = {n: f"boardman_holds_{i}" for i, (n, c) in enumerate(cells.items()) if HOLDS.fullmatch(c["type"])}
    inside = _in_step(design[desc.top], desc)

    def both(steps: str, out: set[str]) -> str:
        outside = [*ready, *(holds[n] for n in out)]
        boxes = ["read_verilog -lib <<BOXES", *(f"module {holds[n]}({_wires(cells[n])}); endmodule" for n in out), "BOXES", f"cd {desc.top}",
                 *(f"rename {n} {holds[n]}\nchtype -set {holds[n]} {holds[n]}" for n in out), "cd .."] if out else []
        out_there = [*boxes, f"expose -evert {' '.join(f'{desc.top}/{n}' for n in outside)}", f"hierarchy -top {desc.top}"] if outside else []
        # as plant() writes the chip: of two that are chosen at once both count, and what the Verilog leaves open is 0, not what suits the proof
        made = "\n".join("\n".join(["design -reset", f"read_rtlil {base}", fault, *out_there, "setattr -mod -unset keep_hierarchy *", "flatten", "pmuxtree", "setundef -undriven -zero", steps, "splitnets -ports",
                                    "opt_clean -purge", f"rename {desc.top} {m}", f"design -stash {m}"]) for m, fault in (("gold", ""), ("gate", line)))
        return f"{made}\ndesign -copy-from gold -as gold gold\ndesign -copy-from gate -as gate gate"
    equal = "equiv_make gold gate equiv\nhierarchy -top equiv\nopt_clean\nequiv_simple\n"
    try:
        if "Equivalence successfully proven" in _said(exe, f"{both('opt -fine', set(holds))}\n{equal}equiv_status", desc.folder, PROOF_S):
            return True
    except (ValueError, subprocess.TimeoutExpired):
        pass
    try:
        if not inside or re.search(r"-port \\?(CLK|ARST) ", line):
            return False
        moves = both("opt -fine\nasync2sync\nopt -fine", set(holds) - inside)
        if "Equivalence successfully proven" in _said(exe, f"{moves}\n{equal}equiv_induct -seq 4\nequiv_status", desc.folder, PROOF_S):
            return True
        abc = exe.with_name("yosys-abc" + exe.suffix)
        if not abc.is_file():
            return False
        with tempfile.TemporaryDirectory(prefix="boardman-proof-", ignore_cleanup_errors=True) as tmp:
            aig = Path(tmp) / "both.aig"
            _said(exe, f"{moves}\nmiter -equiv -flatten gold gate both\nhierarchy -top both\nopt -full\ntechmap\nopt\ndffunmap\nzinit -all\nopt_clean\naigmap\n"
                  f"write_aiger {_quoted(aig)}", desc.folder, PROOF_S)
            return "Property proved" in _run([abc, "-c", f"read_aiger both.aig; pdr -T {PROOF_S / 2:g}"], Path(tmp), PROOF_S, abc).stdout
    except (ValueError, subprocess.TimeoutExpired):
        return False


def faults(desc: Description, tests: list[str], sentences: dict[str, list[str]], many: int = FAULTS, seconds: float = SECONDS) -> dict:
    """{planted, noticed, change_nothing?, missed?, missed_at?: [{at, line, fault, times?}], not_run?, notice_nothing?: [the tests that noticed none],
    unproven?: [the sentences whose tests noticed none], share, why?}. sentences: {its number: [its tests]}.
    why: what keeps this from showing that the tests are good."""
    planted, where = plant(desc, many)
    build(replace(desc, sources=(planted,)), planted=True)      # once, before the hands ask for it
    end = time.time() + seconds
    numbers = list(range(1, len(where) + 1))
    first = _run_on(desc, planted, numbers, tests, end)
    if first["trouble"]:
        return {"planted": len(where), "noticed": 0, "why": first["trouble"]}
    by = first["by"]
    credited = {t for t in by.values() if t}
    for number, its in sentences.items():       # the tests stop at the first that notices, so a later one may only seem idle
        if its and not credited & set(its):
            more = _run_on(desc, planted, numbers, its, max(end, time.time() + seconds / 5), until=True)
            credited |= {t for t in more["by"].values() if t}
    missed = [k for k in numbers if by.get(k, 0) is None]
    exe, lines = yosys(), planted.with_name("chosen.txt").read_text(encoding="utf-8").splitlines()
    # with half of them missed no proof can save the tests
    until = time.time() + (PROOFS_S if 2 * len(missed) < len(by) else 0)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        same = dict(zip(missed, pool.map(lambda k: time.time() < until and _changes_nothing(exe, planted, desc, lines[k - 1]), missed)))
    nothing = [k for k in missed if same[k]]
    missed = [k for k in missed if not same[k]]
    ran, noticed = len(by), sum(1 for t in by.values() if t)
    counted = noticed + len(missed)
    out = {"planted": len(where), "noticed": noticed, **({"change_nothing": len(nothing)} if nothing else {}), **({"missed": len(missed)} if missed else {}),
           "share": round(noticed / counted, 3) if counted else None, **({"not_run": len(where) - ran} if ran < len(where) else {})}
    if missed:
        places: dict = {}
        for k in missed:
            w = where[k - 1]
            places.setdefault(w.get("at"), []).append(w)
        out["missed_at"] = [w[0] | ({"times": len(w)} if len(w) > 1 else {})
                            for w in sorted(places.values(), key=len, reverse=True)[:SHOWN]]
    if idle := [n for n, its in sentences.items() if its and not credited & set(its)]:
        out["unproven"] = idle
    if counted and noticed / counted < ENOUGH:
        out["why"] = f"its tests missed {len(missed)} of {counted} planted faults ({100 * noticed / counted:.0f} % noticed, {100 * ENOUGH:.0f} % is enough): see missed_at"
    elif ran < len(where) / 2:
        out["why"] = f"only {ran} of {len(where)} planted faults were tried in {seconds:g} s"
    return out


def _run_on(desc: Description, planted: Path, numbers: list[int], tests: list[str], end: float, until: bool = False) -> dict:
    """{by: {fault: the first test that noticed it, or None}, trouble: why the tests can't run on this Verilog at all}. until: stop at the first noticed."""
    root = str(Path(__file__).resolve().parents[2])
    hands = max(1, min(os.cpu_count() or 1, len(numbers)))
    by, trouble = {}, None
    with tempfile.TemporaryDirectory(prefix="boardman-planted-", ignore_cleanup_errors=True) as tmp:
        jobs = []
        for i in range(hands):
            f = Path(tmp) / f"{i}.json"
            f.write_text(json.dumps({"numbers": numbers, "hand": i, "hands": hands, "tests": tests, "end": end, "until": until}), encoding="utf-8")
            jobs.append((f, open(f.with_suffix(".log"), "wb")))
        started = [subprocess.Popen([sys.executable, "-c", CHILD, root, str(desc.path), str(planted), str(f)], cwd=desc.folder, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT) for f, log in jobs]
        try:
            for p in started:
                try:
                    p.wait(max(1.0, end + 20 - time.time()))
                except subprocess.TimeoutExpired:
                    pass                        # a test that hangs outside the chip: its hand's other faults count as not run
        finally:
            for p in started:
                p.kill()
                p.wait()
            for _, log in jobs:
                log.close()
        for f, _ in jobs:
            out = f.with_suffix(".out")
            for ln in out.read_text(encoding="utf-8").splitlines() if out.is_file() else []:
                if ln.endswith("]") or ln.endswith("}"):        # whole: a hand may have been stopped as it wrote
                    d = json.loads(ln)
                    if isinstance(d, dict):
                        trouble = d["trouble"]
                    else:
                        by[d[0]] = d[1]
    return {"by": by, "trouble": trouble}


def _child(path: str, planted: str, job: str) -> None:
    """One hand: a line for each fault, [its number, the test that noticed it or null]."""
    from .sim import ChipSim, tests_of
    desc, of = load(path), json.loads(Path(job).read_text(encoding="utf-8"))
    built = build(replace(desc, sources=(Path(planted),)), planted=True)
    tests = [(n, t) for n, t in tests_of(desc) if n in of["tests"]]
    most, caught = {}, set()

    def goes(name: str, test, when: str) -> bool:
        """Whether a test passes without a fault, and how much work it is."""
        try:
            with ChipSim(built) as chip:
                test(chip)
                most[name] = chip.done * PATIENCE + 1000
        except (Exception, SystemExit) as e:
            out.write(json.dumps({"trouble": f"{name} passes {when} ({type(e).__name__}: {str(e)[:200]})"}) + "\n")
            return False
        return True
    with open(Path(job).with_suffix(".out"), "w", encoding="utf-8", buffering=1) as out:
        # each hand tries its share of the tests, and hears of the others'
        fine = all([goes(n, t, "in its turn, and not alone on what Yosys makes of the Verilog, so no fault could be planted") for n, t in tests[of["hand"]::of["hands"]]])
        mine = Path(job).with_suffix(".new")
        mine.write_text(json.dumps(most if fine else None), encoding="utf-8")
        mine.replace(Path(job).with_suffix(".most"))
        for i in range(of["hands"]):
            other = Path(job).with_name(f"{i}.most")
            while not other.is_file():
                if time.time() > of["end"]:
                    return
                time.sleep(0.02)
            if (its := json.loads(other.read_text(encoding="utf-8"))) is None:
                return
            most.update(its)
        tests.sort(key=lambda t: most[t[0]])        # the quick ones notice most faults already
        for k in of["numbers"]:
            if time.time() > of["end"]:
                break
            try:                                    # whoever is free takes the next: some take a hundred times as long as others
                Path(job).with_name(f"{k}.taken").touch(exist_ok=False)
            except OSError:
                continue
            by = None
            for name, test in tests:
                try:
                    with ChipSim(built, fault=k, most=most[name]) as chip:
                        test(chip)
                except Exception:
                    by = name
                    caught.add(name)
                    break
            out.write(json.dumps([k, by]) + "\n")
            if by and of["until"]:
                return
        for name, test in tests:                    # still without a fault? Else what they noticed was something of their own
            if name in caught and not goes(name, test, "at first and fails later on the same chip, so what it notices says nothing"):
                return
