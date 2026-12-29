"""Who makes the chip: each maker is an entry here, and adding one means adding an entry.

An entry says what the maker takes: which kits and sizes, their own open files (template, checks) at a fixed commit, the pads or
ports the design has to fill, LibreLane's settings, and how to run the maker's own check on the finished layout. What a maker
doesn't have is said by name, never passed over.

The chip itself stays as it is. wrap() writes the piece of Verilog between its pins and the maker's pads, and a shell that gives
the finished chip its own pins back, so that its own tests run from pad to pad.

Nothing here orders or submits anything. The makers' files are downloaded, not copied into boardman; their checks are programs
that run on this computer.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .build import Built, _kept, _run, run_all, shortened

MODULES = Path(__file__).parents[1] / "data" / "silicon" / "modules.json"
FETCH_S, CHECK_S = 600, 4 * 3600


@dataclass(frozen=True)
class Bank:
    """Pads of one kind. {i} in a text is the pad's number, {v} what the chip puts out, {e} when it does."""
    name: str                       # its pads are name[0], name[1] ...
    reads: str | None = None        # what the chip reads from a pad; None: outputs only
    as_input: str = ""              # Verilog that makes the pad an input
    as_output: str | None = None    # Verilog that makes it an output; None: inputs only
    unused: str = ""                # Verilog for a pad without a pin, so that nothing floats
    each: str = ""                  # the finished chip's ports of one pad that say what it puts out ({o}) and when ({d})


@dataclass(frozen=True)
class Job:
    """One chip for one maker, in one size."""
    built: Built
    size: str
    kit: Path
    work: Path
    python: Path                    # LibreLane's, which has KLayout's and Yosys' libraries
    files: dict                     # the maker's own, by the names in Maker.repositories

    @property
    def desc(self):
        return self.built.description


class Maker:
    name: str
    what: str
    tried: tuple[str, ...]          # the kits that boardman's own chips passed the maker's check in
    cells: str | None = None        # the cell library taken when the chip doesn't name one, and
    cells_like: str = ""            # what the name of another must match, with
    cells_why: str = ""             # the reason
    size: str                       # the one taken when nobody says
    repositories: dict              # name: (address, commit, licence)
    header: str                     # the module that wrap() fills, up to its ports
    instance: str                   # how the shell connects the finished chip: {clock}, {reset}, {each} and the banks' nets
    clock, reset = "clk", "rst_n"   # what the header calls them
    reset_low = False               # the maker's board holds the reset low, whatever the chip wants
    models = ""                     # Verilog of the pads, in two states
    held: tuple[str, ...] = ()      # LibreLane settings of the maker's that a chip can't change, by name or by how they start
    skip: tuple[str, ...] = ()      # steps of LibreLane that the maker's own check does again
    args: tuple[str, ...] = ()
    whole = True                    # the layout is a whole chip, up to its edge
    needs = {}                      # what the maker's programs import, beside what LibreLane brings: {module: its package}
    module: str | None = None       # how a packaged chip comes, if boardman knows its pins

    def kits(self) -> list[str]:
        raise NotImplementedError

    def sizes(self, kit: str) -> list[str]:
        raise NotImplementedError

    def files(self) -> dict:
        return {name: fetched(address, commit) for name, (address, commit, _) in self.repositories.items()}

    def holds(self, key: str, value=None) -> bool:
        """Whether that setting is the maker's. One for a kit alone ("pdk::...") holds others."""
        return key.startswith(self.held) or (isinstance(value, dict) and any(self.holds(k, v) for k, v in value.items()))

    def top(self, desc) -> str:
        raise NotImplementedError

    def outer(self, desc) -> dict:
        """{clock, reset, active}: how the maker's top module calls the two, and the level that resets the chip there."""
        clock, reset = (re.search(rf"\.(\w+)\(\{{{k}\}}\)", self.instance)[1] for k in ("clock", "reset"))
        return {"clock": clock, "reset": reset if desc.reset else None, "active": 0 if self.reset_low else desc.reset_active}

    def banks(self, job: Job) -> list[tuple[Bank, int]]:
        raise NotImplementedError

    def config(self, job: Job, wrapper: Path) -> dict:
        raise NotImplementedError

    def check(self, job: Job, run: Path, gds: Path) -> dict:
        """The maker's own check of the finished layout: {passed: [names], failed: [{check, faults, why, report}], unknown?: {name: why
        it has no verdict}, accepted?: {name of a check: (how many of its faults are known not to be any, why)}, run?: the folder of a LibreLane run whose numbers are of this layout too}."""
        raise NotImplementedError


