"""A chip of the user's own fitted to an FPGA: what is simulated is the bitstream, and a design the FPGA can't hold or run is told.

Everything here runs the real Yosys, nextpnr and IceStorm. The bitstream is the thing on trial: it does what the chip's Verilog does (random
inputs, both side by side), a changed bit in it is noticed, and real firmware talks to it on a board with KiCad's own symbol of the FPGA.

Needs Verilator, Yosys, nextpnr-ice40, IceStorm; the board also KiCad, Renode and arm-none-eabi-gcc.
"""
from __future__ import annotations

import json
import random
import re
import shutil
from pathlib import Path

import pytest
from test_own_chips import BTN8, ECHO, PHASES, PASS1, QDEC16, SPI_PINS, STM32, _chip, _elf, _fails, _served

import kicad_mcp  # noqa: F401
from kicad_mcp.silicon import check as C
from kicad_mcp.silicon import fpga as F
from kicad_mcp.silicon.build import build
from kicad_mcp.silicon.description import load
from kicad_mcp.silicon.sim import ChipSim

UP5K, HX4K, HX8K = "ICE40UP5K-SG48", "ICE40HX4K-TQ144", "ICE40HX8K-BG121"
SYMBOLS = {UP5K: "ICE40UP5K-SG48ITR", HX4K: "ICE40HX4K-TQ144", HX8K: "ICE40HX8K-BG121"}
TESTED = "def test_runs(chip):\n    chip.run(3)\n"
# a port of each shape, RAM, a table from a file, a register with a start value, one that is set in reset
MIXED = """module mixed(input wire clk, input wire rst_n, input wire we, input wire [5:2] a, input wire [3:0] d, input wire [0:0] one,
             output reg [7:4] q, output wire [3:0] r, output reg [5:0] p, output wire ones, output reg up);
    reg [3:0] m[0:255];
    reg [7:0] rom[0:511], row;
    reg [7:0] at;
    initial $readmemh("data/rom.hex", rom);
    initial at = 8'd3;
    always @(posedge clk) begin
        at <= at + 8'd1;
        if (we) m[{at[3:0], a}] <= d;
        q <= m[{at[3:0], a}];
        row <= rom[{at[0], at}];
        p <= {2'd0, a} * {2'd0, d};
    end
    always @(posedge clk or negedge rst_n) if (!rst_n) up <= 1'b1; else up <= one[0];
    assign r = row[7:4] ^ row[3:0];
    assign ones = one[0] ^ d[0];
endmodule
"""

# the four shapes of a RAM block, written and read all over by a counter of its own; one is read on the falling edge
RAMS = """module rams(input wire clk, input wire we, input wire [3:0] d, output wire [15:0] x);
    reg [15:0] a[0:255], qa; reg [7:0] b[0:511], qb; reg [3:0] c[0:1023], qc; reg [1:0] e[0:2047], qe;
    reg [15:0] s; integer i;
    initial begin
        s = 16'd1; qa = 0; qb = 0; qc = 0; qe = 0;
        for (i = 0; i < 256; i = i + 1) a[i] = 16'd40503 * i[15:0];
        for (i = 0; i < 512; i = i + 1) b[i] = 8'd91 * i[7:0] ^ {7'd0, i[8]};
        for (i = 0; i < 1024; i = i + 1) c[i] = 4'd5 * i[3:0] ^ i[9:6];
        for (i = 0; i < 2048; i = i + 1) e[i] = i[1:0] ^ i[10:9] ^ i[5:4];
    end
    wire [10:0] w = {s[2:0], s[15:8]}, r = s[13:3];
    always @(posedge clk) begin
        s <= {s[14:0], s[15] ^ s[13] ^ s[12] ^ s[10]};
        if (we) begin a[w[7:0]] <= {4{d}} ^ s; b[w[8:0]] <= {d, d} ^ s[7:0]; c[w[9:0]] <= d; e[w] <= d[1:0]; end
        qa <= a[r[7:0]]; qc <= c[r[9:0]]; qe <= e[r];
    end
    always @(negedge clk) qb <= b[r[8:0]];
    assign x = qa ^ {qb, qc, qe, qe};
endmodule
"""

