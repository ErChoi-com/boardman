"""A chip of the user's own, written in Verilog, does on a board in Renode what its Verilog says, with real firmware talking to it.

The two example chips are the proof: QDEC16 (an encoder counter, SPI mode 0, registers, interrupt) and BTN8 (eight buttons,
SPI mode 3, a port of eight pins) go through the same files of boardman, which know neither. Their own test.py compare them
with what they are for: the position the encoder was turned to, the buttons held down. Here the question is what lies between
the Verilog and the firmware: no pin change lost however fast, SPI's four modes, a fault in the Verilog told and not hidden,
and the schematic's wires.

Needs Verilator and a C++ compiler, Renode and arm-none-eabi-gcc. The tests of a schematic need KiCad, the others don't.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.silicon import check as C
from kicad_mcp.silicon import renode as OR
from kicad_mcp.silicon.build import build
from kicad_mcp.silicon.description import load
from kicad_mcp.silicon.layout import lay_out
from kicad_mcp.silicon.sim import ChipError, ChipSim
from quality import properties as P

HERE = Path(__file__).resolve().parent
CHIPS = HERE.parent / "examples" / "chips"
QDEC16, BTN8, PADIO1 = CHIPS / "qdec16", CHIPS / "btn8", CHIPS / "padio1"
LINK = QDEC16 / "firmware" / "link.ld"
PHASES = ((0, 0), (1, 0), (1, 1), (0, 1))       # A, B at each position, A leading on the way up

# sends back each byte one byte later, in the SPI mode MODE; sampled on SCK itself, so any wrong edge shows
ECHO = """module echo #(parameter MODE = 0) (input wire clk, input wire sck, input wire mosi, output wire miso, input wire cs_n);
    wire edge_in = sck ^ MODE[1] ^ MODE[0];     // rises where the mode samples
    reg [7:0] got; reg [2:0] n; reg out;
    reg [7:0] send;
    always @(posedge edge_in or posedge cs_n)
        if (cs_n) begin n <= 0; got <= 0; send <= 8'hC5; end
        else begin got <= {got[6:0], mosi}; n <= n + 1; if (n == 7) send <= {got[6:0], mosi}; end
    generate if (MODE[0]) begin
        always @(negedge edge_in or posedge cs_n) if (cs_n) out <= 0; else out <= send[7 - n];
    end else begin
        always @(*) out = send[7 - n];
    end endgenerate
    // held from the sampling edge on, as a real output is: read too late, it is the next bit
    assign miso = out;
    wire unused = clk;
endmodule
"""
PASS1 = """module pass1(input wire clk, input wire in, output reg out);
    always @(posedge clk) out <= in;
