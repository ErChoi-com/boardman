"""The FPGAs a chip can be fitted to. A Family is a kind of FPGA with its own open source programs, a Device one part of it that is sold.
fpga.py works with any of them: another device or another family is another entry here, and chip.json's fpga.device chooses.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .build import _find

MODELS = Path(__file__).parents[1] / "data" / "silicon"
TOOLS_ENV = "FPGA_TOOLS"
FITTED = "boardman_fitted"          # the module that is read from what was fitted


class Refused(ValueError):
    """The FPGA or its tools can't take this design; the text says why."""


@dataclass(frozen=True)
class Device:
    """options: nextpnr's for this part. clock: the pin a clock goes to unless told otherwise, on a global line, which carries max_mhz at most.
    has: {nextpnr's name of a cell: how many the part is sold with}. loads_ms: from power to working, from its flash at the slowest rate, which is
    the default. free: the pins that have no other job; other: {pin: the job it has too}, never chosen by boardman."""
    family: "Family"
    options: tuple
    clock: int | str
    max_mhz: float
    has: dict
    loads_ms: int
    free: tuple
    other: dict


@dataclass(frozen=True)
class Family:
    """programs: {short name: program}. gates: Yosys's command that makes its cells. words: {nextpnr's name of a cell: what the result calls it}.
    cells: the ones of Yosys's that can be simulated here; clock_ports: of those. refuses(cell): what of one of them can't be, or None. net: what nextpnr adds to a net's name.
    constraints({port: pin}, {port: MHz}): the text of nextpnr's file of pins and clocks. fit(options, files): nextpnr's arguments.
    pack(step, tools, device, files): writes the bitstream and returns ({ports it has}, Yosys's lines that read FITTED); step runs a program.
    tested: what these lines are read from. untested: why that isn't the bitstream itself, or None. ram_note: what to know of RAM blocks."""
    programs: dict
    how_to_get: str
    gates: str
    words: dict
    cells: re.Pattern
    clock_ports: tuple
    net: re.Pattern
    constraints: Callable
    fit: Callable
    pack: Callable
    ending: str
    tested: str
    untested: str | None = None
    ram_note: str | None = None
    refuses: Callable = lambda cell: None

    def tools(self) -> dict:
        """{short name: its path}. On Windows also from the folder Verilator is in."""
        folder = os.environ.get(TOOLS_ENV)
        if folder and not Path(folder).is_dir():
            raise FileNotFoundError(f"{TOOLS_ENV}={folder}: no such folder; it must hold {', '.join(self.programs.values())}. {self.how_to_get}")
        verilator = os.environ.get("VERILATOR", "")
        beside = Path(verilator) if Path(verilator).is_dir() and verilator else None
        return {k: _find(TOOLS_ENV, (n,), beside, self.how_to_get) for k, n in self.programs.items()}


def _how_to_get(apt: str, *msys2: str) -> str:
    return (f"Ubuntu: apt install {apt}. Windows: in MSYS2, pacman -S {' '.join(f'mingw-w64-ucrt-x86_64-{p}' for p in msys2)}, "
            f"then {TOOLS_ENV}=C:\\msys64\\ucrt64\\bin")


# ----------------------------------------------------------------------------- Lattice iCE40: IceStorm reads its bitstream back into Verilog
# icebox_vlog up to at least December 2026 takes the 5k die's RAM tiles for the 1k die's, which have the bits of the two clock edges the
# other way round (IceStorm's own docs/source/ram_tile.rst, and nextpnr's bitstream.cc). A version without these lines is taken for mended
EDGES_FAULT = 'if ic.device == "8k":\n        negclk_rd ='


def _icebox_vlog(icepack: Path) -> Path:
    """IceStorm's program that makes Verilog of a bitstream. It is Python."""
    # OSS CAD Suite's own icebox_vlog in bin is a shell script around the one in libexec
    for f in (icepack.parents[1] / "libexec" / "icebox_vlog", icepack.parent / "icebox_vlog.py", icepack.parent / "icebox_vlog"):
        if f.is_file():
            return f
    raise FileNotFoundError(f"no icebox_vlog beside {icepack}: it comes with IceStorm. {ICE40.how_to_get}")


