"""The whole chip for a maker: each pin of the chip reaches one pad and works through it, and what the maker doesn't take is said.

The piece of Verilog between the chip and the maker's pads is made here for every example chip and every maker, and the chip's own
tests run from pad to pad. That needs only Verilator. A real layout, with the maker's own check, is in CI's job "chip layout".
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.silicon import check as C
from kicad_mcp.silicon import later
from kicad_mcp.silicon import layout as L
from kicad_mcp.silicon import makers as M
from kicad_mcp.silicon.build import _find, build
from kicad_mcp.silicon.description import DEFAULT_KIT, load

CHIPS = Path(__file__).resolve().parent.parent / "examples" / "chips"
EXAMPLES = sorted(p.parent.name for p in CHIPS.glob("*/chip.json"))
SLOTS = "`ifdef SLOT_0P5X0P5\n`define NUM_INPUT_PADS 4\n`define NUM_BIDIR_PADS 38\n`endif\n"
# the maker's finished chip as Verilog: its pads around the piece that wrap() makes
RING = """module chip_top(input clk_PAD, rst_n_PAD, input [3:0] input_PAD, input [3:0] analog_PAD, input [37:0] bidir_PAD{ports});
    wire [37:0] y, a, oe, ie; wire [3:0] unused = analog_PAD;
    assign y = bidir_PAD & ie;
    /* verilator lint_off PINCONNECTEMPTY */
    chip_core #(4, 38, 4) core(.clk(clk_PAD), .rst_n(rst_n_PAD), .input_in(input_PAD), .input_pu(), .input_pd(), .bidir_in(y),
        .bidir_out(a), .bidir_oe(oe), .bidir_ie(ie), .bidir_cs(), .bidir_sl(), .bidir_pu(), .bidir_pd(), .analog());
{assigns}
endmodule
"""


def _installed() -> bool:
    try:
        return bool(L._kit(DEFAULT_KIT) and _find("LIBRELANE", ("librelane",)))
    except FileNotFoundError:
        return False


real = pytest.mark.skipif(not _installed(), reason="LibreLane or its chip kit isn't here: CI's job 'chip layout' has them")


def _job(work: Path, chip, maker, size=None) -> M.Job:
    slots = work / "template" / "src" / "slot_defines.svh"
    slots.parent.mkdir(parents=True, exist_ok=True)
    slots.write_text(SLOTS, encoding="utf-8")
    return M.Job(build(load(chip)), size or maker.sizes[0], work, work, Path(sys.executable), {"template": work / "template"})


def _copy(work: Path, name: str) -> Path:
    return shutil.copytree(CHIPS / name, work / name, ignore=shutil.ignore_patterns("waves", "layout", "chip", "firmware"))


@pytest.mark.parametrize("maker", M.MAKERS.values(), ids=lambda m: m.name)
@pytest.mark.parametrize("name", EXAMPLES)
def test_a_chip_works_from_pad_to_pad(work, name, maker):
    """Its own tests, through the maker's pads: a pin on the wrong pad, turned round or never driven fails them."""
    chip = _copy(work, name)
    job = _job(work, chip, maker)
    wrapper, shell, pads = M.wrap(maker, job)
    d = job.desc
    assert set(pads) == {p.name for p in job.built.pins} and len(set(pads.values())) == len(pads), pads
    inner = "\n".join(f.read_text(encoding="utf-8") for f in d.sources)
    inner = re.sub(rf"\bmodule {d.top}\b", f"module {d.top}_inside", inner)
    ring = ""
    if maker.name == "wafer.space":
        ring = RING.replace("{ports}", "".join(f", output \\bidir[{i}].pad.pad_out , output \\bidir[{i}].pad.pad_drives " for i in range(38)))
        ring = ring.replace("{assigns}", "\n".join(f"    assign \\bidir[{i}].pad.pad_out = a[{i}], \\bidir[{i}].pad.pad_drives = oe[{i}];" for i in range(38)))
    whole = chip / "whole.sv"
    lint = "/* verilator lint_off UNOPTFLAT */\n"
    whole.write_text("\n".join([lint, inner, wrapper.replace(f" {d.top} chip(", f" {d.top}_inside chip("), ring, shell]), encoding="utf-8")
    r = C._tested(d, 300, whole)
    assert r["passed"] is True, r