endmodule
"""


def _chip(folder: Path, verilog: str, top: str, part: str | None = None, spi_mode: int | None = None, hz=1_000_000, **more) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{top}.v").write_text(verilog, encoding="utf-8")
    d = {"part": part or top.upper(), "top": top, "sources": [f"{top}.v"], "clock": {"pin": "clk", "hz": hz}, **more}
    if spi_mode is not None:
        d["spi"] = {"sck": "sck", "mosi": "mosi", "miso": "miso", "cs": "cs_n", "mode": spi_mode, "hz": hz // 10}
    (folder / "chip.json").write_text(json.dumps(d), encoding="utf-8")
    return folder


def _echo(folder: Path, mode: int) -> Path:
    return _chip(folder / f"echo{mode}", ECHO.replace("MODE = 0", f"MODE = {mode}"), "echo", f"ECHO{mode}", mode)


def _fails(call, *kinds) -> str:
    try:
        call()
    except kinds as e:
        return str(e)
    raise AssertionError(f"wanted {' or '.join(k.__name__ for k in kinds)}")


def _elf(source: Path, out: Path, *flags, link: Path = LINK) -> str:
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    r = subprocess.run([gcc, "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-ffreestanding", "-nostdlib", *flags, "-T", str(link),
                        str(source), "-lgcc", "-o", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return str(out)


def _renode(work: Path, commands: list[str]) -> str:
    """What Renode's monitor prints for the commands."""
    from kicad_mcp.sim.firmware import renode_args, renode_exe
    script = work / "run.resc"
    script.write_text("\n".join([*commands, "quit"]) + "\n", encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="boardman-renode-", ignore_cleanup_errors=True) as home:
        exe = renode_exe()
        r = subprocess.run([str(exe), *renode_args(Path(home)), "-e", f"include @{script.resolve().as_posix()}"], cwd=exe.parent,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    return r.stdout


# ----------------------------------------------------------------------------- the examples, by their own tests
def test_the_example_chips_pass_their_own_tests(work):
    for chip in (QDEC16, BTN8, CHIPS / "servo4"):
        r = C.check(chip)
        assert r["passed"] is True and r["tests_passed"] >= 5, (r.get("why"), r["tests_failed"], r.get("planted_faults"))


def test_the_waveform_of_a_failure_shows_a_failure(work):
    """SERV's tests failed by what its registers woke up with. The run that writes the waveform wakes up with other values, passed, and its
    file was given as the failure's."""
    chip = _chip(work / "wakes1", "module wakes1(input wire clk, input wire in, output wire one, output wire [30:0] many);\n"
                 " reg [31:0] r;\n always @(posedge clk) if (in) r <= 0;\n assign {one, many} = r;\nendmodule\n", "wakes1")
    tests = chip / C.TESTS
    tests.write_text("def test_one(chip):\n    chip.run(3)\n    assert chip.get('one') == 0\n"
                     "SEEN = []\ndef test_many(chip):\n    SEEN.append(chip.get('many'))\n    assert SEEN[1:] or SEEN[0] == 0\n", encoding="utf-8")
    bad = {t["test"]: t for t in C.check(chip)["tests_failed"]}
    text = Path(bad["test_one"]["waves"]).read_text(encoding="utf-8")
    code = re.search(r"\$var wire\s+1 (\S+) one \$end", text)[1]
    assert re.findall(rf"^([01]){re.escape(code)}$", text, re.M) == ["1"]
    assert "waves" not in bad["test_many"] and not (chip / C.WAVES / "test_many.vcd").exists()


def test_what_check_says_of_a_chip_that_is_wrong_or_untested(work):
    """Catches a failed, hanging, crashing or missing test that reads as success."""
    chip = _chip(work / "pass1", PASS1, "pass1")
    r = C.check(chip)
    assert r["passed"] is None and "nothing tested" in r["why"]
    assert [(p["name"], p["type"]) for p in r["symbol_pins"]] == [
        ("CLK", "input"), ("IN", "input"), ("OUT", "output"), ("VDD", "power_in"), ("GND", "power_in")]
    tests = chip / C.TESTS
    tests.write_text("def helper(chip): pass\n", encoding="utf-8")
    assert C.check(chip)["passed"] is None
    tests.write_text("def test_good(chip):\n    chip.set('in', 1); chip.run(1); assert chip.get('out') == 1\n"
                     "def test_bad(chip):\n    chip.run(3)\n    assert chip.get('out') == 1, 'stays low'\n", encoding="utf-8")
    r = C.check(chip)
    assert r["passed"] is False and r["tests_passed"] == 1 and [t["test"] for t in r["tests_failed"]] == ["test_bad"]
    bad = r["tests_failed"][0]
    assert "test.py:5" in bad["why"] and "stays low" in bad["why"]
    assert "$enddefinitions" in Path(bad["waves"]).read_text(encoding="utf-8")
    tests.write_text("def test_ends(chip):\n    import os; os._exit(3)\n", encoding="utf-8")
    r = C.check(chip)
    assert r["passed"] is False and "exit code 3" in r["why"]
    tests.write_text("def test_hangs(chip):\n    while True: pass\n", encoding="utf-8")
    r = C.check(chip, seconds=5)
    assert r["passed"] is False and "still running" in r["why"]


def test_a_test_that_never_ran_or_only_answers_has_not_passed(work):
    """Catches: a test with a yield or an async one never runs, and one that returns what it compared tells nothing by it; each read as passed.
    What each kind must give is written beside it: None passes, else a part of the reason."""
    kinds = {"def {}(chip):\n    chip.run(1)\n    assert chip.get('out') == 0\n": None,
             "def {}(chip):\n    chip.run(1)\n    chip.get('out')\n    return\n": None,
             "def {}(chip):\n    chip.run(1)\n    assert chip.get('out') == 1\n": "AssertionError",
             "def {}(chip):\n    chip.run(1)\n    return chip.get('out') == 1\n": "returned False",
             "def {}(chip):\n    chip.run(1)\n    return chip.get('out') == 0\n": "returned True",
             "def {}(chip):\n    return 0\n": "returned 0",
             "def {}(chip):\n    assert False\n    yield\n": "nothing in it ran",
             "async def {}(chip):\n    assert False\n": "nothing in it ran",
             "async def {}(chip):\n    assert False\n    yield\n": "nothing in it ran"}
    chip = _chip(work / "pass1", PASS1, "pass1")

    def told(bodies):
        (chip / C.TESTS).write_text("".join(b.format(f"test_{i}") for i, b in enumerate(bodies)), encoding="utf-8")
        r = C.check(chip, faults=0)       # (whether they would notice a fault is another question)
        why = {t["test"]: t["why"] for t in r["tests_failed"]}
        return r["passed"], r["tests_passed"], [b if (kinds[b] or "?") in why.get(f"test_{i}", "?") else why[f"test_{i}"] for i, b in enumerate(bodies)]

    def by_hand(bodies):
        good = [b for b in bodies if kinds[b] is None]
        return len(good) == len(bodies), len(good), bodies
    P.matches_reference(told, by_hand, lambda rng: rng.sample(list(kinds), rng.randint(1, 4)) if rng.random() < 0.8 else list(kinds)[:2], seeds=range(12))


# ----------------------------------------------------------------------------- chip.json and the Verilog
def test_a_wrong_description_is_refused_and_says_what(work):
    good = {"part": "PASS1", "top": "pass1", "sources": ["pass1.v"], "clock": {"pin": "clk", "hz": 1000}}
    spi = {"sck": "a", "mosi": "b", "miso": "c", "cs": "d", "mode": 0, "hz": 100}
    folder = _chip(work / "chip", PASS1, "pass1")
    (work / "outside.v").write_text(PASS1, encoding="utf-8")
    for change, says in (
            ({"part": "ab"}, "part"), ({"part": 'X";system("x'}, "part"), ({"top": "a b"}, "top"), ({"sources": []}, "sources"),
            ({"sources": ["../outside.v"]}, "outside"), ({"sources": ["chip.json"]}, ".sv"), ({"clock": {"pin": "clk"}}, "hz"),
            ({"clock": {"pin": "clk", "hz": 0}}, "hz"), ({"clock": {"pin": "clk", "hz": True}}, "hz"), ({"extra": 1}, "extra"),
            ({"reset": {"pin": "r", "active": 0}}, "low or high"), ({"reset": {"pin": "CLK", "active": "low"}}, "two jobs"),
            ({"spi": {**spi, "mode": 4}}, "spi.mode"), ({"spi": {**spi, "hz": 501}}, "two cycles"), ({"spi": {**spi, "cs": "c"}}, "two jobs")):
        (folder / "chip.json").write_text(json.dumps({**good, **change}), encoding="utf-8")
        why = _fails(lambda: load(folder), ValueError)
        assert says in why and "chip.json" in why, (change, why)
    (folder / "chip.json").write_text("{", encoding="utf-8")
    _fails(lambda: load(folder), ValueError)
    _fails(lambda: load(work / "nowhere"), FileNotFoundError)


def test_a_fault_in_the_verilog_is_told_with_its_line(work):
    def why(verilog, top="t", **more):
        return _fails(lambda: build(load(_chip(work / "bad", verilog, top, "BAD1", **more))), ValueError)
    assert re.search(r"t\.v:2:\d+: syntax error", why("module t(input wire clk);\n wire = ;\nendmodule\n"))
    many = why("module t(input wire clk);\n" + " undefined u(clk);\n" * 200 + "endmodule\n")
    lines, log = re.search(r"\[20 of (\d+) lines; all of them: (.+)\]$", many).groups()
    whole = [ln for ln in Path(log).read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(many.splitlines()) == 22 and len(whole) == int(lines) > 20, many
    assert "WIDTH" in why("module t(input wire clk, output reg q);\n always @(posedge clk) q <= 2'b10;\nendmodule\n")
    assert "alone has more than 64 pins" in why("module t(input wire clk, input wire [64:0] wide);\nendmodule\n")
    assert "clock.pin" in why("module t(input wire ck);\nendmodule\n")
    assert "spi.miso" in why("module t(input wire clk, input wire sck, input wire mosi, input wire miso, input wire cs_n);\nendmodule\n", spi_mode=0)
    assert "another name" in why("module t(input wire clk, input wire eval);\nendmodule\n")
    assert "a__b" in why("module t(input wire clk, input wire a__b);\nendmodule\n")
    assert "one pin name" in why("module t(input wire clk, input wire a_b, input wire ab);\nendmodule\n")


def test_an_inout_is_the_chips_while_it_drives_it_and_the_boards_otherwise(work):
    v = ("module both(input wire clk, input wire on, input wire [3:0] d, inout wire [4:1] dq, output reg [3:0] q, output wire [63:0] many,\n"
         " input wire sck, input wire mosi, inout wire miso, input wire cs_n);\n assign dq = on ? d : 4'bz;\n always @(posedge clk) q <= dq;\n"
         " assign miso = cs_n ? 1'bz : mosi;\n assign many = {16{q}};\n wire unused = sck;\nendmodule\n")
    folder = _chip(work / "both", v, "both", spi_mode=0)
    with ChipSim(folder) as chip:                       # with more than 64 pins in all
        def level(name, first=0):
            return [chip.get(f"{name}[{i + first}]") for i in range(4)]
        for on, inside, outside in ((0, 5, 9), (1, 5, 9), (1, 12, 9), (0, 12, 9), (0, 12, 6)):
            chip.set("on", on)
            for i in range(4):
                chip.set(f"d[{i}]", inside >> i & 1)
                chip.set(f"dq[{i + 1}]", outside >> i & 1)
            wanted = [(inside if on else outside) >> i & 1 for i in range(4)]
            assert level("dq", 1) == wanted and [chip.drives(f"dq[{i}]") for i in range(1, 5)] == [bool(on)] * 4 and level("dq", 1) == wanted
            chip.run(1)
            assert level("q") == wanted and chip.get("many[63]") == wanted[3]
        chip.set("miso", 1)
        assert not chip.drives("miso") and chip.get("miso") == 1 and chip.spi([0xA5, 0x3C]) == bytes([0xA5, 0x3C])
        assert chip.get("dq[1]") == 0 and chip.get("dq[2]") == 1        # what was put there is there again after each question
        assert "no inout" in _fails(lambda: chip.drives("q[0]"), ValueError)
    types = {p["name"]: p["type"] for p in C.check(folder)["symbol_pins"]}
    assert (types["DQ1"], types["MISO"], types["Q0"], types["ON"]) == ("bidirectional", "bidirectional", "output", "input")
    assert "dq, miso is an inout" in _fails(lambda: lay_out(build(load(folder)), None), ValueError)


def test_an_fpgas_cell_is_there_unless_the_chip_has_its_own(work):
    v = "module cell1(input wire clk, input wire d, output wire q);\n SB_LUT4 #(.LUT_INIT(16'h{})) u(.O(q), .I0(d), .I1(1'b0), .I2(1'b0), .I3(clk));\nendmodule\n"
    own = ("module SB_LUT4 #(parameter [15:0] LUT_INIT = 0) (output wire O, input wire I0, input wire I1, input wire I2, input wire I3);\n"
           " assign O = !(I0 | I1 | I2 | I3 | LUT_INIT[0]);\nendmodule\n")
    for name, verilog in (("theirs", v.format("5555")), ("own", v.format("AAAA") + own)):
        with ChipSim(_chip(work / name, verilog, "cell1")) as chip:
            for d in (0, 1):
                chip.set("d", d)
                assert chip.get("q") == 1 - d, name


def test_a_wire_that_nothing_drives_is_told(work):
    """Catches: such a wire gets one random value, the same in every run, so a test could pass by luck: always. What is drawn: wires of four bits
    of which some are driven and some are read. By hand: each wire with a bit read and not driven is named, and nothing else is."""
    from kicad_mcp.silicon.build import _verilate

    def told(wires):
        body = "".join(f" wire [3:0] w{i};\n" + "".join(f" assign w{i}[{b}] = d ^ {i % 2};\n" for b in sorted(driven)) for i, (driven, _) in enumerate(wires))
        read = " ^ ".join(["d", "rom[1][2]", *(f"w{i}[{b}]" for i, (_, used) in enumerate(wires) for b in sorted(used))])
        chip = _chip(work / "wires", "module t(input wire clk, input wire d, output reg q, output wire z);\n reg [3:0] rom [0:1];\n initial begin rom[0] = 5; rom[1] = 9; end\n"
                     f"{body} assign z = d ? 1'bz : 1'b0;\n always @(posedge clk) q <= {read};\nendmodule\n", "t", "WIRES")
        try:
            _verilate(load(chip), work / "cpp", False)
        except ValueError as e:
            return set(re.findall(r"%Warning-UNDRIVEN: t\.v:\d+:\d+: .*'(\w+)'", str(e))) or str(e)
        return set()

    def gen(rng):
        return [tuple(frozenset(b for b in range(4) if rng.random() < p) for p in (0.85, 0.4)) for _ in range(rng.randint(1, 3))]
    P.matches_reference(told, lambda wires: {f"w{i}" for i, (driven, used) in enumerate(wires) if used - driven}, gen, seeds=range(40))
    lucky = _chip(work / "lucky", "module t(input wire clk, input wire d, output reg q);\n wire u;\n always @(posedge clk) q <= d | ~u;\nendmodule\n", "t", "LUCKY")
    (lucky / C.TESTS).write_text("def test_follows(chip):\n    for v in (1, 1, 1):\n        chip.set('d', v); chip.run(1); assert chip.get('q') == v\n", encoding="utf-8")
    assert "not driven: 'u'" in _fails(lambda: C.check(lucky), ValueError)


def test_a_port_of_several_bits_is_as_many_pins(work):
    v = ("module bus1(input wire clk, input wire [3:0] in, input wire [12:4] high, output wire [3:0] out, output wire [12:4] top);\n"
         " assign out = in; assign top = high;\n wire unused = clk;\nendmodule\n")
    with ChipSim(_chip(work / "bus1", v, "bus1")) as chip:
        ins = [p for p in chip.built.pins if not p.output and p.name != "clk"]
        assert [p.name for p in ins] == [*[f"in[{i}]" for i in (3, 2, 1, 0)], *[f"high[{i}]" for i in range(12, 3, -1)]]

        def walk(name):
            chip.set(name, 1)
            high = [p.name for p in chip.built.pins if p.output and chip.get(p.name)]
            chip.set(name, 0)
            return high
        P.matches_reference(walk, lambda n: [n.replace("in[", "out[").replace("high[", "top[")], lambda rng: rng.choice(ins).name)


def test_the_verilog_ending_the_simulation_is_an_error(work):
    """Verilator's own answer is to end the process, which would be Renode."""
    v = "module stop1(input wire clk, input wire go);\n always @(posedge clk) if (go) %s;\nendmodule\n"
    for how, says in (("$stop", "stop1.v:2"), ("$finish", "$finish"), ("assert (1'b0)", "assertion")):
        with ChipSim(_chip(work / "stop1", v % how, "stop1")) as chip:
            chip.run(10)
            chip.set("go", 1)
            assert says in _fails(lambda: chip.run(1), ChipError)
            _fails(lambda: chip.run(1), ChipError)


def test_a_file_the_verilog_reads_is_found_beside_the_chip(work):
    """From wherever it runs: in Renode the working folder is Renode's. And a missing one is an error, not a memory of nothing."""
    v = ("module rom1(input wire clk, input wire sck, input wire mosi, output wire miso, input wire cs_n);\n reg [7:0] rom [0:0];\n"
         " initial $readmemh(\"rom.hex\", rom);\n reg [2:0] n;\n always @(posedge sck or posedge cs_n) if (cs_n) n <= 0; else n <= n + 1;\n"
         " assign miso = rom[0][7 - n];\n wire unused = clk ^ mosi;\nendmodule\n")
    folder = _chip(work / "rom ü", v, "rom1", spi_mode=0)
    (folder / "rom.hex").write_text("a7\n", encoding="utf-8")
    built = build(load(folder))
    (work / "b.repl").write_text('using "platforms/cpus/stm32f072.repl"\nU2: SPI.ROM1Chip @ spi1\n', encoding="utf-8")
    script = [f"include @{OR.write_model(built, work).as_posix()}", 'mach create "t"',
              f"machine LoadPlatformDescription @{(work / 'b.repl').as_posix()}", "sysbus.spi1.U2 CSN 0", "sysbus.spi1.U2 Transmit 0"]
    with ChipSim(built) as chip:
        assert chip.spi([0]) == b"\xa7"
    assert re.search(r"^0xA7\s*$", _renode(work, script), re.M)
    (folder / "rom.hex").unlink()
    assert "rom.hex" in _fails(lambda: ChipSim(built).spi([0]), ChipError)
    assert re.search(r"\[ERROR\].*the chip stopped: .*rom\.hex", _renode(work, script))


def test_a_register_without_a_reset_does_not_start_at_zero(work):
    """It would on a computer and not on silicon. 32 flip-flops at 0 by chance: 1 in 4 billion."""
    v = "module lazy(input wire clk, output reg [31:0] q);\n always @(posedge clk) q <= q;\nendmodule\n"
    folder = _chip(work / "lazy", v, "lazy")
    starts = []
    for _ in range(2):
        with ChipSim(folder) as chip:
            chip.run(3)
            starts.append([chip.get(f"q[{i}]") for i in range(32)])
    assert any(starts[0]) and starts[0] == starts[1], "random, and the same in each run"


def test_a_build_is_kept_and_made_anew_only_for_other_verilog(work):
    folder = _chip(work / "pass1", PASS1, "pass1")
    first = build(load(folder)).library
    made = first.stat().st_mtime_ns
    (folder / "pass1.v").write_text("// only a comment\n" + PASS1, encoding="utf-8")
    again = build(load(folder)).library
    (folder / "pass1.v").write_text(PASS1.replace("<= in", "<= !in"), encoding="utf-8")
    other = build(load(folder)).library
    assert other != first and first.stat().st_mtime_ns == made and again.is_file()
    with ChipSim(folder) as chip:
        chip.run(1)
        assert chip.get("out") == 1


def test_the_spi_clock_is_the_fastest_that_keeps_to_the_rate_asked():
    """SCK is high and low for a whole number of the chip's clocks: as few as keep it at or under spi.hz. Catches: a rate that
    does not divide evenly rounded to a clock faster than the chip was made for."""
    from dataclasses import replace
    chip = next(d for d in map(load, sorted(CHIPS.iterdir())) if d.spi)

    def check(c):
        clock, rate = c
        half = replace(chip, hz=clock, spi=replace(chip.spi, hz=rate)).spi_half
        assert half >= 1 and clock / (2 * half) <= rate, (c, half, clock / (2 * half))
        assert half == 1 or clock / (2 * (half - 1)) > rate, (c, half)
    P.for_all(lambda rng: (rng.choice([1_000_000, 12_000_000, 48_000_000, rng.randint(10_000, 10 ** 8)]),
                           rng.choice([1_000_000, 5_000_000, 7_000_000, rng.randint(1_000, 10 ** 8)])), check, seeds=range(200))


def test_every_spi_mode_in_python_and_in_renode(work):
    """The two drivers of the pins (sim.py, model.cs) against one chip that samples on SCK's own edges."""
    sent = [0x00, 0xFF, 0xA5, 0x01, 0x80, 0x3C]
    want = [0xC5, *sent[:-1]]
    lines, includes, reads = ['using "platforms/cpus/stm32f072.repl"', "mux: SPI.SPIMultiplexer @ spi1"], [], []
    for mode in range(4):
        built = build(load(_echo(work, mode)))
        with ChipSim(built) as chip:
            got = list(chip.spi(sent))
            assert got == want, f"mode {mode}: {got}"
        includes.append(f"include @{OR.write_model(built, work).as_posix()}")
        lines.append(f"U{mode}: SPI.{OR.class_name(f'ECHO{mode}')} @ mux {mode}")
        path = f"sysbus.spi1.mux.U{mode}"
        reads += [f"{path} CSN 0", *[f"{path} Transmit {b:#x}" for b in sent], f"{path} CSN 1"]
    (work / "b.repl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = _renode(work, [*includes, 'mach create "t"', f"machine LoadPlatformDescription @{(work / 'b.repl').as_posix()}", *reads])
    got = [int(x, 16) for x in re.findall(r"^0x([0-9A-F]{2})\s*$", out, re.M)]
    assert got == want * 4, out[-3000:]


# ----------------------------------------------------------------------------- in Renode, with firmware
def test_no_step_is_lost_and_the_chip_keeps_the_machines_time(work):
    """2000 steps made as fast as the core goes, half of them with SPI between. Catches a chip whose clock runs behind or ahead
    of the machine's time, and a processor that doesn't wait for SPI: 102 reads of 4 bytes at 8 us a byte take 3.3 ms."""
    model = OR.write_model(build(load(QDEC16)), work)
    elf = _elf(HERE / "firmware" / "qdec16_fast.c", work / "fast.elf")
    names = subprocess.run([shutil.which("arm-none-eabi-nm"), elf], capture_output=True, text=True, check=True).stdout
    at = int(re.search(r"^(\w+) \w result$", names, re.M)[1], 16)
    (work / "b.repl").write_text('using "platforms/cpus/stm32f072.repl"\nmux: SPI.SPIMultiplexer @ spi1\n    init:\n        SetActiveLow 0\n'
                                 "U2: SPI.QDEC16Chip @ mux 0\n    spiControl: 0x40013000\ngpioPortA:\n    4 -> mux@0 | U2@5\n"
                                 "gpioPortB:\n    0 -> U2@6\n    1 -> U2@7\n", encoding="utf-8")
    pins = [p.name for p in build(load(QDEC16)).pins]
    assert (pins[5], pins[6], pins[7]) == ("cs_n", "a", "b"), pins
    out = _renode(work, [f"include @{model.as_posix()}", 'mach create "t"', f"machine LoadPlatformDescription @{(work / 'b.repl').as_posix()}",
                         f"sysbus LoadELF @{Path(elf).as_posix()}", "logLevel 3", "logLevel 2 sysbus.spi1.mux.U2", 'emulation RunFor "0.0032"', f"sysbus ReadDoubleWord {at + 8:#x}",
                         "sysbus.spi1.mux.U2 Clocks", 'emulation RunFor "0.0012"', *[f"sysbus ReadDoubleWord {at + 4 * i:#x}" for i in range(3)],
                         'emulation RunFor "0.0956"', "sysbus.spi1.mux.U2 Clocks"])
    values = [int(x, 16) for x in re.findall(r"^0x([0-9A-F]+)\s*$", out, re.M)]
    assert values[:1] + values[2:5] == [0, 1000 | 1 << 16, 2000 | 1 << 16, 1], (values, out[-3000:])
    for clocks, seconds in ((values[1], 0.0032), (values[5], 0.1)):
        assert abs(clocks - seconds * 12e6) <= 2 * 16 * 6, f"{clocks} clocks of 12 MHz in {seconds} s"      # two bytes of SPI
    assert "[ERROR]" not in out and out.count("changed more than once within one of its clocks") == 1, out[-3000:]


# ----------------------------------------------------------------------------- on a schematic (KiCad)
STM32 = {"PA3": "13", "PA4": "14", "PA5": "15", "PA6": "16", "PA7": "17", "PB0": "18", "PB1": "19", "PA9": "30"}     # LQFP-48
SPI_PINS = {"PA4": "CS", "PA5": "SCK", "PA6": "MISO", "PA7": "MOSI", "PA3": "IRQ"}
FUNCTIONS = {"PA4": "GPIO_Output", "PA5": "SPI1_SCK", "PA6": "SPI1_MISO", "PA7": "SPI1_MOSI", "PA9": "USART1_TX"}


def _board(work: Path, name: str, chips: dict, nets: dict, pulled=(), pins_of=None) -> tuple[str, str]:
    """An STM32F072 with each chip of {ref: folder}, its symbol made from what check returns, or from pins_of(built); nets: {net: [pins]} besides the
    supply, those in pulled with 10k to +3V3. RST_N is on +3V3 unless in nets. A chip's other pins not in nets are left open. Returns the schematic and the firmware's pin file."""
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.lib.custom_parts import create_symbol
    from kicad_mcp.design.project import create_project
    d = work / name
    sch = create_project(str(d), name)["schematic"]
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072CBTx", 100, 100, ref="U1", value="STM32F072CBTx", footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    numbers, symbols = {"U1": STM32}, {}
    for i, (ref, folder) in enumerate(chips.items()):
        built = build(load(folder))
        pins, part = (pins_of or C.symbol_pins)(built), built.description.part
        if part not in symbols:
            symbols[part] = create_symbol(str(d), part, pins)["lib_id"]
        SC.add_symbol(sch, symbols[part], 190, 60 + 70 * i, ref=ref, value=part)
        numbers[ref] = {p["name"]: p["number"] for p in pins}
        for p in pins:
            if net := {"VDD": "+3V3", "GND": "GND"}.get(p["name"]):
                SC.connect_power(sch, f"{ref}.{p['number']}", net)
        if "RST_N" in numbers[ref] and not any(f"{ref}.RST_N" in ends for ends in nets.values()):
            SC.connect_power(sch, f"{ref}.{numbers[ref]['RST_N']}", "+3V3")
    for net, ends in nets.items():
        for end in ends:
            ref, pin = end.split(".")
            SC.label_pin(sch, f"{ref}.{numbers[ref][pin]}", net)
    for i, net in enumerate(pulled):
        SC.add_symbol(sch, "Device:R", 40 + 15 * i, 60, ref=f"R{i + 1}", value="10k", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, f"R{i + 1}.1", net)
        SC.connect_power(sch, f"R{i + 1}.2", "+3V3")
    pin_file = d / "pins.json"
    pin_file.write_text(json.dumps({"mcu": "STM32F072CBT6", "pins": {p: {"function": f} for p, f in FUNCTIONS.items()}}), encoding="utf-8")
    return sch, str(pin_file)


def _spi_nets(ref: str) -> dict:
    return {net: [f"U1.{pin}", f"{ref}.{ {'CS': 'CS_N', 'IRQ': 'IRQ_N'}.get(net, net)}"] for pin, net in SPI_PINS.items()}


def test_the_encoder_chip_on_a_board_with_its_firmware(work):
    """An encoder turned 8 steps up and 12 down: the firmware prints every position, told by the chip's interrupt."""
    from kicad_mcp.sim import firmware as F
    sch, pins = _board(work, "wheel", {"U2": QDEC16}, _spi_nets("U2"))
    source = QDEC16 / "firmware" / "main.c"
    positions = [*range(1, 9), *range(7, -5, -1)]
    turns = [{"at": 0.02 + 0.002 * i, "part": "U2", "set": dict(zip("AB", PHASES[p % 4]))} for i, p in enumerate(positions)]
    r = F.run_firmware(sch, _elf(source, work / "wheel.elf"), pins, seconds=0.08, inputs=turns, chips=str(QDEC16))
    assert r["uart"] == {"usart1": "id 81 ok\n" + "".join(f"position {p}\n" for p in positions)}, r
    assert r["errors"] == [], r["errors"]
    said = "\n".join(r["not_modelled"])
    assert "SPI clock rate" in said and "clock pin clk is joined to nothing" in said and "input a is joined to nothing" in said, said

    r = F.run_firmware(sch, _elf(source, work / "mode3.elf", "-DSPI_MODE=3u"), pins, seconds=0.01, chips=[str(QDEC16 / "chip.json")])
    assert any("SPI mode 3, the chip mode 0" in e for e in r["errors"]), r["errors"]

    # never compiled because it is there, only because it is named
    r = F.run_firmware(sch, str(work / "wheel.elf"), pins, seconds=0.01)
    assert "wrong" in r["uart"]["usart1"] and any(m.startswith("U2: no Renode model") for m in r["not_modelled"]), r


def test_a_chip_made_of_blocks_on_a_board_with_its_firmware(work):
    """PADIO1 through its own C header: the encoders turn two servos, a bouncing button puts one back, and the chip's clicks come in their order."""
    from kicad_mcp.sim import firmware as F
    sch, pins = _board(work, "padio", {"U2": PADIO1}, {net: [f"U1.{pin}", f"U2.{ {'CS': 'CS_N', 'IRQ': 'QUEUE_IRQ_N'}.get(net, net)}"] for pin, net in SPI_PINS.items()})
    elf = _elf(PADIO1 / "firmware" / "main.c", work / "padio.elf", link=PADIO1 / "firmware" / "link.ld")
    up = {**{f"BUTTONS{i}": 1 for i in range(8)}, "LEFT_A": 0, "LEFT_B": 0, "RIGHT_A": 0, "RIGHT_B": 0}
    inputs = [{"at": 0.001, "part": "U2", "set": up}]
    for side, first, places in (("LEFT", 0.13, range(1, 13)), ("RIGHT", 0.14, range(-1, -9, -1))):       # 3 clicks up, 2 down
        inputs += [{"at": first + 0.0005 * i, "part": "U2", "set": dict(zip((f"{side}_A", f"{side}_B"), PHASES[p % 4]))} for i, p in enumerate(places)]
    inputs += [{"at": 0.15 + 0.001 * i, "part": "U2", "set": {"BUTTONS0": i % 2, "BUTTONS5": 0}} for i in range(3)]
    r = F.run_firmware(sch, elf, pins, seconds=0.18, inputs=sorted(inputs, key=lambda i: i["at"]), chips=str(PADIO1))
    assert r["errors"] == [], r["errors"]
    assert r["uart"]["usart1"].splitlines() == [
        "padio1 ok", "servo 0 at 1500 us", "servo 1 at 1500 us", "servo 0 at 1540 us", "servo 0 at 1580 us", "servo 0 at 1620 us",
        "servo 1 at 1460 us", "servo 1 at 1420 us", "button 5", "button 0", "servo 0 at 1500 us"], r["uart"]


def test_a_wrong_spi_mode_is_told_or_said_to_be_uncompared(work, monkeypatch):
    """Catches: with a Renode that a script starts from another folder, as its .deb package has it, where the firmware's SPI mode stands
    wasn't found, and a wrong mode was neither an error nor among what wasn't checked."""
    from kicad_mcp.sim import firmware as F
    sch, pins = _board(work, "mode", {"U2": QDEC16}, _spi_nets("U2"))
    elf = _elf(QDEC16 / "firmware" / "main.c", work / "mode3.elf", "-DSPI_MODE=3u")

    def told() -> tuple:
        r = F.run_firmware(sch, elf, pins, seconds=0.01, chips=str(QDEC16))
        return any("SPI mode 3, the chip mode 0" in e for e in r["errors"]), any("SPI mode and bit order are not compared" in m for m in r["not_modelled"])
    if os.name != "nt":
        script = work / "bin" / "renode"
        script.parent.mkdir()
        script.write_text(f'#!/bin/sh\nexec "{F.renode_exe().resolve()}" "$@"\n', encoding="utf-8")
        script.chmod(0o755)
        monkeypatch.setenv(F.RENODE_ENV, str(script))
    assert told() == (True, False)

    def nowhere(*_):
        raise FileNotFoundError("Renode's platforms/cpus folder not found")
    monkeypatch.setattr(F, "renode_root", nowhere)
    assert told() == (False, True)
    monkeypatch.undo()
    # a kind of SPI that isn't read: the H7's
    lines, notes = OR.spi_control("stm32h753", "spi1")
    assert bool(lines) is False and "not compared" in notes[0], (lines, notes)
    assert OR.spi_control("stm32f072", "spi1") == (["    spiControl: 0x40013000"], [])     # RM0091, table 1: SPI1's first address


def test_wires_that_would_not_work_do_not_work_here(work):
    """Catches a chip simulated by what its pins are called and not by where the schematic takes them."""
    from kicad_mcp.sim import firmware as F
    nets = _spi_nets("U2")
    elf = _elf(QDEC16 / "firmware" / "main.c", work / "wheel.elf")
    sch, pins = _board(work, "crossed", {"U2": QDEC16}, {**nets, "MISO": ["U1.PA6", "U2.MOSI"], "MOSI": ["U1.PA7", "U2.MISO"]})
    why = _fails(lambda: F.run_firmware(sch, elf, pins, seconds=0.01, chips=str(QDEC16)), ValueError)
    assert "MOSI pin" in why and "on MISO" in why, why
    sch, pins = _board(work, "half", {"U2": QDEC16}, {**nets, "MISO": ["U1.PA6"]})
    r = F.run_firmware(sch, elf, pins, seconds=0.01, chips=str(QDEC16))
    assert "id 0 wrong" in r["uart"]["usart1"] and any("MISO pin is not on MISO" in m for m in r["not_modelled"]), r
    # a reset the board pulls up, on a pin the firmware leaves alone: Renode calls that pin 0
    sch, pins = _board(work, "pulled", {"U2": QDEC16}, {**nets, "RST": ["U1.PB0", "U2.RST_N"]}, pulled=["RST"])
    r = F.run_firmware(sch, elf, pins, seconds=0.01, chips=str(QDEC16))
    assert "id 81 ok" in r["uart"]["usart1"] and any("rst_n is held at 1" in m for m in r["not_modelled"]), r
    # the same rail holds RST_N itself and, over a resistor, CS: the firmware's CS pin must not move RST_N with it
    sch, pins = _board(work, "cspull", {"U2": QDEC16}, nets, pulled=["CS"])
    r = F.run_firmware(sch, elf, pins, seconds=0.01, chips=str(QDEC16))
    assert "id 81 ok" in r["uart"]["usart1"] and not any("rst_n" in m for m in r["not_modelled"]), r


def test_two_of_one_chip_on_one_bus(work):
    """Each its own registers, and a warning of the MISO both would drive."""
    from kicad_mcp.sim import firmware as F
    nets = {**_spi_nets("U2"), "SCK": ["U1.PA5", "U2.SCK", "U3.SCK"], "MOSI": ["U1.PA7", "U2.MOSI", "U3.MOSI"],
            "MISO": ["U1.PA6", "U2.MISO", "U3.MISO"], "CS2": ["U1.PB0", "U3.CS_N"]}
    sch, pins = _board(work, "two", {"U2": QDEC16, "U3": QDEC16}, nets)
    r = F.run_firmware(sch, _elf(QDEC16 / "firmware" / "main.c", work / "wheel.elf"), pins, seconds=0.03, chips=str(QDEC16),
                       inputs=[{"at": 0, "pin": "PB0", "level": 1}, {"at": 0.02, "part": "U3", "set": {"A": 1}}, {"at": 0.025, "part": "U2", "set": {"A": 1}}])
    assert r["errors"] == [] and r["uart"]["usart1"] == "id 81 ok\nposition 1\n", r
    assert r["inputs"][1]["uart"] == {"usart1": ""}, r["inputs"]
    assert sum("tri-state buffer" in m for m in r["not_modelled"]) == 2, r["not_modelled"]
    # the same chip, which lets go of MISO while the other is selected, with an A that works both ways
    shared = work / "shared"
    shutil.copytree(QDEC16, shared, ignore=shutil.ignore_patterns("waves", "layout", "fpga", "__pycache__"))
    v = (shared / "qdec16.v").read_text(encoding="utf-8")
    for old, new in (("output wire miso", "inout  wire miso"), ("assign miso = out[7]", "assign miso = cs_n ? 1'bz : out[7]"), ("input  wire a,", "inout  wire a,")):
        assert v.count(old) == 1
        v = v.replace(old, new)
    (shared / "qdec16.v").write_text(v, encoding="utf-8")
    sch, pins = _board(work, "both", {"U2": shared, "U3": shared}, {**nets, "TURN": ["U1.PB1", "U2.A"]})
    r = F.run_firmware(sch, str(work / "wheel.elf"), pins, seconds=0.03, chips=str(shared),
                       inputs=[{"at": 0, "pin": "PB0", "level": 1}, {"at": 0.025, "pin": "PB1", "level": 1}])
    assert r["errors"] == [] and r["uart"]["usart1"] == "id 81 ok\nposition 1\n", r
    assert not any("tri-state" in m for m in r["not_modelled"]) and any("inout a: the firmware's level reaches" in m for m in r["not_modelled"]), r["not_modelled"]


def test_a_second_chip_and_one_without_spi(work):
    """BTN8 and a chip of plain pins need nothing of boardman that is only for them."""
    from kicad_mcp.sim import firmware as F
    plain = _chip(work / "pass1", PASS1, "pass1")
    sch, pins = _board(work, "pad", {"U2": BTN8, "U3": plain}, {**_spi_nets("U2"), "TO": ["U1.PB0", "U3.IN"], "FROM": ["U1.PB1", "U3.OUT"]})
    up = {f"BTNN{i}": 1 for i in range(8)}
    pressed = [("00", {}), ("08", {"BTNN3": 0}), ("88", {"BTNN3": 0, "BTNN7": 0}), ("80", {"BTNN7": 0})]
    inputs = [{"at": 0.02 * i + 0.001, "part": "U2", "set": {**up, **down}} for i, (_, down) in enumerate(pressed)]
    r = F.run_firmware(sch, _elf(HERE / "firmware" / "btn8.c", work / "pad.elf"), pins, seconds=0.1, inputs=inputs, chips=[str(BTN8), str(plain)])
    assert r["errors"] == [], r["errors"]
    assert r["uart"]["usart1"].split() == ["010", *[hexes for hexes, down in pressed if down]], r["uart"]
    # a net called like a supply that the firmware drives is a signal all the same
    sch, pins = _board(work, "named", {"U2": BTN8, "U3": plain}, {**_spi_nets("U2"), "EN_PWR": ["U1.PB0", "U3.IN"], "FROM": ["U1.PB1", "U3.OUT"]})
    p = json.loads(Path(pins).read_text(encoding="utf-8"))
    p["pins"]["PB0"] = {"function": "GPIO_Output"}
    Path(pins).write_text(json.dumps(p), encoding="utf-8")
    r = F.run_firmware(sch, str(work / "pad.elf"), pins, seconds=0.01, chips=[str(BTN8), str(plain)])
    assert r["uart"]["usart1"].split()[0] == "010", r["uart"]


def test_a_chip_that_is_not_on_the_board_is_an_error(work):
    from kicad_mcp.sim import firmware as F
    sch, pins = _board(work, "bare", {"U2": QDEC16}, _spi_nets("U2"))
    why = _fails(lambda: F.export_renode(sch, str(work / "out"), pins, chips=[str(QDEC16), str(BTN8)]), ValueError)
    assert "btn8" in why and "qdec16" not in why.split("Parts left out")[0], why


def _served(work: Path, env: dict, calls: list) -> list:
    """What boardman's MCP server answers to (tool, arguments) calls over stdio: its list of tools, then each call's text."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def talk():
        server = StdioServerParameters(command=sys.executable, args=[str(HERE.parent / "server.py")], cwd=str(work), env={**os.environ, **env})
        async with stdio_client(server) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            out = [{t.name: t for t in (await s.list_tools()).tools}]
            for name, args in calls:
                a = await s.call_tool(name, args)
                out.append((a.isError, "".join(getattr(c, "text", "") for c in a.content)))
            return out
    return asyncio.run(talk())


def test_the_mcp_server_offers_it(work):
    """Through the server as a client sees it: a chip made, checked and simulated with firmware on a board."""
    sch, pins = _board(work, "wheel", {"U2": QDEC16}, _spi_nets("U2"))
    elf = _elf(QDEC16 / "firmware" / "main.c", work / "wheel.elf")
    tools, made, checked, broken, ran = _served(work, {}, [
        ("create", {"own_chip": {"directory": str(work), "part": "PADCHIP", "like": "btn8"}}),
        ("check", {"own_chip": {"path": str(work / "padchip")}}),
        ("check", {"own_chip": {"path": str(_chip(work / "bad", "module t(input wire clk);\n wire = ;\nendmodule\n", "t", "BAD1"))}}),
        ("run_firmware", {"schematic": sch, "elf": elf, "firmware": pins, "seconds": 0.01, "chips": [str(QDEC16)]})])
    assert "own_chip" in json.dumps(tools["create"].inputSchema) and "own_chip" in json.dumps(tools["check"].inputSchema)
    assert "layout" in tools["check"].description + json.dumps(tools["check"].inputSchema)
    assert "chips" in tools["run_firmware"].inputSchema["properties"]
    assert not made[0] and "chip.json" in made[1], made
    assert not checked[0] and json.loads(checked[1])["passed"] is True, checked
    assert broken[0] and "t.v:2:" in broken[1], broken
    assert not ran[0] and json.loads(ran[1])["uart"] == {"usart1": "id 81 ok\n"}, ran


def test_without_verilator_the_server_runs_and_says_what_to_install(work):
    (work / "empty").mkdir()
    tools, groups, r = _served(work, {"VERILATOR": str(work / "empty")}, [("tool_groups", {}), ("check", {"own_chip": {"path": str(BTN8)}})])
    assert "check" in tools and not groups[0], groups
    assert r[0] and "verilator" in r[1].lower() and "install.py" in r[1] and "verilator. " in r[1], r
    chip = str(shutil.copytree(BTN8, work / "btn8", ignore=shutil.ignore_patterns("waves", "layout")))
    r = _served(work, {"LIBRELANE": str(work / "empty")}, [("check", {"own_chip": {"path": chip, "stage": "layout"}})])[1]
    assert r[0] and "install.py" in r[1] and "WSL 2" in r[1], r


def test_a_new_chip_from_an_example_works_under_its_own_name(work):
    from kicad_mcp.silicon.own_chips import check_own_chip, create_own_chip
    r = create_own_chip(str(work), "MyPad8", like="btn8")
    assert sorted(r["files"]) == ["README.md", "chip.json", "mypad8.v", "test.py"], r
    assert not re.search("btn8", "".join((work / "mypad8" / f).read_text(encoding="utf-8") for f in r["files"]), re.I)
    c = check_own_chip(r["path"])
    assert c["part"] == "MYPAD8" and c["passed"] is True, c
    _fails(lambda: create_own_chip(str(work), "MyPad8", like="btn8"), FileExistsError)
    _fails(lambda: create_own_chip(str(work), "../x", like="btn8"), ValueError)


def test_a_reset_that_the_board_holds_is_held_in_the_simulation(work):
    """RST_N tied to ground keeps the chip in reset, tied to the supply it lets it go. Told the other way round, the chip ran where a real one stands still."""
    from kicad_mcp.silicon.renode import wire
    from kicad_mcp.sim.firmware import _Sch
    built = build(load(QDEC16))
    for net, held in (("GND", ["RSTN 0"]), ("+3V3", [])):
        sch, _ = _board(work, "held" + net.strip("+"), {"U2": QDEC16}, {**_spi_nets("U2"), net: ["U2.RST_N"]})
        lines = [line.strip() for line in wire(_Sch(sch, "U1"), "U2", built, None)["lines"]]
        assert [line for line in lines if line.startswith("RSTN")] == held, (net, lines)