def fetched(address: str, commit: str) -> Path:
    """The files of a public repository at one commit, downloaded once."""
    git = shutil.which("git")
    name = address.rstrip("/").rsplit("/", 1)[-1]

    def get(d: Path):
        if git is None:
            raise FileNotFoundError(f"git is needed to get the maker's files from {address}")
        for cmd in (["init", "-q"], ["fetch", "-q", "--depth", "1", address, commit], ["checkout", "-q", "FETCH_HEAD"]):
            r = _run([git, "-c", "core.hooksPath=", *cmd], d, FETCH_S, Path(git), {"GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"})
            if r.returncode:
                raise RuntimeError(f"{address} at {commit[:12]} could not be downloaded: {r.stderr.strip()[-500:]}")
    return _kept(f"maker-{name}-{commit[:12]}", get)


def _bits(built: Built) -> dict[str, list]:
    """The chip's pins by port, each port's lowest bit first."""
    ports: dict = {}
    for p in built.pins:
        ports.setdefault(p.port, []).append(p)
    return {k: sorted(v, key=lambda p: p.bit) for k, v in ports.items()}


def wrap(maker: Maker, job: Job) -> tuple[str, str, dict]:
    """(the Verilog between the chip's pins and the maker's pads, the shell around the finished chip, {chip pin: pad})."""
    built, desc = job.built, job.desc
    if desc.top in {maker.top(desc), *re.findall(r"^module (\w+)", maker.header, re.M)}:
        raise ValueError(f"{desc.part}: {maker.name} has a module {desc.top!r} of its own around the chip; give the chip's top module another name")
    ports = _bits(built)
    free = [(b, i) for b, n in maker.banks(job) for i in range(n)]
    count = {b.name: n for b, n in maker.banks(job)}
    inside, reads, at = [], {}, {}
    for p in (p for bits in ports.values() for p in bits):
        role = built.role(p)
        if role in ("clock", "reset"):
            inv = role == "reset" and maker.reset_low and desc.reset_active
            reads[p.name], at[p.name] = ("~" if inv else "") + getattr(maker, role), getattr(maker, role)
            continue
        # single-purpose pads first, so that those which can be either are left for what comes later
        fits = [(b, i) for b, i in free if (b.as_output if p.output else b.reads) is not None]
        if role == "miso":              # shared with other chips, so it needs a pad that can let go
            fits = [(b, i) for b, i in fits if "{e}" in b.as_output] or fits
        if not fits:
            have = sum(n for b, n in maker.banks(job) if (b.as_output if p.output else b.reads) is not None)
            raise ValueError(f"{desc.part} has too many pins for {maker.name} {job.size}: no pad left for {p.name} ({have} pads can be "
                             f"{'outputs' if p.output else 'inputs'}). Sizes: {', '.join(maker.sizes(job.kit.name))}")
        b, i = min(fits, key=lambda f: (f[0].as_output is not None) + (f[0].reads is not None))
        free.remove((b, i))
        at[p.name] = f"{b.name}[{i}]"
        if not p.output:
            reads[p.name] = b.reads.format(i=i)
            inside.append(b.as_input.format(i=i))
    for p in (p for p in built.pins if p.output):
        # an SPI peripheral shares MISO with others: its pad lets go while it isn't selected
        enable = f"~{reads[built.pins[built.number(desc.spi.cs)].name]}" if built.role(p) == "miso" else "1'b1"
        bank, i = next((b, int(m[1])) for b, _ in maker.banks(job) if (m := re.fullmatch(re.escape(b.name) + r"\[(\d+)\]", at[p.name])))
        inside.append(bank.as_output.format(i=i, v=f"out_{p.port}[{p.bit}]", e=enable))
    inside += [b.unused.format(i=i) for b, i in free]
    joined = [f"    wire [{len(v) - 1}:0] out_{k};" for k, v in ports.items() if v[0].output]
    chip = ", ".join(f".{k}({f'out_{k}' if v[0].output else '{' + ', '.join(reads[p.name] for p in reversed(v)) + '}'})" for k, v in ports.items())
    wrapper = "\n".join([maker.header.replace("TOP", maker.top(desc)), *joined, f"    {desc.top} chip({chip});", *(f"    {ln}" for ln in inside if ln), "endmodule", "`default_nettype wire", ""])
    return wrapper, _shell(maker, job, ports, count, at), at