# the pin's cell in the ways it can work: DDR, registered, inverted, plain and enabled outputs, plain, registered, DDR and held inputs
PADS = """module pads(input wire clk, input wire ce, input wire hold, input wire en, input wire a, input wire b, inout wire [2:0] from,
            output wire [4:0] out, inout wire [4:0] io, output wire [7:0] seen, output wire [2:0] late);
    pad #(6'b010000, 0) o0(out[0], clk, ce, hold, en, a, b, , );
    pad #(6'b010000, 1) o1(out[1], clk, ce, hold, en, a, b, , );
    pad #(6'b010100, 0) o2(out[2], clk, ce, hold, en, a, b, , );
    pad #(6'b011100, 0) o3(out[3], clk, ce, hold, en, a, b, , );
    pad #(6'b011000, 0) o4(out[4], clk, ce, hold, en, a, b, , );
    pad #(6'b101001, 0) t0(io[0], clk, ce, hold, en, a, b, seen[0], );
    pad #(6'b110101, 0) t1(io[1], clk, ce, hold, en, a, b, seen[1], );
    pad #(6'b110000, 0) t2(io[2], clk, ce, hold, en, a, b, seen[2], late[0]);
    pad #(6'b100101, 1) t3(io[3], clk, ce, hold, en, a, b, seen[3], );
    pad #(6'b000000, 0) i0(from[0], clk, ce, hold, en, a, b, seen[4], late[1]);
    pad #(6'b000000, 1) i1(from[1], clk, ce, hold, en, a, b, seen[5], late[2]);
    pad #(6'b000011, 0) i2(from[2], clk, ce, hold, en, a, b, seen[6], );
    assign io[4] = en && !a ? 1'b0 : 1'bz;
    assign seen[7] = io[4];
endmodule
module pad #(parameter [5:0] TYPE = 0, parameter [0:0] FALLING = 0)
            (inout wire p, input wire clk, input wire ce, input wire hold, input wire en, input wire a, input wire b, output wire in0, output wire in1);
    SB_IO #(.PIN_TYPE(TYPE), .NEG_TRIGGER(FALLING)) c(.PACKAGE_PIN(p), .LATCH_INPUT_VALUE(hold), .CLOCK_ENABLE(ce), .INPUT_CLK(clk),
        .OUTPUT_CLK(clk), .OUTPUT_ENABLE(en), .D_OUT_0(a), .D_OUT_1(b), .D_IN_0(in0), .D_IN_1(in1));
endmodule
"""


def _copy(example: Path, dest: Path, **more) -> Path:
    """An example chip in a folder of its own, with these fields of its chip.json changed."""
    shutil.copytree(example, dest, ignore=shutil.ignore_patterns("waves", "layout", "fpga", "__pycache__"))
    f = dest / "chip.json"
    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **more}), encoding="utf-8")
    return dest


def _fit(chip: Path, tests: str | None = None) -> dict:
    if tests:
        (chip / C.TESTS).write_text(tests, encoding="utf-8")
    return C.check(chip, "fpga")


def _alike(chip: Path, clocks: int = 1500, before=lambda *_: None) -> None:
    """The chip as written and as read back from its bitstream give the same outputs for the same random inputs."""
    with ChipSim(chip) as wanted, ChipSim(chip / F.FOLDER) as got:
        special = {wanted.description.clock, wanted.description.reset}
        ins = [p.name for p in wanted.built.pins if not p.output and p.name not in special]
        outs = [p.name for p in wanted.built.pins if p.output]
        assert [p.name for p in got.built.pins] == [p.name for p in wanted.built.pins]
        before(wanted, got)
        rng = random.Random(1)
        for i in range(clocks):
            pin, level = rng.choice(ins), rng.getrandbits(1)
            for c in (wanted, got):
                c.set(pin, level)
                c.run(1)
            assert [wanted.get(o) for o in outs] == [got.get(o) for o in outs], (i, pin, outs)


@pytest.mark.parametrize("example, device", [(QDEC16, UP5K), (BTN8, UP5K), (QDEC16, HX4K), (QDEC16, HX8K)])
def test_the_examples_fit_and_their_bitstreams_pass_their_tests(work, example, device):
    chip = _copy(example, work / "my chip", fpga={"device": device})
    r = _fit(chip)
    f = r["fpga"]
    assert r["passed"] is True and f["passed"] is True and f["checks_passed"] == [F.FITS, F.SPEED, F.TESTS], r
    assert f["clocks"]["clk"]["reaches_mhz"] > 2 * f["clocks"]["clk"]["needs_mhz"] == 2 * load(chip).hz / 1e6 and f["device"] == device and f["pins_from_chip_json"] == [], f
    assert re.fullmatch(r"\d+ of \d+", f["used"]["logic cells"]) and "notes" not in f, f
    assert sorted(f["pins"]) == sorted(p.name for p in build(load(chip)).pins) and len(set(f["pins"].values())) == len(f["pins"]), f
    assert all(Path(p).is_file() for p in f["files"].values()) and set(f["files"]) == {"bitstream", "chip", "verilog", "timing", "log"}, f
    assert Path(f["files"]["bitstream"]).read_bytes()[:4] == b"\xff\x00\x00\xff"      # how an iCE40's file begins
    _alike(chip)