def test_every_pad_a_pin_can_get_is_on_the_module():
    for size, pads in json.loads(M.MODULES.read_text(encoding="utf-8"))["wafer.space chip on board"]["pins"].items():
        assert len(pads) == 70 and pads.count("GND") == 6 and {"clk", "rst_n"} <= set(pads), size
        numbers = sorted(int(p[6:-1]) for p in pads if p and p.startswith("bidir"))
        assert numbers == list(range(len(numbers))) and len(set(filter(None, pads))) == len([p for p in pads if p not in (None, "VDD", "GND")]) + 2, size


def test_names_that_a_chip_shares_with_the_maker_do_no_harm(work):
    """Ports called like the pads around them, and a top module called like the maker's own."""
    chip = _copy(work, "servo4")
    f = chip / "servo4.v"
    f.write_text(re.sub(r"\bload\b", "ui", re.sub(r"\bchannel\b", "bidir", f.read_text(encoding="utf-8"))), encoding="utf-8")
    for maker in M.MAKERS.values():
        shell = M.wrap(maker, _job(work, chip, maker))[1]
        declared = re.findall(r"wire (?:\[\d+:\d+\] )?(\w+)", shell)
        assert len(declared) == len(set(declared)), declared
    f.write_text(f.read_text(encoding="utf-8").replace("module servo4", "module chip_core"), encoding="utf-8")
    d = json.loads((chip / "chip.json").read_text(encoding="utf-8"))
    (chip / "chip.json").write_text(json.dumps({**d, "top": "chip_core"}), encoding="utf-8")
    with pytest.raises(ValueError, match="give the chip's top module another name"):
        M.wrap(M.MAKERS["wafer.space"], _job(work, chip, M.MAKERS["wafer.space"]))


def test_miso_lets_go_of_its_pad_when_the_chip_is_not_selected(work):
    for maker in M.MAKERS.values():
        wrapper, _, pads = M.wrap(maker, _job(work, _copy(work / maker.name, "btn8"), maker))
        cs, miso = (re.fullmatch(r"(\w+)\[(\d+)\]", pads[p]).groups() for p in ("cs_n", "miso"))
        line = next(ln for ln in wrapper.splitlines() if re.search(rf"_oe\[{miso[1]}\] = ", ln))
        assert re.search(rf"_oe\[{miso[1]}\] = ~\w+\[{cs[1]}\];", line), (pads, line)


def test_a_reset_is_turned_round_only_for_a_maker_that_holds_it_low(work):
    chip = _copy(work, "servo4")        # its reset is active high
    for maker, turned in ((M.MAKERS["wafer.space"], False), (M.MAKERS["Tiny Tapeout"], True)):
        wrapper, shell, _ = M.wrap(maker, _job(work, chip, maker))
        assert (".reset({~rst_n})" in wrapper) is turned and ("(~reset)" in shell) is turned, wrapper


def test_what_a_maker_does_not_take_is_said(work):
    for text, kit, says in (("acme", "gf180mcuD", "maker must be one of wafer.space, Tiny Tapeout"), ("wafer.space", "sky130A", "it takes gf180mcuD"),
                            ("tinytapeout:9x9", "sky130A", "has the sizes 1x1")):
        with pytest.raises(ValueError, match=re.escape(says)):
            M.chosen(text, kit)
    assert [M.chosen(t, "gf180mcuD")[1] for t in (None, "Wafer.Space:0p5x1", "tiny-tapeout:2x2")] == ["0p5x0p5", "0p5x1", "2x2"]
    many = work / "many"
    many.mkdir()
    (many / "many.v").write_text("module many(input wire clk, input wire [20:0] a, output wire [7:0] q);\n assign q = a[7:0] ^ {8{clk}} ^ a[15:8] ^ {3'b0, a[20:16]};\nendmodule\n")
    (many / "chip.json").write_text(json.dumps({"part": "MANY", "top": "many", "sources": ["many.v"], "clock": {"pin": "clk", "hz": 1000000}}))
    with pytest.raises(ValueError, match="too many pins for Tiny Tapeout 1x1"):
        M.wrap(M.MAKERS["Tiny Tapeout"], _job(work, many, M.MAKERS["Tiny Tapeout"]))
    M.wrap(M.MAKERS["wafer.space"], _job(work, many, M.MAKERS["wafer.space"]))
    with pytest.raises(ValueError, match="maker is for the stage 'chip'"):
        C.check(many, "layout", maker="wafer.space")


