"""The whole chip for a maker: each pin of the chip reaches one pad and works through it, and what the maker doesn't take is said.

The piece of Verilog between the chip and the maker's pads is made here for every example chip and every maker, and the chip's own
tests run from pad to pad. That needs only Verilator. A real layout, with the maker's own check, is in CI's job "chip layout".
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import signal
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
from kicad_mcp.silicon.build import build
from kicad_mcp.silicon.description import load
from kicad_mcp.silicon.same import same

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


def _job(work: Path, chip, maker, size=None) -> M.Job:
    slots = work / "template" / "src" / "slot_defines.svh"
    slots.parent.mkdir(parents=True, exist_ok=True)
    slots.write_text(SLOTS, encoding="utf-8")
    return M.Job(build(load(chip)), size or maker.size, Path("gf180mcuD"), work, Path(sys.executable), {"template": work / "template"})


@pytest.fixture(autouse=True)
def makers_files(work, monkeypatch):
    """The parts of the makers' files that boardman reads their sizes and kits from, so that no test downloads them."""
    files = work / "makers"
    for size in ("0p5x0p5", "0p5x1", "1x0p5", "1x1"):
        f = files / "template" / "librelane" / "slots" / f"slot_{size}.yaml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    for kit in ("gf180mcuD", "sky130A"):
        f = files / "tools" / "tech" / kit / "tile_sizes.yaml"
        f.parent.mkdir(parents=True)
        f.write_text('micro: "0 0 70 51"\n1x1: "0 0 161 111"\n2x2: "0 0 334 225"\n', encoding="utf-8")
    monkeypatch.setattr(M.Maker, "files", lambda _: {"template": files / "template", "tools": files / "tools"})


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


def test_gates_outside_the_chips_folder_are_tested_too(work):
    """A whole chip is checked from a copy, and its files go beside the chip itself."""
    chip = _copy(work, "servo4")
    gates = work / "elsewhere" / "tt_um_servo4.gates.v"
    gates.parent.mkdir()
    shutil.copy2(chip / "servo4.v", gates)
    assert C._tested(load(chip), 300, gates)["passed"] is True
    if os.name != "nt":             # a folder by another name is the same folder, as Windows' short names are
        (work / "short").symlink_to(chip, target_is_directory=True)
        shutil.copy2(chip / "servo4.v", chip / "gates.v")
        assert C._tested(load(chip), 300, work / "short" / "gates.v")["passed"] is True
    gates.write_text(gates.read_text(encoding="utf-8").replace("15'd500", "15'd501"), encoding="utf-8")
    assert C._tested(load(chip), 300, gates)["passed"] is False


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
                            ("tinytapeout:9x9", "sky130A", "has the sizes 1x1, 2x2 in sky130A"), ("tinytapeout:micro", "sky130A", "not 'micro'")):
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
    from kicad_mcp.lib.custom_parts import create_footprint, create_symbol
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
    assert "70DS" in module["solder"].split(",")[0], "the socket is soldered, and the module has the plug"
    s = create_symbol(project["project"], "SERVO4", str(at))
    f = create_footprint(project["project"], "SERVO4_module", str(at))
    assert s["pins"] == 70 and f["pads"] == 70, (s, f)
    assert M.module(M.MAKERS["Tiny Tapeout"], job, pads) is None, "a package that boardman doesn't know is not made up"


def test_firmware_runs_against_the_packaged_chip_on_a_board(work):
    """The same encoder firmware as for the bare chip, now with the module's 70 pins between them."""
    from kicad_mcp.sim import firmware as F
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


def _wait(call, seconds=60):
    end = time.monotonic() + seconds
    while (r := call())["status"] == "running":
        assert time.monotonic() < end, r
        time.sleep(0.2)
    return r


linux = pytest.mark.skipif(os.name == "nt", reason="LibreLane doesn't run on Windows, and the tool says so")
SLOW = "import time\ndef test_slow(chip):\n    time.sleep({s})\n    assert False\n"


def _ask(chip, wait=0.3, maker="wafer.space", kit=None):
    d = C._in(chip, kit)
    return later.whole_chip(d, *M.chosen(maker, d.kit), wait)


def _slow(work, seconds, name="servo4") -> tuple[Path, Path]:
    """A chip whose own test takes that long and fails, so that nothing is laid out; and the file with its process' number."""
    chip = _copy(work, name)
    (chip / "test.py").write_text(SLOW.format(s=seconds), encoding="utf-8")
    assert _ask(chip)["status"] == "running"
    return chip, max((L.builds_dir() / "jobs").glob("*/pid"), key=lambda f: f.stat().st_mtime)