def test_ram_tables_and_every_shape_of_port_survive(work):
    chip = _chip(work / "mixed", MIXED, "mixed", "MIXED1", reset={"pin": "rst_n", "active": "low"})
    (chip / "data").mkdir()
    (chip / "data" / "rom.hex").write_text("\n".join(f"{(i * 91 + 3) % 256:02x}" for i in range(512)) + "\n", encoding="utf-8")
    f = _fit(chip, TESTED)["fpga"]
    assert f["passed"] is True and f["used"]["RAM blocks"].split()[0] == "2" and "read as 0" in f["notes"][0], f

    def fill(*chips):               # real RAM starts with anything: written before it is read
        for c in chips:
            c.set("we", 1)
            for a in range(16):
                for i in range(4):
                    c.set(f"a[{i + 2}]", a >> i & 1)
                c.run(16)           # the other half of the address counts by itself
    _alike(chip, before=fill)
    chip = _chip(work / "rams", RAMS, "rams", "RAMS1")
    f = _fit(chip, TESTED)["fpga"]
    assert f["passed"] is True and f["used"]["RAM blocks"].split()[0] == "4", f
    text = Path(f["files"]["log"]).read_text(encoding="utf-8")
    assert {f".READ_MODE({m})" for m in range(4)} <= set(re.findall(r"\.READ_MODE\(\d\)", text)) and "SB_RAM40_4KNR" in text
    _alike(chip, 6000)


def test_the_cells_of_the_pins_survive(work):
    """Every way a pin's own cell can work, at both levels of the clock, and what the board puts on a pin that the chip lets go."""
    chip = _chip(work / "pads", PADS, "pads", "PADS1", fpga={"device": HX8K, "pins": {"out[1]": "L1", "io[3]": "K1", "from[1]": "J2"}})
    f = _fit(chip, TESTED)["fpga"]
    assert f["checks_passed"] == [F.FITS, F.TESTS] and f["checks_failed"] == [], f
    with ChipSim(chip) as wanted, ChipSim(chip / F.FOLDER) as got:
        names = [p.name for p in wanted.built.pins]
        ins, shared = [p.name for p in wanted.built.pins if not p.output and p.name != "clk"], [p.name for p in wanted.built.pins if p.inout]
        assert [p.name for p in got.built.pins] == names and len(shared) == 8
        for c in (wanted, got):
            c.set("ce", 1)
            c.run(2)                    # these registers have no start value
        rng, driven = random.Random(1), 0
        for i in range(1500):
            pin, value = rng.choice(ins), rng.getrandbits(1)
            for change in ((pin, value), ("clk", 1), ("clk", 0)):
                for c in (wanted, got):
                    c.set(*change)
                assert [wanted.get(n) for n in names] == [got.get(n) for n in names], (i, change)
            drives = [wanted.drives(n) for n in shared]
            assert drives == [got.drives(n) for n in shared], (i, pin)
            driven += any(drives)
        assert 300 < driven < 1200