def test_the_packaged_chip_becomes_a_symbol_and_a_footprint(work, project):
    from kicad_mcp.custom_parts import create_footprint, create_symbol
    maker = M.MAKERS["wafer.space"]
    job = _job(work, _copy(work, "servo4"), maker)
    pads = M.wrap(maker, job)[2]
    module = M.module(maker, job, pads)
    at = work / "servo4.module.json"
    at.write_text(json.dumps(module), encoding="utf-8")
    pins = {p["number"]: p for p in module["pins"]}
    assert len(pins) == len(module["pads"]) == 70 and pins["8"]["name"] == "CLOCK" and pins["7"]["name"] == "RESET", pins
    assert {p["name"] for p in pins.values()} >= {"PULSE0", "PULSE3", "FRAME", "WIDTH7", "VDD", "GND"}
    assert [n for n, p in pins.items() if p["name"] == "GND"] == ["10", "18", "25", "45", "53", "61"]
    # the module seen from above, with its plug underneath: 1 bottom left, 35 top left, 36 top right, 70 bottom right
    where = {p["number"]: (p["x_mm"], p["y_mm"]) for p in module["pads"]}
    assert (where["1"], where["35"], where["36"], where["70"]) == ((-1.54, 6.8), (-1.54, -6.8), (1.54, -6.8), (1.54, 6.8)), where
    s = create_symbol(project["project"], "SERVO4", str(at))
    f = create_footprint(project["project"], "SERVO4_module", str(at))
    assert s["pins"] == 70 and f["pads"] == 70, (s, f)
    assert M.module(M.MAKERS["Tiny Tapeout"], job, pads) is None, "a package that boardman doesn't know is not made up"


def test_firmware_runs_against_the_packaged_chip_on_a_board(work):
    """The same encoder firmware as for the bare chip, now with the module's 70 pins between them."""
    from kicad_mcp import firmware as F
    from test_own_chips import PHASES, QDEC16, _board, _elf, _spi_nets
    maker = M.MAKERS["wafer.space"]

    def pins_of(built):
        job = _job(work, built.description.path, maker)
        return M.module(maker, job, M.wrap(maker, job)[2])["pins"]
    sch, pins = _board(work, "wheel", {"U2": QDEC16}, _spi_nets("U2"), pins_of=pins_of)
    positions = [1, 2, 3, 2]
    turns = [{"at": 0.02 + 0.002 * i, "part": "U2", "set": dict(zip("AB", PHASES[p % 4]))} for i, p in enumerate(positions)]
    r = F.run_firmware(sch, _elf(QDEC16 / "firmware" / "main.c", work / "wheel.elf"), pins, seconds=0.04, inputs=turns, chips=str(QDEC16))
    assert r["uart"] == {"usart1": "id 81 ok\n" + "".join(f"position {p}\n" for p in positions)} and r["errors"] == [], r