@linux
def test_a_long_check_runs_on_and_says_where_it_stands(work):
    chip, pid = _slow(work, 100)
    first = int(pid.read_text())
    r = _ask(chip)
    assert r["status"] == "running" and r["passed"] is None and "call again" in r["why"] and int(pid.read_text()) == first, r
    (chip / "table.hex").write_text("1\n", encoding="utf-8")            # any file of the chip counts, not only its Verilog
    (chip / "test.py").write_text(SLOW.format(s=1), encoding="utf-8")
    r = _wait(lambda: _ask(chip, 3))
    assert int(pid.read_text()) != first and r["passed"] is False and "its own tests fail" in r["chip"]["why"], r
    with pytest.raises(ProcessLookupError):
        os.kill(first, 0)
    second = pid.read_text()
    assert _ask(chip) == _ask(chip, maker="wafer.space:0p5x0p5") == r and pid.read_text() == second, "asked again, it was made again"
    (chip / "table.hex").write_text("2\n", encoding="utf-8")
    assert _ask(chip)["status"] == "running" and pid.read_text() != second, "an old result was told for a changed table"
    _wait(lambda: _ask(chip, 3))
    shutil.rmtree(chip / L.WHOLE_FOLDER)
    assert _ask(chip)["status"] == "running", "its files are gone, and it wasn't made again"
    _wait(lambda: _ask(chip, 3))


@linux
def test_only_what_the_result_depends_on_starts_it_anew(work, monkeypatch):
    """A source in a folder with one of boardman's own names counts; git, words, firmware and what a test writes don't."""
    chip = _copy(work, "servo4")
    deep = chip / "rtl" / "chip" / "servo4.v"
    deep.parent.mkdir(parents=True)
    (chip / "servo4.v").rename(deep)
    d = json.loads((chip / "chip.json").read_text(encoding="utf-8"))
    (chip / "chip.json").write_text(json.dumps({**d, "sources": ["rtl/chip/servo4.v"]}), encoding="utf-8")
    (chip / "test.py").write_text("import time, pathlib\ndef test_no(chip):\n    pathlib.Path('seen.txt').write_text(str(time.time()))\n    assert False\n", encoding="utf-8")
    r = _wait(lambda: _ask(chip, 3))
    pid = max((L.builds_dir() / "jobs").glob("*/pid"), key=lambda f: f.stat().st_mtime)
    first = pid.read_text()
    for name in (".git/index", "firmware/main.c", "README.md", "waves/x.vcd", "fpga/servo4.fitted.v"):
        (chip / name).parent.mkdir(exist_ok=True)
        (chip / name).write_text("new", encoding="utf-8")
    monkeypatch.setenv("PATH", os.environ["PATH"] + os.pathsep + str(work))
    assert _ask(chip) == r and pid.read_text() == first and not (chip / "seen.txt").exists(), "made again for nothing"
    deep.write_text("not Verilog", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Verilator refuses"):
        _wait(lambda: _ask(chip, 3))


@linux
def test_two_makers_at_once_leave_each_other_alone(work):
    chip, pid = _slow(work, 4)
    assert _ask(chip, maker="Tiny Tapeout")["status"] == "running"
    os.kill(int(pid.read_text()), 0)
    folders = {_wait(lambda: _ask(chip, 3, m))["part"] and L.whole_folder(load(chip), *M.chosen(m, "gf180mcuD")) for m in M.MAKERS}
    assert len(folders) == 2 and all((chip / f).is_dir() for f in folders), folders


@linux
def test_callers_at_the_same_moment_start_one_check(work):
    import threading
    chip = _copy(work, "servo4")
    (chip / "test.py").write_text(SLOW.format(s=3), encoding="utf-8")
    said = []
    callers = [threading.Thread(target=lambda: said.append(_ask(chip)["status"])) for _ in range(6)]
    before = set((L.builds_dir() / "jobs").glob("*")) if (L.builds_dir() / "jobs").is_dir() else set()
    for t in callers:
        t.start()
    for t in callers:
        t.join()
    assert said == ["running"] * 6, said
    assert len(set((L.builds_dir() / "jobs").glob("*")) - before) == 1 and len([p for p in later._STARTED if p.poll() is None]) == 1
    _wait(lambda: _ask(chip, 3))


@linux
def test_a_check_that_was_killed_is_told_once(work):
    chip, pid = _slow(work, 100)
    os.killpg(int(pid.read_text()), signal.SIGKILL)
    time.sleep(0.5)
    with pytest.raises(RuntimeError, match="was killed"):
        _ask(chip)
    assert _ask(chip)["status"] == "running"
    os.killpg(int(pid.read_text()), signal.SIGTERM)


def test_files_of_an_earlier_chip_do_not_stay(work):
    """A chip that now fails its tests must not stand beside the finished file and the pinout of the one before."""
    chip = _copy(work, "servo4")
    (chip / "test.py").write_text("def test_no(chip):\n    assert False\n", encoding="utf-8")
    d = chip / L.whole_folder(load(chip), M.MAKERS["wafer.space"], "0p5x0p5")
    d.mkdir(parents=True)
    old = [d / f"chip_top.{end}" for end in ("gds", "png", "gates.v", "module.json")]
    for f in old:
        f.write_text("", encoding="utf-8")
    r = C.whole(chip, "gf180mcuD", "wafer.space:0p5x0p5")
    assert r["passed"] is False and not any(f.exists() for f in old), r


def _precheck(work, maker, said: dict, monkeypatch) -> dict:
    """What the maker's check says when its program ended like this."""
    job = _job(work, CHIPS / "servo4", maker)
    top = maker.top(job.desc)
    for f in (f"final/gds/{top}.gds", f"final/lef/{top}.lef", f"final/pnl/{top}.pnl.v"):
        (work / "run" / f).parent.mkdir(parents=True, exist_ok=True)
        (work / "run" / f).write_text("", encoding="utf-8")

    def tool(_, cmd, cwd, log=None):
        if "-c" in cmd:
            whole = {"gaps": [], "corners": 4, "sealed": True, "bonds_um": [[934, 26, 1002, 91], [1844, 1537, 1910, 1605]]}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(whole) if maker.name == "wafer.space" else "pnl", "")
        for name, text in said.get("files", {}).items():
            at = (work / "maker" / "runs" / "run" if maker.name == "wafer.space" else cwd / "reports") / name
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_text(text, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, said["code"], "", said.get("stderr", ""))
    shutil.rmtree(work / "maker", ignore_errors=True)
    (work / "makers" / "tools" / "precheck").mkdir(exist_ok=True)
    monkeypatch.setattr(M, "_tool", tool)
    job = dataclasses.replace(job, files={**maker.files(), "check": work})
    return maker.check(job, work / "run", work / "run" / "final" / "gds" / f"{top}.gds")