def test_what_is_simulated_is_the_bitstream(work, monkeypatch):
    """A logic cell emptied before the bitstream is written: the chip's tests see it, and there is nothing to load."""
    chip, step, found = _copy(QDEC16, work / "qdec16"), F._step, 0
    by_tests = 0
    for nth in range(6):
        def changed(cmd, cwd, log, refuses=False, nth=nth):
            if Path(cmd[0]).stem == "icepack" and cmd[1] != "-u":
                lines = Path(cmd[1]).read_text(encoding="utf-8").splitlines()
                # a cell is two lines of its tile, their columns 36 to 45
                cells = [i + 1 + 2 * k for i, ln in enumerate(lines) if ln.startswith(".logic_tile") for k in range(8)
                         if "1" in lines[i + 1 + 2 * k][36:46] + lines[i + 2 + 2 * k][36:46]]
                for row in range(cells[nth * len(cells) // 6], cells[nth * len(cells) // 6] + 2):
                    lines[row] = lines[row][:36] + "0" * 10 + lines[row][46:]
                Path(cmd[1]).write_text("\n".join(lines) + "\n", encoding="utf-8")
            return step(cmd, cwd, log, refuses)
        monkeypatch.setattr(F, "_step", changed)
        r = _fit(chip)
        if r["passed"] is False:
            failed = r["fpga"]["checks_failed"][0]          # an emptied cell can also leave a wire with nothing on it, or a loop
            assert failed.get("tests_failed") or "Warning" in failed["why"], r
            by_tests += "tests_failed" in failed
            assert "bitstream" not in r["fpga"]["files"] and not list((chip / F.FOLDER).glob("*.bin")), r
            found += 1
    assert found >= 4 and by_tests >= 2, f"only {found} of 6 emptied cells were noticed"


# ----------------------------------------------------------------------------- designs that can't be
def _why(work: Path, name: str, verilog: str, **more) -> str:
    chip = _chip(work / name, verilog, name, name.upper() + "1", **more)
    r = _fit(chip, TESTED)
    f = r["fpga"]
    assert not [p for p in (chip / F.FOLDER).glob("*") if p.name.endswith((".bin", "chip.json"))], r
    assert r["passed"] is False and f["passed"] is False and "bitstream" not in f.get("files", {}) and F.SPEED not in f["checks_passed"], r
    assert [c["check"] for c in f["checks_failed"]] == [F.FITS], f
    return f["checks_failed"][0]["why"]


def test_a_design_that_does_not_fit_says_what_it_needs(work):
    why = _why(work, "big", "module big(input wire clk, input wire d, output wire q);\n reg [7000:0] s;\n"
                              " always @(posedge clk) s <= {s[6999:0], d ^ s[7000]};\n assign q = s[7000];\nendmodule\n")
    assert re.fullmatch(rf"it needs 7\d\d\d logic cells of 5280 that {UP5K} has", why), why
    why = _why(work, "wide", "module wide(input wire clk, input wire [39:0] d, output reg q);\n always @(posedge clk) q <= ^d;\nendmodule\n")
    assert "42 pins" in why and "32 free" in why, why


def test_a_register_the_family_does_not_have_is_named(work):
    why = _why(work, "both", "module both(input wire clk, input wire s, input wire r, input wire d, output reg q);\n"
                             " always @(posedge clk or posedge s or posedge r) if (r) q <= 0; else if (s) q <= 1; else q <= d;\nendmodule\n")
    assert "async set and reset are not supported" in why, why
    why = _why(work, "halt", "module halt(input wire clk, input wire d, output reg q);\n always @(posedge clk) begin q <= d; if (q && d) $stop; end\nendmodule\n")
    assert "`ifndef SYNTHESIS" in why, why
    own = ("module osc(input wire clk, output reg q);\n wire c;\n`ifdef VERILATOR\n assign c = clk;\n`else\n"
           " SB_HFOSC u (.CLKHFPU(1'b1), .CLKHFEN(1'b1), .CLKHF(c));\n`endif\n always @(posedge c) q <= !q;\nendmodule\n")
    assert "SB_HFOSC" in (why := _why(work, "osc", own)) and "read back" in why, why
    pulled = PADS.replace(".PIN_TYPE(TYPE)", ".PIN_TYPE(TYPE), .PULLUP(1'b1)")
    assert "pull-up" in (why := _why(work, "pads", pulled, fpga={"device": HX8K})) and "read back" in why, why


def test_names_of_every_sort_are_kept(work):
    """Ports and clocks called what boardman's own wires are, SystemVerilog in a .v file, an included file, a folder of the user's called fpga."""
    v = ("`include \"width.inc\"\nmodule names(input wire clk, input logic [`W-1:0] chip, input wire p1, input wire p0, output logic p7, output wire top);\n"
         " reg g$a, g$b, x, y;\n always @(posedge clk) begin g$a <= !g$a; g$b <= p0 ^ g$b; end\n"
         " always @(posedge g$a) begin x <= p1 ^ y; y <= x ^ (^chip); end\n always @(posedge g$b) p7 <= !p7 ^ p1;\n assign top = x ^ y;\n"
         " always @(posedge clk) begin assert (`W == 5); if (x && !x) $display(\"never\"); end\n"
         "`ifndef SYNTHESIS\n always @(posedge clk) assert (`W == 5) else $stop;\n`endif\nendmodule\n")
    chip = _chip(work / "names", v, "names", "NAMES1")
    mine = {chip / F.FOLDER / n: n for n in ("names.v", "pins.pcf", "names.bin")}
    (chip / F.FOLDER).mkdir()
    for path, text in {chip / "width.inc": "`define W 5\n", **mine}.items():
        path.write_text(text, encoding="utf-8")
    f = _fit(chip, TESTED)["fpga"]
    assert f["checks_failed"] == [] and F.TESTS in f["checks_passed"] and "clk" in f["clocks"], f
    assert len(f["clocks"]) == 3 or "NAMES" in f["why"], f          # one entry each, none lost under another's name
    assert all(p.read_text(encoding="utf-8") == text for p, text in mine.items()), "a file of the user's was changed or deleted"
    (chip / F.FOLDER / "chip.json").write_text("{}", encoding="utf-8")
    assert "move it" in _fails(lambda: _fit(chip), FileExistsError)


def test_a_speed_is_not_rounded_up_nor_beyond_the_clock_line():
    built = build(load(QDEC16))
    def slow(reaches, needs, limit=185):
        return F._speed({"fmax": {"p0$SB_IO_IN_$glb_clk": {"achieved": reaches}}}, built, {"clk": needs}, limit, ({"clk"}, 0))
    assert slow(59.0947, 59.1) == ({"clk": {"needs_mhz": 59.1, "reaches_mhz": 59.09}}, ["clk"], None)
    assert slow(59.1, 59.1)[1] == [] and slow(228.1, 200)[:2] == ({"clk": {"needs_mhz": 200, "reaches_mhz": 185}}, ["clk"])
    two = {"fmax": {"p0_$glb_clk": {"achieved": 30}, "p0$SB_IO_IN_$glb_clk": {"achieved": 200}}}
    assert len(F._speed(two, built, {"clk": 40}, 185, ({"clk"}, 1))[0]) == 2 and F._speed(two, built, {"clk": 40}, 185, ({"clk"}, 1))[1], "one hid the other"


def test_the_hx4k_is_as_large_as_it_is_sold():
    line = "Info: ICESTORM_LC: {}/ 7680 65%\nInfo: ICESTORM_RAM: {}/ 32 6%\n"
    assert F._use(line.format(3520, 20), HX4K) == {"logic cells": "3520 of 3520", "RAM blocks": "20 of 20"}
    assert "5001 logic cells of 3520 and 21 RAM blocks of 20" in _fails(lambda: F._use(line.format(5001, 21), HX4K), F.Refused)


def test_a_clock_that_is_too_fast_fails(work):
    r = _fit(_copy(QDEC16, work / "fast", clock={"pin": "clk", "hz": 100_000_000}))["fpga"]
    assert r["passed"] is False and {"check": F.SPEED, "too_fast_for_it": ["clk"]} in r["checks_failed"] and "chip" not in r["files"], r
    assert r["clocks"]["clk"]["needs_mhz"] == 100 > r["clocks"]["clk"]["reaches_mhz"] > 20 and F.TESTS in r["checks_passed"] and "bitstream" not in r["files"], r


def test_what_the_timing_cannot_say_is_not_passed(work):
    """Two clocks: nothing says when one comes after the other. And a design with no path between registers has no speed."""
    v = ("module two(input wire clk, input wire sck, input wire mosi, output wire miso, input wire cs_n);\n reg a, b, c;\n"
         " always @(posedge sck) begin a <= mosi; c <= !c ^ a; end\n always @(posedge clk) b <= a ^ cs_n ^ b;\n assign miso = b ^ c;\nendmodule\n")
    f = _fit(_chip(work / "two", v, "two", "TWO1", 0), TESTED)["fpga"]
    assert f["passed"] is None and "clk and sck" in f["why"] and F.SPEED not in f["checks_passed"], f
    f = _fit(_chip(work / "pass1", PASS1, "pass1"), TESTED)["fpga"]
    assert f["passed"] is None and "on clk, so no speed was measured" in f["why"], f
    # the chip's clock has no such path and another one has: too fast for any register, or not measured, and never passed over
    one = ("module one(input wire clk, input wire sck, input wire mosi, output wire miso, input wire cs_n);\n reg a; reg [3:0] n;\n"
           " always @(posedge clk) a <= mosi;\n always @(posedge sck) n <= n + 4'd1;\n assign miso = a ^ n[3] ^ cs_n;\nendmodule\n")
    f = _fit(_chip(work / "one", one, "one", "ONE1", 0), TESTED)["fpga"]
    assert f["passed"] is None and "on clk, so no speed" in f["why"], f
    f = _fit(_chip(work / "one", one, "one", "ONE1", 0, hz=900_000_000), TESTED)["fpga"]
    assert f["passed"] is False and f["checks_failed"][0]["too_fast_for_it"] == ["clk"] and f["clocks"]["clk"]["reaches_mhz"] == 185, f
    # a clock made inside that is called like the package's second pin
    v = ("module inner(input wire clk, input wire sck, input wire mosi, output wire miso, input wire cs_n);\n reg p1; reg [23:0] n, m;\n"
         " always @(posedge clk) p1 <= !p1;\n always @(posedge p1) begin n <= n * 24'd77 + {23'd0, mosi}; m <= m ^ n; end\n"
         " assign miso = ^m ^ sck ^ cs_n;\nendmodule\n")
    f = _fit(_chip(work / "inner", v, "inner", "INNER1", 0, hz=100_000_000), TESTED)["fpga"]
    assert f["passed"] is False and "sck" not in f["clocks"] and f["clocks"]["p1"]["needs_mhz"] == 100, f
    f = _fit(_chip(work / "echo", ECHO, "echo", "ECHO0", 0), TESTED)["fpga"]
    assert f["passed"] is True and list(f["clocks"]) == ["sck"] and f["clocks"]["sck"]["needs_mhz"] == 0.1, f      # no clk in it at all


def test_a_pin_that_works_on_both_edges_has_half_a_clock(work):
    v = ("module edge1(input wire clk, input wire d, output wire q);\n reg [15:0] n, m;\n always @(posedge clk) begin n <= {n[14:0], d}; m <= m ^ n; end\n"
         " pad #(6'b010000, 0) o(q, clk, 1'b1, 1'b0, 1'b1, ^n, ^(m + n), , );\nendmodule\n" + PADS.partition("endmodule\n")[2])
    f = _fit(_chip(work / "edge1", v, "edge1", hz=25_000_000, fpga={"device": HX8K}), TESTED)["fpga"]
    paths = json.loads(Path(f["files"]["timing"]).read_text(encoding="utf-8"))["critical_paths"]
    ns, = [sum(s["delay"] for s in p["path"]) for p in paths if p["from"].startswith("posedge") and p["to"].startswith("negedge")]
    assert f["passed"] is True and 450 < f["clocks"]["clk"]["reaches_mhz"] * ns <= 500.5, f


def test_an_earlier_fit_never_stands_beside_other_verilog(work):
    from kicad_mcp.silicon.renode import load_chips
    chip = _copy(BTN8, work / "btn8")
    fitted = _fit(chip)["fpga"]["files"]["chip"]
    assert list(load_chips(fitted)) == ["BTN8"]
    source = chip / "btn8.v"
    source.write_text('`include "more.inc"\n' + source.read_text(encoding="utf-8"), encoding="utf-8")
    (chip / "more.inc").write_text("// first\n", encoding="utf-8")
    fitted = _fit(chip)["fpga"]["files"]["chip"]
    (chip / "README.md").write_text("other words", encoding="utf-8")
    assert list(load_chips(fitted)) == ["BTN8"]
    (chip / "more.inc").write_text("// second\n", encoding="utf-8")
    assert "earlier" in _fails(lambda: load_chips(fitted), ValueError), "a file it includes was changed"
    fitted = _fit(chip)["fpga"]["files"]["chip"]
    # a table whose name is put together, and a text that is no file's name
    (chip / "data").mkdir()
    (chip / "data" / "t.hex").write_text("1\n2\n", encoding="utf-8")
    table = ('    reg [7:0] t[0:1];\n    initial begin $readmemh({"data/", "t.hex"}, t); $display("' + "\u00fc" * 200 + '"); end\n'
             "    wire more = ^t[pressed[0]];\n    wire unused")
    source.write_text(source.read_text(encoding="utf-8").replace("    wire unused", table).replace("&{1'b0, mosi}", "&{1'b0, mosi, more}"), encoding="utf-8")
    fitted = _fit(chip)["fpga"]["files"]["chip"]
    assert list(load_chips(fitted)) == ["BTN8"]
    (chip / "data" / "t.hex").write_text("1\n3\n", encoding="utf-8")
    assert "earlier" in _fails(lambda: load_chips(fitted), ValueError), "a table it reads was changed"
    fitted = _fit(chip)["fpga"]["files"]["chip"]
    source.write_text(source.read_text(encoding="utf-8").replace("16'd5000", "16'd4000"), encoding="utf-8")
    assert "earlier" in _fails(lambda: load_chips(fitted), ValueError)
    (chip / C.TESTS).write_text("def test_no(chip):\n    assert False\n", encoding="utf-8")
    r = _fit(chip)
    assert r["passed"] is False and "its own tests fail" in r["fpga"]["why"] and not Path(fitted).exists(), r


# ----------------------------------------------------------------------------- pins
def test_pins_are_where_the_chip_json_puts_them_and_the_rest_stay_put(work):
    def placed(**fpga):
        return F.place(build(load(_copy(QDEC16, Path(work / str(random.random())), fpga=fpga))))
    pins, given = placed()
    assert pins["clk"] == F.DEVICES[UP5K].clock and given == [] and placed()[0] == pins
    pins, given = placed(pins={"A": 35, "irq_n": 39})
    assert pins["a"] == 35 and pins["irq_n"] == 39 and given == ["a", "irq_n"] and len(set(pins.values())) == 9, pins
    for wrong, says in (({"pins": {"a": 5}}, "pin 5"), ({"pins": {"a": 9, "b": 9}}, "twice"), ({"pins": {"nowhere": 9}}, "no pin"),
                        ({"pins": {"a": "9"}}, "numbers"), ({"device": "XC7A35T"}, HX4K), ({"speed": 1}, "unknown speed")):
        assert says in _fails(lambda: placed(**wrong), ValueError), wrong
    pins, given = placed(device=HX8K, pins={"A": "K9", "clk": "E10"})
    assert pins["a"] == "K9" and pins["clk"] == "E10" and list(pins.values())[1:4] == ["A1", "A2", "A3"] and given == ["clk", "a"], pins
    assert placed(device=HX8K)[0]["clk"] == F.DEVICES[HX8K].clock
    for wrong, says in (({"device": HX8K, "pins": {"a": "C5"}}, "pin C5"), ({"device": HX8K, "pins": {"a": 9}}, "pin 9"), ({"pins": {"a": "K9"}}, "pin K9"),
                        ({"device": HX8K, "pins": {"a": "K9", "b": "K9"}}, "twice"), ({"device": HX8K, "pins": {"a": "k9"}}, "ball names")):
        assert says in _fails(lambda: placed(**wrong), ValueError), wrong
    f = _fit(_copy(QDEC16, work / "led", fpga={"pins": {"irq_n": 39, "sck": 15}}))["fpga"]
    assert f["passed"] is True and [n.split(" (")[0] for n in f["notes"]] == ["pin 15", "pin 39"] and "open drain" in f["notes"][1], f


def test_the_pin_tables_are_kicads(work):
    """Every pin boardman may choose is one a design can use, by the names in KiCad's symbols, and none has another job."""
    from kicad_mcp.sch_units_buses import list_symbol_units
    for name, dev in F.DEVICES.items():
        pins = {int(p["number"]) if p["number"].isdigit() else p["number"]: p for u in list_symbol_units(lib_id=f"FPGA_Lattice:{SYMBOLS[name]}")["units"] for p in u["pins"]}
        assert len(set(dev.free)) == len(dev.free) and not set(dev.free) & set(dev.other)
        usable = {n for n, p in pins.items() if p["name"].startswith(("IO", "RGB"))}
        assert usable == {*dev.free, *dev.other}, (name, usable ^ {*dev.free, *dev.other})
        busy = {n for n in usable if re.search(r"SPI|SDO|SDI|SCK|_SS|CBSEL|RGB", pins[n]["name"])}
        assert busy == set(dev.other), (name, busy ^ set(dev.other))
        assert re.search(r"_G\d|GBIN", pins[dev.clock]["name"]), pins[dev.clock]


# ----------------------------------------------------------------------------- on a board, with firmware
def _board(work: Path, nets: dict, device: str, units=None) -> tuple[str, str]:
    """An STM32F072 and KiCad's own FPGA; nets: {net: [U1's pin name, U2's pin number]}."""
    from kicad_mcp import schematic as SC
    from kicad_mcp.project import create_project
    from kicad_mcp.sch_units_buses import list_symbol_units
    sch = create_project(str(work / "board"), "board")["schematic"]
    SC.add_symbol(sch, "MCU_ST_STM32F0:STM32F072CBTx", 60, 100, ref="U1", value="STM32F072CBTx", footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    lib = f"FPGA_Lattice:{SYMBOLS[device]}"
    for i, u in enumerate(list_symbol_units(lib_id=lib)["units"]):
        if units is None or u["unit"] in units:
            SC.add_symbol(sch, lib, 160 + 70 * (i % 2), 50 + 70 * (i // 2), ref="U2", unit=u["unit"])
    for net, (mcu, number) in nets.items():
        SC.label_pin(sch, f"U1.{STM32[mcu]}", net)
        SC.label_pin(sch, f"U2.{number}", net)
    pins = work / "board" / "pins.json"
    functions = {"PA4": "GPIO_Output", "PA5": "SPI1_SCK", "PA6": "SPI1_MISO", "PA7": "SPI1_MOSI", "PA9": "USART1_TX", "PB0": "GPIO_Output"}
    pins.write_text(json.dumps({"mcu": "STM32F072CBT6", "pins": {p: {"function": f} for p, f in functions.items()}}), encoding="utf-8")
    return sch, str(pins)


@pytest.mark.parametrize("device, free, name, ms", [(UP5K, 48, "IOB_4a", 140), (HX8K, "L7", "IOB_94", 230)])
def test_firmware_runs_against_the_bitstream_on_a_board_with_the_fpga(work, device, free, name, ms):
    """The encoder firmware on an STM32F072, wired to KiCad's FPGA at the pins the fit gave: it prints every position the encoder is
    turned to, and the wheel is read from the bitstream, not from the Verilog it was made of."""
    from kicad_mcp import firmware as FW
    chip = _copy(QDEC16, work / "qdec16", fpga={"device": device})
    f = _fit(chip)["fpga"]
    at = {"CS": "cs_n", "SCK": "sck", "MISO": "miso", "MOSI": "mosi", "IRQ": "irq_n"}
    nets = {net: [mcu, f["pins"][at[net]]] for mcu, net in SPI_PINS.items()}
    sch, pins = _board(work, {**nets, "OTHER": ["PB0", free]}, device)
    positions = [*range(1, 9), *range(7, -5, -1)]
    inputs = [{"at": 0, "part": "U2", "set": {"RSTN": 1}},
              *[{"at": 0.02 + 0.002 * i, "part": "U2", "set": dict(zip("AB", PHASES[p % 4]))} for i, p in enumerate(positions)]]
    elf = _elf(QDEC16 / "firmware" / "main.c", work / "wheel.elf")
    r = FW.run_firmware(sch, elf, pins, seconds=0.08, inputs=inputs, chips=f["files"]["chip"])
    assert r["uart"] == {"usart1": "id 81 ok\n" + "".join(f"position {p}\n" for p in positions)} and r["errors"] == [], r
    said = "\n".join(r["not_modelled"])
    assert f"{ms} ms" in said and "simulated with the bitstream in it" in said and f"the design has nothing on {name} ({free})" in said, said
    model = next((work / "board" / "renode").glob("*Chip.cs")).read_text(encoding="utf-8")
    assert str(build(load(f["files"]["chip"])).library) in model.replace('""', '"') and build(load(chip)).library != build(load(f["files"]["chip"])).library

    # the same design with two pins swapped on the board is not simulated as if they were right
    (work / "swap").mkdir()
    sch, pins = _board(work / "swap", {**nets, "MISO": nets["MOSI"][:0] + ["PA6", nets["MOSI"][1]], "MOSI": ["PA7", nets["MISO"][1]]}, device)
    assert "MOSI pin" in _fails(lambda: FW.run_firmware(sch, elf, pins, seconds=0.01, chips=f["files"]["chip"]), ValueError)
    (work / "part").mkdir()
    sch, pins = _board(work / "part", {}, device, units=[1])
    assert "every unit" in _fails(lambda: FW.run_firmware(sch, elf, pins, seconds=0.01, chips=f["files"]["chip"]), ValueError)


def test_the_mcp_server_offers_it_and_says_what_to_install(work):
    chip = str(_copy(BTN8, work / "btn8"))
    call = ("check", {"own_chip": {"path": chip, "stage": "fpga"}})
    tools, answer = _served(work, {}, [call])
    assert "fpga" in tools["check"].description + json.dumps(tools["check"].inputSchema)
    r = json.loads(answer[1])
    assert not answer[0] and r["passed"] is True and r["fpga"]["used"], answer
    (work / "empty").mkdir()
    tools, groups, answer = _served(work, {F.TOOLS_ENV: str(work / "empty")}, [("tool_groups", {}), call])
    assert "check" in tools and not groups[0], groups
    assert answer[0] and "apt install yosys nextpnr-ice40 fpga-icestorm" in answer[1] and "pacman" in answer[1], answer
    answer = _served(work, {F.TOOLS_ENV: str(work / "gone")}, [call])[1]
    assert answer[0] and "no such folder" in answer[1], answer


def test_two_fpgas_with_different_designs_are_told_apart_by_their_value(work):
    from kicad_mcp.renode_parts import match_table
    from kicad_mcp.silicon.renode import load_chips
    pins = {"clk": 35}
    own = load_chips([_copy(e, work / e.name, fpga={"pins": pins}) for e in (QDEC16, BTN8)])
    symbol = f"FPGA_Lattice:{SYMBOLS[UP5K]}"
    for part in ("QDEC16", "BTN8"):
        assert match_table({"value": part, "lib": symbol}, own)[0]["chip"].description.part == part
    assert match_table({"value": SYMBOLS[UP5K], "lib": symbol}, own)[0] is None
    one = {"QDEC16": own["QDEC16"]}
    for name in ("ICE40UP5K-SG48", "ICE40UP5K-SG48I", "ICE40UP5K-SG48ITR", "ICE40UP5K-SG48ITR50"):
        assert match_table({"value": name, "lib": symbol}, one)[0] is own["QDEC16"], name