def ports(maker: Maker, pad: str, output: bool) -> list[str]:
    """The finished chip's own ports of a pad that wrap() gave a pin, inputs[3], as its maker calls them: input_PAD[3]. First the one that the
    pin's level is on."""
    bank, _, i = pad.partition("[")
    nets = {maker.clock: ["{clock}"], maker.reset: ["{reset}"]}.get(pad) or [f"pads_{bank}{end}" for end in (("_o", "", "_d") if output else ("", "_o", "_d"))]
    return [m[1] + _ + i for n in nets if (m := re.search(rf"\.(\w+)\({re.escape(n)}\)", maker.instance))]


def _shell(maker: Maker, job: Job, ports: dict, count: dict, at: dict) -> str:
    """A module with the chip's own name and pins, and the maker's finished chip in it. A pad that both sides drive is an error."""
    desc, banks = job.desc, dict((b.name, b) for b, _ in maker.banks(job))
    outside = {v: k for k, v in at.items()}
    names, body = [], []
    for port, bits in ports.items():
        index = [int(m[1]) for p in bits if (m := re.search(r"\[(\d+)\]$", p.name))]
        names.append(f"{'output' if bits[0].output else 'input'} wire {f'[{max(index)}:{min(index)}] ' if index else ''}{port}")
    out = {p.name for bits in ports.values() for p in bits if p.output}
    clock = next(k for k, v in at.items() if v == maker.clock)
    reset = next((k for k, v in at.items() if v == maker.reset), None)
    for bank, n in count.items():
        name = f"pads_{bank}"                   # a port of the chip can have the bank's name
        b, comes = banks[bank], [outside.get(f"{bank}[{i}]") for i in range(n)]
        ext = ", ".join(c if c and c not in out else "1'b0" for c in reversed(comes))
        body += [f"    wire [{n - 1}:0] {name}, {name}_o, {name}_d, {name}_x = {{{ext}}};", f"    assign {name} = ({name}_d & {name}_o) | (~{name}_d & {name}_x);"]
        if b.as_output is None:
            body.append(f"    assign {name}_o = 0, {name}_d = 0;")
        elif b.reads is None:
            body.append(f"    assign {name}_d = ~0;")
        for i, c in enumerate(comes):
            if c in out:
                body.append(f"    assign {c} = {name}[{i}];")
            elif c and b.as_output is not None:
                body.append(f"    always @(posedge {clock}) assert (!{name}_d[{i}]) else $error(\"{c}: the chip drives its own input's pad\");")
    each = "".join(b.each.format(i=i, o=f"pads_{n}_o[{i}]", d=f"pads_{n}_d[{i}]") for n, b in banks.items() if b.each for i in range(count[n]))
    inverted = "~" if reset and maker.reset_low and desc.reset_active else ""
    use = maker.instance.format(clock=clock, reset=inverted + reset if reset else "1'b1", each=each)
    return "\n".join([f"module {desc.top}({', '.join(names)});", *body, f"    {maker.top(desc)} pads_chip({use});", "endmodule", ""])


def module(maker: Maker, job: Job, at: dict) -> dict | None:
    """The packaged chip for a board, or None when boardman doesn't know how it is packaged: {pins, pads} as create_symbol and
    create_footprint take them, body_mm, datasheet, solder: the part that is soldered."""
    if maker.module is None:
        return None
    m = json.loads(MODULES.read_text(encoding="utf-8"))[maker.module]
    known, socket = m["pins"][job.size], m["socket"]
    pin = {pad: p for p, pad in at.items()}
    out = {p.name for p in job.built.pins if p.output}
    pins = []
    for number, pad in enumerate(known, 1):
        if pad in ("VDD", "GND"):
            pins.append({"number": str(number), "name": pad, "type": "power_in"})
        elif pad in pin:
            p = pin[pad]
            pins.append({"number": str(number), "name": p.upper().replace("[", "").replace("]", ""),
                         "type": "input" if p not in out else "tri_state" if job.built.role(job.built.pins[job.built.number(p)]) == "miso" else "output"})
        else:
            pins.append({"number": str(number), "name": f"NC{number}", "type": "no_connect"})
    # Seen from above: pin 1 at the bottom left, up that side and down the other. The module's plug lands on the same places
    half, pads = len(known) // 2, []
    for i in range(len(known)):
        down = i if i < half else len(known) - 1 - i
        pads.append({"number": str(i + 1), "x_mm": socket["rows_x_mm"] * (-1 if i < half else 1), "y_mm": round(socket["first_y_mm"] - down * socket["pitch_mm"], 3),
                     "w_mm": socket["pad_mm"][0], "h_mm": socket["pad_mm"][1], "type": "smd", "shape": "rect"})
    return {"pins": pins, "pads": pads, "body_mm": m["size_mm"], "datasheet": m["source"], "solder": m["connector"]}