@real
def test_a_gap_in_the_pads_or_the_seal_is_found(work):
    """A small ring of made-up pads, whole and then broken in each way that would leave a chip without protection."""
    make = """import sys
import klayout.db as db
out, fault = sys.argv[1:]
ly = db.Layout(); edge = ly.layer(0, 0); top = ly.create_cell("chip_top")
def cell(name, w, h):
    c = ly.create_cell(name); c.shapes(edge).insert(db.DBox(0, 0, w, h)); return c
pad, corner, seal = cell("gf180mcu_fd_io__bi_24t", 100, 100), cell("gf180mcu_fd_io__cor", 100, 100), cell("sealring", 500, 500)
at = [(x, y) for x in range(50, 450, 100) for y in range(50, 450, 100) if x in (50, 350) or y in (50, 350)]
for x, y in at:
    c = corner if x in (50, 350) and y in (50, 350) else pad
    if (fault, x, y) not in (("gap", 150, 50), ("corner", 350, 350)):
        top.insert(db.DCellInstArray(c, db.DTrans(float(x), float(y))))
if fault != "seal":
    top.insert(db.DCellInstArray(seal, db.DTrans()))
ly.write(out)
"""
    python = L._python(_find("LIBRELANE", ("librelane",)))
    said = {}
    for fault in ("none", "gap", "corner", "seal"):
        gds = work / f"{fault}.gds"
        subprocess.run([python, "-c", make, gds, fault], check=True)
        r = subprocess.run([python, "-c", M.RING, gds, "chip_top", "gf180mcu_fd_io__", "0", "0"], capture_output=True, text=True, check=True)
        said[fault] = json.loads(r.stdout)
    assert said["none"] == {"pads": 12, "corners": 4, "gaps": [], "sealed": True}, said
    assert said["gap"]["gaps"] == ["south: 150 to 250 um"] and said["corner"]["corners"] == 3 and len(said["corner"]["gaps"]) == 2, said
    assert said["seal"]["sealed"] is False, said


@real
def test_a_tile_is_made_and_passes_the_makers_own_check(work):
    r = C.whole(_copy(work, "servo4"), None, "Tiny Tapeout")
    made = r["chip"]
    assert r["passed"] is True and not made["checks_failed"], r
    assert L.ON_GATES in made["checks_passed"] and any(c.startswith("Tiny Tapeout's own check, all") for c in made["checks_passed"]), made
    assert {"gds", "picture", "gates", "log"} == set(made["files"]) and all(Path(f).is_file() for f in made["files"].values()), made


def _wait(call, seconds=60):
    end = time.monotonic() + seconds
    while (r := call())["status"] == "running":
        assert time.monotonic() < end, r
        time.sleep(0.2)
    return r


@pytest.mark.skipif(os.name == "nt", reason="LibreLane doesn't run on Windows, and the tool says so")
def test_a_long_check_runs_on_and_says_where_it_stands(work):
    chip = _copy(work, "servo4")
    slow = "import time\ndef test_slow(chip):\n    time.sleep({s})\n    assert False\n"
    (chip / "test.py").write_text(slow.format(s=100), encoding="utf-8")
    ask = lambda: later.whole_chip(load(chip), None, None, 0.3)
    r = ask()
    assert r["status"] == "running" and r["passed"] is None and "call again" in r["why"], r
    folder = max((L.builds_dir() / "jobs").iterdir(), key=lambda d: d.stat().st_mtime)
    first = int((folder / "pid").read_text())
    assert ask()["status"] == "running" and int((folder / "pid").read_text()) == first, "the same question started it again"
    (chip / "test.py").write_text(slow.format(s=1), encoding="utf-8")
    r = _wait(lambda: later.whole_chip(load(chip), None, None, 3))
    assert int((folder / "pid").read_text()) != first and r["passed"] is False and "its own tests fail" in r["chip"]["why"], r
    assert later.whole_chip(load(chip), None, None, 0.3) == r, "the result of the same chip is there without another run"
    with pytest.raises(ProcessLookupError):
        os.kill(first, 0)


@pytest.mark.skipif(os.name == "nt", reason="LibreLane doesn't run on Windows, and the tool says so")
def test_a_long_check_that_died_is_an_error_not_a_result(work):
    chip = _copy(work, "servo4")
    (chip / "test.py").write_text("import os, signal\ndef test_x(chip):\n    os.kill(os.getppid(), signal.SIGKILL)\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="died after 0 minutes"):
        _wait(lambda: later.whole_chip(load(chip), None, None, 0.5))