LOG_LINE = "2026-12-27 15:29:17 +0000: Memory Usage (249432K) : # Setup took 1.09 seconds"


def _results(message: str | None, kind: str = "precheck_failure.PrecheckFailure") -> dict:
    error = f'<error message="{message}">Traceback\n{kind}: {message}</error>' if message else ""
    return {"results.xml": f'<testsuites><testsuite><testcase name="Pin check"/><testcase name="KLayout GF180MCU DRC">{error}</testcase></testsuite></testsuites>'}


def test_a_makers_program_that_broke_off_says_nothing_about_the_chip(work, monkeypatch):
    """Only what its check found is a fault. One that never ran, or ended by itself, leaves the chip not checked."""
    space, tiny = M.MAKERS["wafer.space"], M.MAKERS["Tiny Tapeout"]
    heap = "ERROR: RuntimeError: 'sized': Heap lost: the DeepShapeStore container no longer exists"
    for maker, said, passed, failed, unknown in (
            (space, {"code": 0}, 3, 0, 0),
            (space, {"code": 1, "files": {"error.log": "64 KLayout density errors found. - deferred"}}, 2, 1, 0),
            (space, {"code": 1, "files": {"error.log": "Error: Couldn't find ID cell: 'gf180mcu_ws_ip__marker'."}}, 2, 1, 0),
            (space, {"code": 1, "files": {"error.log": "1 KLayout zero area polygons count found."}}, 2, 1, 0),
            (space, {"code": 1, "files": {"error.log": f"{LOG_LINE}\n{heap}"}}, 2, 0, 1),
            (space, {"code": 1, "stderr": "FileNotFoundError: [Errno 2] No such file or directory: 'klayout'"}, 2, 0, 1),
            (space, {"code": -9, "stderr": "x.py:97: DeprecationWarning: Call to deprecated method"}, 2, 0, 1),
            (tiny, {"code": 0, "files": _results(None)}, 1, 0, 0),
            (tiny, {"code": 1, "files": _results("Klayout gf180mcuD failed with 3 DRC violations")}, 0, 1, 0),
            (tiny, {"code": 1, "files": _results("Klayout gf180mcuD failed"), "stderr": heap}, 0, 0, 1),
            (tiny, {"code": 1, "files": _results("No such file: 'klayout'", "FileNotFoundError")}, 0, 0, 1),
            (tiny, {"code": 1, "files": {**_results("Magic DRC failed"), "magic_drc.txt": "[INFO]: COUNT: 4"}}, 0, 1, 0),
            (tiny, {"code": 1, "files": _results("Magic DRC failed")}, 0, 0, 1),
            (tiny, {"code": -9}, 0, 0, 1)):
        r = _precheck(work, maker, said, monkeypatch)
        assert (len(r["passed"]), len(r["failed"]), len(r.get("unknown", {}))) == (passed, failed, unknown), (maker.name, said, r)
        assert "Deprecat" not in str(r) and "Memory Usage" not in str(r) and (said["code"] > -1 or "signal 9 ended it" in str(r)), r
        assert (said.get("stderr") != heap or "Heap lost" in str(r)), r