YAML = """import json, os, sys
import yaml
def at(v, folder):
    if isinstance(v, str) and v.startswith("dir::"):
        return os.path.normpath(os.path.join(folder, v[5:]))
    if isinstance(v, list):
        return [at(x, folder) for x in v]
    return {k: at(x, folder) for k, x in v.items()} if isinstance(v, dict) else v
out = {}
for f in sys.argv[2:]:
    out.update(at(yaml.safe_load(open(f, encoding="utf-8")), sys.argv[1]))
print(json.dumps(out))
"""
# The pads carry the supply and its protection from one to the next, so a gap anywhere in the ring breaks both
RING = """import json, sys
import klayout.db as db
gds, top, prefix, layer, datatype, opening = sys.argv[1:]        # opening: the layer of the holes that the bond wires go through
layout = db.Layout(); layout.read(gds)
chip, edge = layout.cell(top), layout.layer(int(layer), int(datatype))
near = lambda a, b: abs(a - b) < 0.002
pads = [i.dbbox(edge) for i in chip.each_inst() if i.cell.name.startswith(prefix)]
ring, die, gaps = db.DBox(), chip.dbbox(), []
for b in pads:
    ring += b
sides = {"south": ("bottom", "left", "right"), "north": ("top", "left", "right"), "west": ("left", "bottom", "top"), "east": ("right", "bottom", "top")}
for side, (on, start, end) in sides.items():
    at = getattr(ring, start)
    for b in sorted((b for b in pads if near(getattr(b, on), getattr(ring, on))), key=lambda b: getattr(b, start)):
        if getattr(b, start) > at + 0.002:
            gaps.append(f"{side}: {at:g} to {getattr(b, start):g} um")
        at = max(at, getattr(b, end))
    if at < getattr(ring, end) - 0.002:
        gaps.append(f"{side}: {at:g} to {getattr(ring, end):g} um")
holes = db.Region(chip.begin_shapes_rec(layout.layer(int(opening), 0))).merged()
bonds = [[b.left, b.bottom, b.right, b.top] for b in (h.bbox().to_dtype(layout.dbu) for h in holes.each())]
corners = sum(i.cell.name.startswith(prefix + "cor") for i in chip.each_inst())
seal = [i for i in chip.each_inst() if i.cell.name == "sealring"]
print(json.dumps({"pads": len(pads), "corners": corners, "gaps": gaps, "bonds_um": bonds, "sealed": len(seal) == 1 and not seal[0].cell.bbox().empty() and seal[0].dbbox() == die}))
"""


def _tool(job: Job, cmd: list, cwd: Path, log: Path | None = None) -> subprocess.CompletedProcess:
    """One of the maker's programs, with the kit and LibreLane's programs around it."""
    klayout = os.environ.get("KLAYOUT")
    path = [job.python.parent, *([Path(klayout).parent] if klayout and Path(klayout).is_file() else []), os.environ.get("PATH", "")]
    env = {**os.environ, "PDK_ROOT": str(job.kit.parent), "PDK": job.kit.name, "PYTHONDONTWRITEBYTECODE": "1", "PATH": os.pathsep.join(map(str, path))}
    with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as errors:
        code = run_all(cmd, cwd, env, said, CHECK_S, errors)
        texts = [f.seek(0) or f.read().decode("utf-8", "replace") for f in (said, errors)]
    if log:
        log.write_text("".join(texts), encoding="utf-8")
    return subprocess.CompletedProcess(cmd, code, *texts)


def _python(job: Job, code: str, *args, cwd: Path | None = None) -> str:
    r = _tool(job, [job.python, "-c", code, *args], cwd or job.work)
    if r.returncode:
        raise RuntimeError(f"the maker's files could not be read: {shortened(r.stderr, f'{job.desc.top}-maker')}")
    return r.stdout


def _broke(said: str, log: Path, code: int = 0) -> str:
    """Why a program that ended without a verdict did so, which says nothing about the chip."""
    lines = [ln.strip() for ln in re.sub(r".*DeprecationWarning.*\n.*\n?", "", said + "\n").splitlines() if ln.strip()]
    known = r"Heap lost|No such file|\bSIG[A-Z]+\b|[Oo]ut of memory|[Cc]annot allocate|No space left"
    line = next((ln for ln in lines if re.search(known, ln)), f"signal {-code} ended it" if code < 0 else lines[-1] if lines else "it said nothing")
    return f"the program broke off before it had a result: {line[-300:]} (all of it: {log}; see Setup in docs/own-chips.md)"