def _ram_edges(bitstream: str, swapped: bool) -> str:
    """The Verilog that was read back, with one module for every RAM block: one that works on a falling edge gets that clock inverted.
    swapped: the reading and the writing clock's edges stand the wrong way round (EDGES_FAULT)."""
    def block(m):
        falling = {"R": bool(m[1]), "W": bool(m[2])}
        if swapped:
            falling = {"R": falling["W"], "W": falling["R"]}
        return "SB_RAM40_4K" + re.sub(r"\.([RW])CLKN?\((.*?)\)", lambda c: f".{c[1]}CLK({'~' * falling[c[1]]}{c[2]})", m[3])
    return re.sub(r"\bSB_RAM40_4K(NR)?(NW)?\b( #\(.*?\n\);)", block, bitstream, flags=re.S)


def _ice40_pack(step, tools: dict, dev: Device, files: dict) -> tuple[set, list]:
    die, package = dev.options[0], dev.options[2]
    vlog, back, verilog = _icebox_vlog(tools["pack"]), files["fitted"].with_name("back.asc"), files["fitted"].with_name("back.v")
    step([tools["pack"], files["fitted"], files["bitstream"]])
    # what is simulated from here on comes from the bitstream alone
    step([tools["pack"], "-u", files["bitstream"], back])
    text = step([sys.executable, "-W", "ignore", vlog, "-s", "-n", FITTED, "-d", {"--hx4k": f"{package}:4k"}.get(die, package),
                 "-p", files["constraints"], back])
    text = _ram_edges(text, die == "--up5k" and EDGES_FAULT in vlog.read_text(encoding="utf-8"))
    verilog.write_text(text, encoding="utf-8")
    header = re.search(rf"^module {FITTED} \((.*?)\);", text, re.S | re.M)
    ram = [f'read_verilog "{(MODELS / "ice40_ram.v").as_posix()}"'] if "SB_RAM40_4K" in text else []
    return set(re.findall(r"\bp\d+\b", header[1])) if header else set(), [*ram, f'read_verilog "{verilog.as_posix()}"']


def _ice40_refuses(cell: dict) -> str | None:
    """Neither a pull-up nor a differential input is in the Verilog that is read back."""
    c = cell["parameters"]
    if cell["type"] == "SB_IO" and ("1" in c.get("PULLUP", "0") or c.get("IO_STANDARD", "SB_LVCMOS") not in ("SB_LVCMOS", "SB_LVTTL")):
        return "an SB_IO with a pull-up or a differential input"
    return None


ICE40 = Family(
    programs={"yosys": "yosys", "nextpnr": "nextpnr-ice40", "pack": "icepack"},
    how_to_get=_how_to_get("yosys nextpnr-ice40 fpga-icestorm", "yosys", "nextpnr", "icestorm"),
    gates="synth_ice40",
    words={"ICESTORM_LC": "logic cells", "ICESTORM_RAM": "RAM blocks"},
    cells=re.compile(r"SB_(LUT4|CARRY|DFF\w*|RAM40_4K\w*|IO)"),     # what icebox_vlog reads back: no PLL or multiplier
    clock_ports=("C", "RCLK", "WCLK", "RCLKN", "WCLKN", "INPUT_CLK", "OUTPUT_CLK"), refuses=_ice40_refuses,
    net=re.compile(r"(\$SB_IO_IN)?(_\$glb_clk)?$"),
    constraints=lambda pins, mhz: "".join([f"set_io {p} {n}\n" for p, n in pins.items()] + [f"set_frequency {p} {f:.6f}\n" for p, f in mhz.items()]),
    fit=lambda options, files: [*options, "--pcf", files["constraints"], "--asc", files["fitted"]],
    pack=_ice40_pack, ending="bin", tested="the bitstream",
    ram_note="a real iCE40's RAM blocks were seen to read as 0 for about 3 us after loading, whatever they start with: hold the chip in reset "
             "longer than that")