def test_only_the_known_finding_in_the_foundrys_pads_is_let_pass(work, monkeypatch):
    slots = "chip_top 6\n---\nMetal5 maximum width without slots < 6000 (MSLOTMT.1)\n---\n 934.0um 26.0um 940.0um 32.0um\n 1850.0um 1600.0um 1856.0um 1605.0um\n"
    for more, known in (("", 2), (" 900.0um 900.0um 990.0um 990.0um\n 934.0um 26.0um 940.0um 92.0um\n 934.0um 26.0um 1009.0um 32.0um\n 9.0um 26.0um 940.0um 32.0um\n 934.0um 2.0um 940.0um 32.0um\n", 2), ("---\nMetal2 spacing < 280 (M2.2a)\n---\n 934.0um 26.0um 940.0um 32.0um\n", 2)):
        r = _precheck(work, M.MAKERS["wafer.space"], {"code": 0, "files": {"13-magic-drc/reports/drc.magic.rpt": slots + more}}, monkeypatch)
        assert r["accepted"]["design rules (Magic)"][0] == known, r
    assert "accepted" not in _precheck(work, M.MAKERS["wafer.space"], {"code": 0}, monkeypatch)


def test_a_chips_own_settings_count_where_the_maker_leaves_them(work, monkeypatch):
    chip = _copy(work, "servo4")
    f = chip / "chip.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "layout": {"PL_TARGET_DENSITY_PCT": 80, "DIE_AREA": [0, 0, 9, 9]}}), encoding="utf-8")
    for maker in M.MAKERS.values():
        shutil.rmtree(work / "at", ignore_errors=True)
        (work / "at").mkdir()
        job = dataclasses.replace(_job(work, chip, maker), work=work / "at")
        monkeypatch.setattr(type(maker), "config", lambda *_: {"PL_TARGET_DENSITY_PCT": 35, "DIE_AREA": [0, 0, 1936, 2531]})
        config = L._whole(job.built, maker, job)[0]
        assert config["PL_TARGET_DENSITY_PCT"] == 80 and config["DIE_AREA"] == [0, 0, 1936, 2531], config


@pytest.mark.parametrize("name", ["btn8", "servo4"])
def test_start_values_are_kept_by_the_reset_as_the_maker_calls_it(work, name):
    """The top module of a whole chip has the maker's names for clock and reset, and maybe the other level."""
    maker = M.MAKERS["Tiny Tapeout"]
    job = _job(work, _copy(work, name), maker)
    d, (wrapper, _, _) = job.desc, M.wrap(maker, job)
    inner = "\n".join(f.read_text(encoding="utf-8") for f in d.sources)
    inner, many = re.subn(r"(?m)^(\s*reg\b[^;=,]*?)(\w+)\s*;", r"\1\2 = 0;", inner)
    whole = work / "whole.sv"
    whole.write_text(inner + "\n" + wrapper, encoding="utf-8")
    reads = [f'read_verilog -sv "{whole.as_posix()}"']
    r = same(reads, list(reads), maker.top(d), work, **maker.outer(d))
    assert many and r["passed"] is True, r
    r = same(reads, list(reads), maker.top(d), work, **maker.outer(d) | {"reset": "another"})
    assert r["passed"] is None and "start value" in r["why"], r
    assert M.MAKERS["wafer.space"].outer(d) == {"clock": "clk_PAD", "reset": "rst_n_PAD", "active": d.reset_active if not M.MAKERS["wafer.space"].reset_low else 0}