def missing(maker: Maker, python: Path, klayout: str) -> str:
    """What to install before the maker's programs run, or nothing. klayout: what is wrong with KLayout, which all of them use."""
    if klayout:
        return f"{maker.name}'s own check {klayout}"
    r = _run([python, "-c", "import importlib.util as u, sys; print(*[n for n in sys.argv[1:] if u.find_spec(n) is None])", *maker.needs], python.parent, 60, python)
    lack = [maker.needs[n] for n in r.stdout.split()]
    return f"{maker.name}'s own programs need {', '.join(lack)} beside LibreLane: {python} -m pip install {' '.join(lack)}" if lack else ""


class WaferSpace(Maker):
    """1,000 copies of a chip of one's own, with a pad ring; bare or on a small module that plugs into a board."""
    name, what = "wafer.space", "a whole chip of your own with its pads, as bare chips or on a plug-in module"
    tried, cells = ("gf180mcuD",), "gf180mcu_fd_sc_mcu7t5v0"
    cells_like, cells_why = r"_mcu\dt5v0$", "its pads join the 5 V of the outputs with the supply of the cells, so the cells must be 5 V ones (..._mcu7t5v0)"
    size = "0p5x0p5"                # the smallest and cheapest
    held = ("DIE_AREA", "CORE_AREA", "FP_SIZING", "PAD_", "VERILOG_", "MACROS", "PDN_", "VDD_", "GND_", "IGNORE_DISCONNECTED_MODULES", "CLOCK_",
            "KLAYOUT_", "MAGIC_", "PRIMARY_", "DESIGN_NAME", "meta")
    repositories = {"template": ("https://github.com/wafer-space/gf180mcu-project-template", "64d27127cdd64d12468e866a831aa6714f2be50a", "Apache-2.0"),
                    "check": ("https://github.com/wafer-space/gf180mcu-precheck", "f4fd988132611075e1ddb874bc0feefbf37a0baf", "Apache-2.0")}
    skip = ("Magic.DRC", "KLayout.DRC")
    needs = {"qrcode": "qrcode", "PIL": "pillow", "yaml": "pyyaml"}
    args = ("--pad", "gf180mcu_fd_io")
    module = "wafer.space chip on board"
    header = """`default_nettype none
module chip_core #(parameter NUM_INPUT_PADS = 1, parameter NUM_BIDIR_PADS = 1, parameter NUM_ANALOG_PADS = 1)(
    `ifdef USE_POWER_PINS
    inout wire VDD, inout wire VSS,
    `endif
    input wire clk, input wire rst_n,
    input wire [NUM_INPUT_PADS-1:0] input_in, output wire [NUM_INPUT_PADS-1:0] input_pu, output wire [NUM_INPUT_PADS-1:0] input_pd,
    input wire [NUM_BIDIR_PADS-1:0] bidir_in, output wire [NUM_BIDIR_PADS-1:0] bidir_out, output wire [NUM_BIDIR_PADS-1:0] bidir_oe,
    output wire [NUM_BIDIR_PADS-1:0] bidir_cs, output wire [NUM_BIDIR_PADS-1:0] bidir_sl, output wire [NUM_BIDIR_PADS-1:0] bidir_ie,
    output wire [NUM_BIDIR_PADS-1:0] bidir_pu, output wire [NUM_BIDIR_PADS-1:0] bidir_pd,
    inout wire [NUM_ANALOG_PADS-1:0] analog);"""
    instance = ".clk_PAD({clock}), .rst_n_PAD({reset}), .input_PAD(pads_inputs), .bidir_PAD(pads_bidir), .analog_PAD(0){each}"
    _BOTH = ("assign bidir_out[{{i}}] = {0}; assign bidir_oe[{{i}}] = {1}; assign bidir_ie[{{i}}] = {2}; assign bidir_cs[{{i}}] = {2}; "
             "assign bidir_sl[{{i}}] = 1'b0; assign bidir_pu[{{i}}] = 1'b0; assign bidir_pd[{{i}}] = {3};")
    INPUTS = Bank("inputs", reads="input_in[{i}]", as_input="assign input_pu[{i}] = 1'b0; assign input_pd[{i}] = 1'b0;",
                  unused="assign input_pu[{i}] = 1'b0; assign input_pd[{i}] = 1'b1;")
    BOTH = Bank("bidir", reads="bidir_in[{i}]", as_input=_BOTH.format("1'b0", "1'b0", "1'b1", "1'b0"),
                as_output=_BOTH.format("{v}", "{e}", "1'b0", "1'b0"), unused=_BOTH.format("1'b0", "1'b0", "1'b0", "1'b1"),
                each=", .\\bidir[{i}].pad.pad_out ({o}), .\\bidir[{i}].pad.pad_drives ({d})")
    # the kit's own models need a simulator with drive strengths
    models = """module gf180mcu_fd_io__bi_24t(input CS, SL, IE, OE, PU, PD, A, PAD, output Y);
  (* keep *) wire pad_out = A;
  (* keep *) wire pad_drives = OE;
  assign Y = PAD & IE;
endmodule
module gf180mcu_fd_io__in_c(input PU, PD, PAD, output Y); assign Y = PAD; endmodule
module gf180mcu_fd_io__in_s(input PU, PD, PAD, output Y); assign Y = PAD; endmodule
module gf180mcu_fd_io__asig_5p0(input ASIG5V); wire unused = ASIG5V; endmodule
"""

    def kits(self) -> list[str]:
        return ["gf180mcuD"]

    def sizes(self, kit: str) -> list[str]:
        return sorted(f.stem.removeprefix("slot_") for f in (self.files()["template"] / "librelane" / "slots").glob("slot_*.yaml"))

    def top(self, desc) -> str:
        return "chip_top"

    def banks(self, job: Job) -> list[tuple[Bank, int]]:
        said = (job.files["template"] / "src" / "slot_defines.svh").read_text(encoding="utf-8")
        ours = said.split(f"`ifdef SLOT_{job.size.upper()}\n", 1)[1].split("`endif", 1)[0]
        n = {k: int(v) for k, v in re.findall(r"`define NUM_(\w+)_PADS (\d+)", ours)}
        return [(self.INPUTS, n["INPUT"]), (self.BOTH, n["BIDIR"])]

    def config(self, job: Job, wrapper: Path) -> dict:
        template, include = job.files["template"], job.work / "include"
        include.mkdir()
        for f in (template / "src").glob("*.svh"):
            shutil.copy2(f, include)
        (include / "generated_defines.svh").write_text(f"`define SLOT_{job.size.upper()}\n`define PAD_gf180mcu_fd_io\n", encoding="utf-8")
        # the template's grid for its memory blocks: a chip without one has no such grid, and OpenROAD stops at it
        power = (template / "librelane" / "pdn" / "pdn_cfg.tcl").read_text(encoding="utf-8")
        (job.work / "power.tcl").write_text(power.split("define_pdn_grid \\\n    -macro", 1)[0], encoding="utf-8")
        said = _python(job, YAML, template / "librelane", *(template / "librelane" / f for f in (f"slots/slot_{job.size}.yaml", "macros/macros_5v.yaml", "config.yaml")))
        config = json.loads(said)
        config.pop("PDN_MACRO_CONNECTIONS", None)
        config["MACROS"] = {k: v for k, v in config["MACROS"].items() if "sram" not in k}
        return {**config, "VERILOG_FILES": [str(template / "src" / "chip_top.sv"), str(wrapper)], "VERILOG_INCLUDE_DIRS": [str(include)],
                "PDN_CFG": str(job.work / "power.tcl")}

    def check(self, job: Job, run: Path, gds: Path) -> dict:
        passed, failed = [], []
        ring = json.loads(_python(job, RING, gds, "chip_top", "gf180mcu_fd_io__", 0, 0, 37))
        broken = ring["gaps"] + ([f"{ring['corners']} corner cells, not 4"] if ring["corners"] != 4 else [])
        for name, why in (("pads and corners in one closed ring", "; ".join(broken)), ("seal ring around the chip", "" if ring["sealed"] else "there is none along the edge")):
            passed.append(name) if not why else failed.append({"check": name, "faults": len(broken) or 1, "why": why})
        d = job.work / "maker"
        d.mkdir()
        r = _tool(job, [job.python, job.files["check"] / "precheck.py", "--input", gds, "--top", "chip_top", "--slot", job.size, "--cob",
                        "--dir", d, "--run-tag", "run"], job.files["check"], d / "log.txt")
        errors, name, unknown = d / "runs" / "run" / "error.log", "wafer.space's own check", {}
        why = errors.read_text(encoding="utf-8", errors="replace").strip() if errors.is_file() else ""
        if r.returncode == 0:
            passed.append(name)
        elif re.search(r"\[Error\]|^Error: |AssertionError|^\d+ .* found\b", why, re.M):       # how its checks tell a fault
            failed.append({"check": name, "faults": 1, "why": why[-600:], "report": str(d / "log.txt")})
        else:
            unknown[name] = _broke(why or r.stderr or r.stdout, d / "log.txt", r.returncode)
        report = next((d / "runs" / "run").glob("*-magic-drc/reports/drc.magic.rpt"), None)
        accepted = self._bond_pads(report.read_text(encoding="utf-8"), ring) if report else 0
        return {"passed": passed, "failed": failed, "unknown": unknown, "run": d / "runs" / "run",
                **({"accepted": {"design rules (Magic)": (accepted, "the metal of the bond pads is wider than Magic allows without slots; the foundry "
                                                          "drew these pads, and neither its own rules in KLayout nor the maker count that")}} if accepted else {})}

    @staticmethod
    def _bond_pads(report: str, ring: dict) -> int:
        """How many of Magic's findings are the known one in the foundry's own pads: that rule, and wholly under a bond pad's opening."""
        known, rule = 0, ""
        for line in report.splitlines():
            at = [float(v) for v in re.findall(r"(-?[\d.]+)um", line)]
            if len(at) != 4:
                rule = line.strip() if line.strip() and not line.startswith("---") else rule
            elif "(MSLOTMT.1)" in rule:
                known += any(x0 <= at[0] and y0 <= at[1] and at[2] <= x1 and at[3] <= y1 for x0, y0, x1, y1 in ring["bonds_um"])
        return known