# ----------------------------------------------------------------------------- Lattice ECP5: Project Trellis writes its bitstream
def _ecp5_open(cell: dict, driven: set) -> None:
    """Gives every input of a cell that nothing drives the level it has in the FPGA, as nextpnr writes it into the bitstream."""
    kind, on, params = cell["type"], cell["connections"], cell["parameters"]
    if kind == "TRELLIS_COMB":                                  # an open one of these can be missing
        cell["port_directions"] |= dict.fromkeys("ABCD", "input")
    for port in [p for p, way in cell["port_directions"].items() if way == "input" and not driven.intersection(on.get(p, []))]:
        level = "0"
        if params.get("MODE") == "CCU2" and port in ("A", "B", "C", "D"):
            level = "1"
        elif kind == "TRELLIS_FF" and port == "LSR":            # no reset
            level = "1" if params.get("LSRMUX") == "INV" else "0"
        elif kind == "DP16KD":                                  # its controls are 1, inverted unless the design says otherwise; the rest is 0
            if port.startswith(("CLK", "WE", "RST", "CS")):
                level = "1"
                params.setdefault(f"{port}MUX", "INV")
            else:
                level = "1" if port.startswith(("CE", "OCE")) else params.get(f"{port}MUX", "0").strip()
        on[port] = [level]


def _ecp5_pack(step, tools: dict, dev: Device, files: dict) -> tuple[set, list]:
    step([tools["pack"], files["fitted"], files["bitstream"]])
    wired = files["fitted"].with_name("wired.json")
    design = json.loads(wired.read_text(encoding="utf-8"))["modules"]
    module = next(iter(design.values()))
    cells = module["cells"].values()
    driven = {bit for c in [*cells, {"port_directions": {p: "output" for p, v in module["ports"].items() if v["direction"] == "input"},
                                     "connections": {p: v["bits"] for p, v in module["ports"].items()}}]
              for p, way in c["port_directions"].items() if way == "output" for bit in c["connections"].get(p, [])}
    for cell in cells:
        if cell["type"] == "TRELLIS_COMB":                      # the upper of a slice's two joins two pairs, the lower one its own pair
            cell["parameters"]["UPPER"] = "1" if cell["attributes"]["NEXTPNR_BEL"].endswith("K1") else "0"
        _ecp5_open(cell, driven)
        cell["attributes"] = {}
    module["netnames"] = {}
    wired.write_text(json.dumps({"modules": {FITTED: module}}), encoding="utf-8")
    return set(module["ports"]), [f'read_verilog "{(MODELS / "ecp5_cells.v").as_posix()}"', f'read_json "{wired.as_posix()}"']


ECP5 = Family(
    programs={"yosys": "yosys", "nextpnr": "nextpnr-ecp5", "pack": "ecppack"},
    how_to_get=_how_to_get("yosys nextpnr-ecp5 fpga-trellis", "yosys", "nextpnr", "prjtrellis"),
    gates="synth_ecp5 -nodsp",
    words={"TRELLIS_COMB": "logic cells", "TRELLIS_FF": "registers", "DP16KD": "RAM blocks"},
    cells=re.compile("LUT4|PFUMX|L6MUX21|CCU2C|TRELLIS_FF|TRELLIS_DPR16X4|DP16KD"),
    clock_ports=("CLK", "WCK", "CLKA", "CLKB"),
    net=re.compile(r"^\$glbnet\$|\$TRELLIS_IO_IN$"),
    constraints=lambda pins, mhz: "".join([f'LOCATE COMP "{p}" SITE "{n}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;\n' for p, n in pins.items()]
                                          + [f'FREQUENCY PORT "{p}" {f:.6f} MHZ;\n' for p, f in mhz.items()]),
    fit=lambda options, files: [*options, "--lpf", files["constraints"], "--textcfg", files["fitted"], "--write", files["fitted"].with_name("wired.json")],
    pack=_ecp5_pack, ending="bit", tested="the wired design",
    untested="the one program that makes Verilog of an ECP5's bitstream (Project Trellis's ecp_vlog.py) leaves RAM blocks out and is in no package. "
             "What was tested is the placed and wired design that the bitstream was written from")


# ----------------------------------------------------------------------------- the parts
FLASH = "is also a pin of the flash memory the FPGA loads itself from"
LOADS = "is also one of the pins the FPGA can be loaded through"


def _balls(text: str) -> tuple:
    """'A 2-5,7 B 1': the balls A2, A3, A4, A5, A7, B1."""
    words, out = text.split(), []
    for row, columns in zip(words[::2], words[1::2]):
        for part in columns.split(","):
            first, _, last = part.partition("-")
            out += [f"{row}{n}" for n in range(int(first), int(last or first) + 1)]
    return tuple(out)


# Pins from the tables of IceStorm and Project Trellis, their jobs from Lattice's data sheets and pinouts; tests/test_fpga.py compares them with
# KiCad's symbols. The rest is from Lattice's data sheets: iCE40 FPGA-DS-02008 (2.4, tables 4.21, 4.23) and FPGA-DS-02029 (4.1, tables 2.1, 4.26,
# 4.28), nextpnr would use all 7680 cells of the HX4K's die; ECP5 DS1044 (clock tree of speed grade 6), and loads_ms from FPGA-TN-02039 (2.3, table 4.1):
# 18.35 Mbit at 2.4 MHz
DEVICES = {
    "ICE40UP5K-SG48": Device(
        ICE40, ("--up5k", "--package", "sg48"), 35, 185, {"ICESTORM_LC": 5280, "ICESTORM_RAM": 30}, 140,
        (2, 3, 4, 6, *range(9, 14), 18, 19, 20, 21, 23, 25, 26, 27, 28, 31, 32, *range(34, 39), *range(42, 49)),
        {**dict.fromkeys(range(14, 18), FLASH), **dict.fromkeys((39, 40, 41), "can only pull low (open drain, for an LED)")}),
    "ICE40HX4K-TQ144": Device(
        ICE40, ("--hx4k", "--package", "tq144"), 21, 275, {"ICESTORM_LC": 3520, "ICESTORM_RAM": 20}, 230,
        (*range(1, 5), *range(7, 13), *range(15, 27), 28, 29, *range(31, 35), 37, 38, 39, *range(41, 46), 47, 48, 49, 52, 55, 56, 60, 61, 62,
         *range(73, 77), *range(78, 86), 87, 88, 90, 91, *range(93, 100), 101, 102, *range(104, 108), 110, *range(112, 123), 124, 125, 128, 129,
         130, *range(134, 140), *range(141, 145)),
        {**dict.fromkeys((67, 68, 70, 71), FLASH), **dict.fromkeys((63, 64), "also chooses the design to load, on a board that uses that")}),
    "ICE40HX8K-BG121": Device(          # the HX4K's die, sold whole
        ICE40, ("--hx8k", "--package", "bg121"), "G1", 275, {"ICESTORM_LC": 7680, "ICESTORM_RAM": 32}, 230,
        _balls("A 1-11 B 1-9,11 C 1-4,7-9,11 D 1-3,5,7,9-11 E 1-3,8-11 F 1-4,9-11 G 1-3,8-11 H 1-3,7,10,11 J 1-5,7,8,10,11 K 1-7,11 L 1-5,7"),
        {**dict.fromkeys(("J9", "K9", "K10", "L10"), FLASH), **dict.fromkeys(("H9", "L8"), "also chooses the design to load, on a board that uses that")}),
    "LFE5U-85F-6BG381": Device(
        ECP5, ("--85k", "--package", "CABGA381", "--speed", "6"), "G2", 257, {"TRELLIS_COMB": 83640, "TRELLIS_FF": 83640, "DP16KD": 208}, 7650,
        _balls("A 2-19 B 1-6,8-13,15-20 C 1-18,20 D 1-3,5-20 E 1-20 F 1-5,16-20 G 1-3,5,16,18-20 H 1-5,16-18,20 J 1,3-5,16-20 K 1-5,16-20 L "
               "1-5,16-20 M 1,3-5,17-20 N 1-5,16-20 P 1-5,16-20 R 16-18,20 T 16-20 U 16-20"),
        dict.fromkeys(_balls("R 1-3 T 1-3 U 1,2 V 1,2 W 1,2 Y 2"), LOADS)),
}
DEFAULT = "ICE40UP5K-SG48"