class TinyTapeout(Maker):
    """A tile in a chip shared by many; it comes soldered on the maker's own board, which selects the tile."""
    name, what = "Tiny Tapeout", "a small tile in a chip that many designs share, on the maker's own test board"
    tried = ("gf180mcuD", "sky130A")
    size = "1x1"
    # what their own settings file says not to change
    held = ("DIE_AREA", "FP_", "VERILOG_", "VDD_", "GND_", "RT_MAX_LAYER", "PDN_", "IO_PIN_", "LIB", "STA_CORNERS", "DEFAULT_CORNER", "MAGIC_", "DESIGN_NAME",
            "DESIGN_REPAIR_BUFFER_OUTPUT_PORTS", "TOP_MARGIN", "BOTTOM_MARGIN", "LEFT_MARGIN", "RIGHT_MARGIN", "RUN_CTS", "CLOCK_")
    repositories = {"template": ("https://github.com/TinyTapeout/ttsky-verilog-template", "9b7c4c5441c83268b3e53596b471a4e92a3e2ab5", "Apache-2.0"),
                    "tools": ("https://github.com/TinyTapeout/tt-support-tools", "18d837117bb87eb958fb0bd8702b498aed1652f7", "Apache-2.0")}
    reset_low, whole = True, False
    needs = {"gdstk": "gdstk", "numpy": "numpy", "yaml": "pyyaml", "git": "GitPython", "yowasp_yosys": "yowasp-yosys"}
    header = """`default_nettype none
module TOP(
    `ifdef USE_POWER_PINS
    inout wire VPWR, inout wire VGND,
    `endif
    input wire [7:0] ui_in, output wire [7:0] uo_out, input wire [7:0] uio_in, output wire [7:0] uio_out, output wire [7:0] uio_oe,
    input wire ena, input wire clk, input wire rst_n);
    wire unused = &{ena, clk, rst_n, ui_in, uio_in};"""
    instance = ".clk({clock}), .rst_n({reset}), .ena(1'b1), .ui_in(pads_ui), .uo_out(pads_uo_o), .uio_in(pads_uio), .uio_out(pads_uio_o), .uio_oe(pads_uio_d){each}"
    UI = Bank("ui", reads="ui_in[{i}]")
    UO = Bank("uo", as_output="assign uo_out[{i}] = {v};", unused="assign uo_out[{i}] = 1'b0;")
    UIO = Bank("uio", reads="uio_in[{i}]", as_input="assign uio_out[{i}] = 1'b0; assign uio_oe[{i}] = 1'b0;",
               as_output="assign uio_out[{i}] = {v}; assign uio_oe[{i}] = {e};", unused="assign uio_out[{i}] = 1'b0; assign uio_oe[{i}] = 1'b0;")

    def kits(self) -> list[str]:
        return sorted(d.parent.name for d in (self.files()["tools"] / "tech").glob("*/tile_sizes.yaml"))

    def sizes(self, kit: str) -> list[str]:
        said = (self.files()["tools"] / "tech" / kit / "tile_sizes.yaml").read_text(encoding="utf-8")
        return [s for s in re.findall(r"^(\w+):", said, re.M) if s != "micro"]        # that one has other ports

    def top(self, desc) -> str:
        return f"tt_um_{desc.top}"

    def banks(self, job: Job) -> list[tuple[Bank, int]]:
        return [(self.UI, 8), (self.UO, 8), (self.UIO, 8)]

    def config(self, job: Job, wrapper: Path) -> dict:
        tools = job.files["tools"]
        said = _python(job, "import json, sys; sys.path.insert(0, '.'); from librelane_utils import librelane_user_config as c; "
                            "print(json.dumps(c(sys.argv[1], sys.argv[2], sys.argv[3], [sys.argv[4]], sys.argv[5])))",
                       job.kit.name, job.size, self.top(job.desc), wrapper, tools / "tech" / job.kit.name, cwd=tools)
        config = json.loads((job.files["template"] / "src" / "config.json").read_text(encoding="utf-8"))
        config.pop("//", None)
        # they leave these two out to save time
        return {**config, **json.loads(said), "RUN_KLAYOUT_XOR": True, "RUN_KLAYOUT_DRC": True}

    def check(self, job: Job, run: Path, gds: Path) -> dict:
        top, d, name = self.top(job.desc), job.work / "maker", "Tiny Tapeout's own check"
        shutil.copytree(job.files["tools"], d / "tools", ignore=shutil.ignore_patterns(".git"))      # it writes its reports beside itself
        said = _python(job, "import sys; sys.path.insert(0, '.'); from tech import tech_map; print(tech_map[sys.argv[1]].netlist_type)",
                       job.kit.name, cwd=d / "tools").strip()
        for f, to in ((gds, f"{top}.gds"), (run / "final" / "lef" / f"{top}.lef", f"{top}.lef"), (run / "final" / said / f"{top}.{said}.v", f"{top}.v")):
            shutil.copy2(f, d / to)
        (d / "info.yaml").write_text(json.dumps({"project": {"top_module": top, "tiles": job.size}}), encoding="utf-8")
        precheck = d / "tools" / "precheck"
        (precheck / "reports").mkdir(exist_ok=True)
        r = _tool(job, [job.python, precheck / "precheck.py", "--gds", d / f"{top}.gds", "--tech", job.kit.name], precheck, d / "log.txt")
        results = precheck / "reports" / "results.xml"
        if not results.is_file():
            return {"passed": [], "failed": [], "unknown": {name: _broke(r.stderr or r.stdout, d / "log.txt", r.returncode)}}
        parts, magic = list(ET.parse(results).iter("testcase")), precheck / "reports" / "magic_drc.txt"
        magic = magic.read_text(encoding="utf-8", errors="replace") if magic.is_file() else ""
        failed, unknown = [], {}
        for t in parts:
            if (e := t.find("error")) is None:
                continue
            part, why = f"{name}: {t.get('name')}", e.get("message") or ""
            # its checks raise a PrecheckFailure for a fault. "KLayout ... failed" without a count only says how the program ended, and
            # so does any other error; Magic's says that of its rules too, and then its report has the count
            ended = re.fullmatch(r"Klayout \S+ failed|Magic LEF read failed", why) or (why == "Magic DRC failed" and not re.search(r"COUNT: [1-9]", magic))
            if "PrecheckFailure" in (e.text or "") and not ended:
                failed.append({"check": part, "faults": 1, "why": why[:600], "report": str(d / "log.txt")})
            else:
                unknown[part] = _broke(f"{r.stdout}\n{r.stderr}\n{why}", d / "log.txt", r.returncode)
        if not parts or (r.returncode and not failed and not unknown):
            unknown[name] = _broke(r.stderr or r.stdout, d / "log.txt", r.returncode)
        return {"passed": [] if failed or unknown else [f"{name}, all {len(parts)} parts"], "failed": failed, "unknown": unknown}


MAKERS = {m.name: m for m in (WaferSpace(), TinyTapeout())}
# the default gives a whole chip that goes on a board of your own; the other only comes on the maker's
DEFAULT_MAKER = "wafer.space"


def chosen(text: str | None, kit: str) -> tuple[Maker, str]:
    """The maker and size that "wafer.space" or "wafer.space:0p5x1" means, for a chip in that kit."""
    name, _, size = (text or DEFAULT_MAKER).partition(":")
    maker = next((m for n, m in MAKERS.items() if re.sub(r"\W", "", n.lower()) == re.sub(r"\W", "", name.lower())), None)
    if maker is None:
        raise ValueError(f"maker must be one of {', '.join(MAKERS)}, with :size after it if you like, got {text!r}")
    if kit not in maker.kits():
        raise ValueError(f"{maker.name} doesn't make chips in {kit}: it takes {', '.join(maker.kits())}")
    size = size or maker.size
    if size not in maker.sizes(kit):
        raise ValueError(f"{maker.name} has the sizes {', '.join(maker.sizes(kit))} in {kit}, not {size!r}")
    return maker, size
