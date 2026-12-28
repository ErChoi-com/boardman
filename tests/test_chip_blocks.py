"""A chip made from what it must do: the ready blocks, the joining of them, and what says that a chip's tests are worth something.

Three things here would be worse wrong than missing: tests that notice nothing and pass all the same, a planted fault that is left out
of the count though a pin shows it, and gates that are called equal to the Verilog and are not.

Needs Verilator, a C++ compiler and Yosys."""
from __future__ import annotations

import concurrent.futures
import json
import random
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.silicon import blocks as B, check as C, planted as P
from kicad_mcp.silicon.build import build
from kicad_mcp.silicon.description import load
from kicad_mcp.silicon.own_chips import create_own_chip
from kicad_mcp.silicon.same import same
from kicad_mcp.silicon.sim import ChipSim

CHIPS = Path(__file__).resolve().parents[1] / "examples" / "chips"
MUST = {"R1": "The lamp has the level that is written to it.", "R2": "A press of a button is told as an event."}
PARTS = {"keys": {"use": "inputs", "N": 3, "MS": 2}, "lamp": {"use": "pwm", "N": 2}, "queue": {"use": "events", "DEPTH": 4}}
R1 = '''def test_r1_the_lamp_has_its_level(chip):
    for i, level in ((0, 200), (1, 55), (0, 0), (1, 255)):
        chip.write("lamp_level", level, i)
        chip.ms(2)
        on = 0
        for _ in range(1020):
            chip.run(1)
            on += chip.get("lamp") >> i & 1
        assert on == 4 * level
'''


# ----------------------------------------------------------------------------- the ready blocks
@pytest.mark.parametrize("name", [B.HOST, *B.known()])
def test_a_ready_block_does_what_it_says_and_its_tests_notice_faults(name):
    r = C.check(B.HERE / name)
    assert r["passed"] is True and r["planted_faults"]["share"] >= P.ENOUGH, (r.get("why"), r["tests_failed"], r.get("planted_faults"))
    assert r["must"] and all(m["tests"] for m in r["must"].values()), r["must"]


def test_the_io_chip_does_what_it_must():
    r = C.check(CHIPS / "padio1")
    assert r["passed"] is True, (r.get("why"), r["tests_failed"], r.get("planted_faults"))
    d = load(CHIPS / "padio1")
    assert len(B.ready(d)) == 6 and not B.stale(d.folder, d.top, d.hz, d.blocks)


# ----------------------------------------------------------------------------- joining them
def _made(work: Path, **more) -> tuple[dict, Path]:
    r = create_own_chip(str(work), "LAMPS1", **{"must": MUST, "blocks": PARTS, "hz": 1_020_000, **more})
    return r, work / "lamps1"


def test_a_chip_of_blocks_is_joined_and_its_empty_tests_do_not_pass(work):
    r, chip = _made(work)
    assert r["to_write"] == ["R1", "R2"] and {"lamps1.h", "lamps1.v", "test.py", "chip.json", "README.md"} <= set(r["files"]), r
    assert {"KEYS0", "KEYS2", "LAMP0", "LAMP1", "QUEUE_IRQ_N"} <= set(r["pins"]) and r["events"] == 6, r
    said = C.check(chip)
    assert said["passed"] is None and "never looked at an output" in said["why"] and "no test is about R1, R2" in said["why"], said
    assert said["planted_faults"]["share"] < P.ENOUGH, said


def test_joined_again_it_keeps_the_tests_and_says_when_it_must_be(work):
    _, chip = _made(work)
    tests = chip / C.TESTS
    tests.write_text(re.sub(r"def test_r1_\w+\(chip\):\n(?:    .*\n)+", R1, tests.read_text(encoding="utf-8")), encoding="utf-8")
    d = json.loads((chip / "chip.json").read_text(encoding="utf-8"))
    d["blocks"]["lamp"]["N"] = 3
    (chip / "chip.json").write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValueError, match="Join them again"):
        C.check(chip)
    r = create_own_chip(str(work), "LAMPS1", must={**MUST, "R3": "All else is off."})
    assert r["to_write"] == ["R2", "R3"] and "LAMP2" in r["pins"], r          # hz, and what isn't given anew, stay
    assert load(chip).hz == 1_020_000 and R1.splitlines()[0] in tests.read_text(encoding="utf-8")
    with ChipSim(build(load(chip))) as sim:
        assert sim.read("lamp_level", 2) == 0
    # another list of registers has another number, so that firmware for the first notices
    assert load(chip).number != json.loads(json.dumps(d))["number"]


def test_what_cannot_be_joined_is_refused_with_its_reason(work):
    for parts, says in (({"a": {"use": "nothing"}}, "nothing"), ({"a": {"use": "pwm", "N": 99}}, "N"), ({"a": {"use": "pwm", "M": 1}}, "M"), ({"a": {"use": "pwm", "RATE": 50_000}}, "needs a clock of 25500000 Hz"),
                        ({"A b": {"use": "pwm"}}, "A b"), ({"host": {"use": "pwm"}}, "host"), ({"a": {"use": "servo", "safe": "b.silent"}}, "b"),
                        ({"a": {"use": "servo"}, "b": {"use": "servo", "safe": "a.pulse"}}, "a")):
        with pytest.raises(ValueError, match=re.escape(says)):
            _made(work, blocks=parts)
        assert not (work / "lamps1").exists() or not any((work / "lamps1").iterdir()), parts
    assert set(create_own_chip(str(work), "LAMPS1")["blocks"]) == set(B.known())


def test_what_is_refused_leaves_a_working_chip_as_it_was(work):
    """Also what only the compiler finds: names that meet, and a part called like a block in it or like a word of Verilog."""
    _, chip = _made(work)
    before = {f.relative_to(chip).as_posix(): f.read_bytes() for f in chip.rglob("*") if f.is_file()}
    for parts in ({"value": {"use": "pwm"}}, {"k": {"use": "inputs"}, "k_state": {"use": "pwm"}}, {"guard": {"use": "guard", "MS": 1}},
                  {f"m{i}": {"use": "pwm", "N": 8} for i in range(9)}):
        with pytest.raises(ValueError):
            _made(work, blocks=parts)
        assert before == {f.relative_to(chip).as_posix(): f.read_bytes() for f in chip.rglob("*") if f.is_file()}, parts
    for part in ("SERVO", "TABLE"):
        with pytest.raises(ValueError):
            create_own_chip(str(work), part, MUST, {"arm": {"use": "servo"}})
        assert not (work / part.lower()).exists(), part


def test_a_block_of_ones_own_may_include_a_file(work):
    own = work / "blink"
    own.mkdir()
    (own / "k.vh").write_text("`define HALF 8'd9\n", encoding="utf-8")
    (own / "blink.v").write_text('`include "k.vh"\nmodule blink(input wire clk, input wire rst_n, output reg led);\n    reg [7:0] n;\n    always @(posedge clk or negedge rst_n)\n'
                                 "        if (!rst_n) begin n <= 0; led <= 0; end else begin n <= n == `HALF ? 8'd0 : n + 8'd1; if (n == `HALF) led <= !led; end\nendmodule\n", encoding="utf-8")
    (own / "chip.json").write_text(json.dumps({"part": "BLINK", "top": "blink", "sources": ["blink.v"], "clock": {"pin": "clk", "hz": 1000000},
                                               "reset": {"pin": "rst_n", "active": "low"}, "block": {"says": "blinks", "pins": {"led": "led"}}}), encoding="utf-8")
    for _ in range(2):          # and again, with what is there
        _, chip = _made(work, blocks={"active": {"use": str(own)}})
        with ChipSim(build(load(chip))) as sim:
            sim.run(10)
            before = sim.get("active_led")
            sim.run(10)
            assert sim.get("active_led") != before
    other = shutil.copytree(own, work / "blink2")
    for f, was, now in (("k.vh", "8'd9", "8'd19"), ("blink.v", "module blink(", "module blink2("), ("chip.json", '"blink', '"blink2')):
        (other / f.replace("blink.v", "blink2.v")).write_text((other / f).read_text(encoding="utf-8").replace(was, now), encoding="utf-8")
    with pytest.raises(ValueError, match="k.vh, and they differ"):
        _made(work, blocks={"a": {"use": str(own)}, "b": {"use": str(other)}})
    (chip / C.TESTS).write_text("def test_r1(:\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        _made(work, blocks={"active": {"use": str(own)}})


def test_any_sentence_makes_a_test_that_python_reads(work):
    said = {"R1": 'The lamp shows "ready"', "R2": 'a \\ and """ and \'\'\' "', "R3": "ends in a backslash \\"}
    r, chip = _made(work, must=said)
    assert r["to_write"] == ["R1", "R2", "R3"]
    space: dict = {}
    exec((chip / C.TESTS).read_text(encoding="utf-8"), space)
    assert [f.__doc__ for n, f in space.items() if re.match(r"test_r\d", n)] == list(said.values())


# ----------------------------------------------------------------------------- what the tests are worth
def _gutted(work: Path, *keep: str) -> Path:
    """BTN8 with only those of its tests."""
    chip = shutil.copytree(CHIPS / "btn8", work / "btn8", ignore=shutil.ignore_patterns("waves", "layout", "__pycache__"))
    f = chip / C.TESTS
    head, *tests = re.split(r"(?m)^(?=def test_)", f.read_text(encoding="utf-8"))
    f.write_text(head + "".join(t for t in tests if t.split("(")[0][4:] in keep), encoding="utf-8")
    return chip


def test_tests_that_pass_and_notice_little_are_not_enough(work):
    chip = _gutted(work, "test_zeros_after_the_byte")
    r = C.check(chip)
    assert r["passed"] is None and r["status"] == "partly checked" and r["tests_passed"] == 1, r
    told = r["planted_faults"]
    assert told["share"] < 0.7 and "planted faults" in r["why"] and any(m["at"].startswith("btn8.v:") and m["line"] for m in told["missed_at"]), told


def test_a_sentence_without_a_test_or_with_an_idle_one_is_told(work):
    chip = _gutted(work, "test_each_button_has_its_bit", "test_any_buttons_together")
    d = json.loads((chip / "chip.json").read_text(encoding="utf-8"))
    (chip / "chip.json").write_text(json.dumps({**d, "must": {"R1": "a", "R2": "b", "R3": "c"}}), encoding="utf-8")
    with open(chip / C.TESTS, "a", encoding="utf-8") as f:
        f.write("\n\ndef test_r1_nothing(chip):\n    assert chip.get('irq_n') in (0, 1)\n\n\ndef test_r2_reads(chip):\n    start(chip)\n    buttons(chip, 5)\n"
                "    chip.run(SEEN)\n    assert read(chip) == 5\n")
    r = C.check(chip)
    assert r["passed"] is None and "no test is about R3" in r["why"] and "the tests of R1 noticed none" in r["why"], r["why"]
    assert [m["tests"] for m in r["must"].values()] == [["test_r1_nothing"], ["test_r2_reads"], []], r["must"]


def test_only_a_fault_that_no_pin_can_show_is_left_out(work):
    """A counter's highest bits never move: stuck at 0 they change nothing. Any other fault here does, though these tests miss it."""
    chip = work / "slow"
    chip.mkdir()
    (chip / "slow.v").write_text("""module slow(input wire clk, input wire rst_n, input wire go, output reg out);
    reg [5:0] n;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin n <= 6'd0; out <= 1'b0; end
        else if (go) begin n <= n == 6'd9 ? 6'd0 : n + 6'd1; out <= n == 6'd9; end
endmodule
""", encoding="utf-8")
    (chip / "chip.json").write_text(json.dumps({"part": "SLOW1", "top": "slow", "sources": ["slow.v"], "clock": {"pin": "clk", "hz": 1000},
                                                "reset": {"pin": "rst_n", "active": "low"}}), encoding="utf-8")
    d = load(chip)
    planted, where = P.plant(d, 200)
    exe, lines = P.yosys(), planted.with_name("chosen.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(where) > 30
    same_ = {ln for ln in lines if P._changes_nothing(exe, planted, d, ln)}
    # the reference: both chips side by side in Verilator, for all that ten counts and a reset can show
    faulty = build(P.replace(d, sources=(planted,)), planted=True)

    def seen(k: int) -> list[int]:
        with ChipSim(faulty, fault=k) as sim:
            out = []
            for go in ([1] * 25 + [0, 1, 1, 0, 0, 1] * 10):
                sim.set("go", go)
                sim.run(1)
                out.append(sim.get("out"))
            return out
    right = seen(0)
    assert right[9] == 1 and sum(right[:25]) == 2
    for k, ln in enumerate(lines, 1):
        if ln in same_:
            assert seen(k) == right, f"called harmless, and it isn't: {ln}"
    assert same_, "not one of the faults in the bits that never move was proven harmless"


def _plain(work: Path, name: str, verilog: str, tests: str = "") -> Path:
    chip = work / name
    chip.mkdir()
    (chip / "chip.v").write_text(verilog, encoding="utf-8")
    (chip / "chip.json").write_text(json.dumps({"part": "PLAIN1", "top": "plain", "sources": ["chip.v"], "clock": {"pin": "clk", "hz": 1000},
                                                "reset": {"pin": "rst_n", "active": "low"}}), encoding="utf-8")
    (chip / C.TESTS).write_text(tests, encoding="utf-8")
    return chip


INSIDE = """module plain(input wire clk, input wire rst_n, input wire en, output reg q);
    reg [2:0] n;
    wire [1:0] c = {n[2] & en, 1'b0};
    always @(posedge clk or negedge rst_n) if (!rst_n) n <= 3'd0; else n <= n + 3'd1;
    always @(posedge c[1] or negedge rst_n) if (!rst_n) q <= 1'b0; else q <= ~q;
endmodule
"""
TWO = """module plain(input wire clk, input wire rst_n, input wire ck2, output wire z, output wire [1:0] held);
    reg a, b;
    always @(posedge clk or negedge rst_n) if (!rst_n) a <= 1'b0; else a <= ~a;
    always @(posedge ck2 or negedge rst_n) if (!rst_n) b <= 1'b0; else b <= ~b;
    assign z = a ^ b;
    assign held = {a, b};
endmodule
"""
EDGES = """module plain(input wire clk, input wire rst_n, input wire d, output wire z, output wire [2:0] held);
    reg a, b, e;
    always @(posedge clk or negedge rst_n) if (!rst_n) begin a <= 1'b0; e <= 1'b0; end else begin a <= d; e <= a; end
    always @(negedge clk or negedge rst_n) if (!rst_n) b <= 1'b0; else b <= a;
    assign z = b ^ e;
    assign held = {a, b, e};
endmodule
"""
OTHERS = """module plain(input wire clk, input wire rst_n, input wire en, input wire clr, output wire over, output wire [2:0] y);
    reg [2:0] n;
    always @(posedge clk or posedge clr) if (clr) n <= 3'd0; else if (en) n <= n == 3'd4 ? 3'd0 : n + 3'd1;
    assign over = n > 3'd4;
    assign y = n & {3{rst_n}};
endmodule
"""
WAKES = """module plain(input wire clk, input wire rst_n, input wire en, output wire ok);
    reg [2:0] s;
    always @(posedge clk) if (en) s <= {s[1:0], 1'b1};
    assign ok = s[2] & rst_n;
endmodule
"""
START = """module plain(input wire clk, input wire rst_n, input wire go, output wire q);
    reg f = 1'b1;
    always @(posedge clk) if (go) f <= 1'b0;
    assign q = f & rst_n;
endmodule
"""


def test_what_a_pin_shows_is_never_called_harmless(work):
    """A clock made inside, a second clock or edge, no reset, one of another pin, a start value: a proof that takes all registers to move together from their
    reset would call faults harmless there that a pin shows. So each fault called harmless is run beside the chip without it."""
    for name, verilog in (("inside", INSIDE), ("two", TWO), ("start", START), ("edges", EDGES), ("wakes", WAKES), ("others", OTHERS)):
        d = load(_plain(work, name, verilog))
        planted, where = P.plant(d, 200)
        lines = planted.with_name("chosen.txt").read_text(encoding="utf-8").splitlines()
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            harmless = [k for k, same_ in enumerate(pool.map(lambda ln: P._changes_nothing(P.yosys(), planted, d, ln), lines), 1) if same_]
        assert len(harmless) < len(lines), name
        built = build(replace(d, sources=(planted,)), planted=True)

        def shown(fault: int, seed: int) -> list:
            rng, out = random.Random(seed), []
            with ChipSim(built, seed=seed, fault=fault) as chip:
                for _ in range(120):
                    for pin in ("en", "ck2", "go", "d", "clr"):
                        if re.search(rf"\b{pin}\b", verilog) and rng.random() < 0.4:
                            chip.set(pin, rng.randrange(2))
                    out.append([chip.get(p) for p in outs])
                    chip.run(rng.randrange(1, 4))
                    out.append([chip.get(p) for p in outs])
            return out
        outs = re.findall(r"output (?:wire|reg) (?:\[.*?\] )?(\w+)", verilog)
        for seed in range(1, 7):
            right = shown(0, seed)
            for k in harmless:
                assert shown(k, seed) == right, (name, lines[k - 1])


def test_a_test_that_fails_after_a_while_by_itself_notices_nothing(work):
    chip = _gutted(work, "test_zeros_after_the_byte")
    with open(chip / C.TESTS, "a", encoding="utf-8") as f:
        f.write("\n\nRAN = []\n\n\ndef test_tired(chip):\n    RAN.append(1)\n    chip.get('irq_n')\n    assert len(RAN) < 5\n")
    r = C.check(chip)
    assert r["passed"] is None and "fails later on the same chip" in r["why"], r


# ----------------------------------------------------------------------------- gates and Verilog
FLOP = re.compile(r"  always @\(posedge clk, negedge rst_n\)\n    if \(!rst_n\) (\S+|\\\S+ ) <= 1'h(\d);\n    else (.+?);\n")


def _gates(work: Path) -> Path:
    """BTN8 as single gates and flip-flops, made by Yosys without any chip kit."""
    out = work / "gates.v"
    P._said(P.yosys(), f'read_verilog -sv "{(CHIPS / "btn8" / "btn8.v").as_posix()}"\nsynth -flatten -top btn8\nabc -g AND,OR,XOR,MUX\nsplitnets\nopt_clean\n'
            f'write_verilog -noattr "{out.as_posix()}"', work, 60)
    return out


def test_gates_with_a_fault_are_never_called_equal(work):
    good = _gates(work).read_text(encoding="utf-8")
    design = [f'read_verilog -sv "{(CHIPS / "btn8" / "btn8.v").as_posix()}"']

    def judged(text: str) -> dict:
        (work / "bad.v").write_text(text, encoding="utf-8")
        return same(design, [f'read_verilog "{(work / "bad.v").as_posix()}"'], "btn8", work)
    r = judged(good)
    assert r["passed"] is True and r["registers"] == 64, r
    flops = list(FLOP.finditer(good))
    assert len(flops) > 20, good[-3000:]
    for m in flops[::len(flops) // 4]:
        for old, new in (("posedge clk", "posedge mosi"), ("posedge clk", "negedge clk"), (f"1'h{m[2]}", f"1'h{1 - int(m[2])}"),
                         (m[0], f"  always @(posedge clk)\n    {m[3]};\n")):
            r = judged(good[:m.start()] + m[0].replace(old, new, 1) + good[m.end():])
            assert r["passed"] is False and "another clock, edge or reset" in r["why"], (new, r)
    r = judged(good.replace("posedge clk", "posedge mosi"))         # all alike: the proof alone would pass this
    assert r["passed"] is False, r
    ands = [m.start() for m in re.finditer(r" & ", good)]
    for at in ands[::len(ands) // 5]:
        r = judged(good[:at] + " | " + good[at + 3:])
        assert r["passed"] is None and "not proven for" in r["why"], r


def test_what_the_proof_cannot_see_is_not_called_equal(work):
    """Gates that differ where registers are clocked by something made inside, where they are gone, and in how they start."""
    def judged(design: str, gates: str) -> dict:
        for name, text in (("a.v", design), ("b.v", gates)):
            (work / name).write_text(text, encoding="utf-8")
        a, b = ([f'read_verilog -sv "{(work / n).as_posix()}"'] for n in ("a.v", "b.v"))
        return same(a, b, "plain", work, clock="clk", reset="rst_n")
    gated = """module plain(input wire clk, input wire rst_n, input wire en, input wire d, output reg q);
    wire c = clk & en;
    always @(posedge c or negedge rst_n) if (!rst_n) q <= 1'b0; else q <= d;
endmodule
"""
    for other in (gated, gated.replace("clk & en", "clk | en"), gated.replace("clk & en", "clk ^ en")):
        r = judged(gated, other)
        assert r["passed"] is None and "wasn't compared" in r["why"], r
    r = judged(TWO, "module plain(input wire clk, input wire rst_n, input wire ck2, output wire z, output wire [1:0] held); assign z = 1'b0; assign held = 2'd0; endmodule\n")
    assert r["passed"] is None and "2 of its 2 none among the gates" in r["why"], r
    for gates in (START, START.replace(" = 1'b1;", ";", 1), "module plain(input wire clk, input wire rst_n, input wire go, output wire q); assign q = 1'b0; endmodule\n"):
        r = judged(START, gates)
        assert r["passed"] is None and "start value that the reset" in r["why"], r
    for verilog, was in ((TWO, "a ^ b"), (EDGES, "b ^ e")):          # equal only if all registers moved together
        assert judged(verilog, verilog)["passed"] is True
        r = judged(verilog, verilog.replace(was, "1'b0 & " + was))
        assert r["passed"] is None and "not proven for 1 outputs" in r["why"], r
    # a start value that the reset brings back, or that nothing reads, is nothing to lose
    for body in ("always @(posedge clk) if (!rst_n) f <= 1'b1; else if (go) f <= 1'b0;", "reg [2:0] dbg = 0; always @(posedge clk) dbg <= dbg + go; always @(posedge clk or negedge rst_n) if (!rst_n) f <= 1'b1; else if (go) f <= 1'b0;"):
        same_ = START.replace("always @(posedge clk) if (go) f <= 1'b0;", body)
        assert judged(same_, same_)["passed"] is True, judged(same_, same_)


HEAD = "module plain(input wire clk, input wire rst_n, input wire en, input wire d, output wire y);\n"


def test_what_the_gates_leave_open_or_a_start_value_loses_is_not_called_equal(work):
    def judged(design: str, gates: str, **pins) -> dict:
        for name, text in (("a.v", design), ("b.v", gates)):
            (work / name).write_text(HEAD + text + "\nendmodule\n", encoding="utf-8")
        a, b = ([f'read_verilog -sv "{(work / n).as_posix()}"'] for n in ("a.v", "b.v"))
        return same(a, b, "plain", work, **{"clock": "clk", "reset": "rst_n", **pins})
    begins = "reg f = 1; assign y = f; "
    for body in ("always @(posedge clk) if (en) begin if (!rst_n) f <= 1; else f <= f & d; end",                   # a reset that waits for en
                 "reg q; always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else q <= !q; always @(posedge q) if (!rst_n) f <= 1; else f <= f & d;",
                 "always @(posedge clk or posedge en) if (en) f <= 1; else f <= f & d;",                           # another pin's
                 "always @(posedge clk) if (en) f <= 1; else f <= f & d;"):
        r = judged(begins + body, begins + body)
        assert r["passed"] is None and "start value" in r["why"], (body, r)
    brought = begins + "always @(posedge clk) if (!rst_n) f <= 1; else f <= f & d;"
    for body in (brought, "reg f = 0; assign y = f; always @(posedge clk) if (!rst_n) f <= 0; else f <= d;",
                 "reg f = 0; assign y = f; always @(posedge clk) if (!rst_n | d) f <= 0; else if (en) f <= 1;",
                 "reg [1:0] s; always @(posedge clk or negedge rst_n) if (!rst_n) s <= 0; else s <= {s[0], 1'b1};"          # the reset comes on in step
                 " reg f = 1; assign y = f; always @(posedge clk or negedge s[1]) if (!s[1]) f <= 1; else f <= f & d;",
                 "reg [3:0] f = 5; assign y = ^f; always @(posedge clk or negedge rst_n) if (!rst_n) f <= 4; else if (en) f <= {f[2:0], d};",
                 "reg [4:1] f = 5; assign y = ^f; always @(posedge clk) if (!rst_n) f <= 6; else if (en) f <= {f[3:1], d};"):
        assert judged(body, body)["passed"] is True, (body, judged(body, body))
    for pins in ({"reset": None}, {"reset": "resetn"}, {"clock": "ck"}):
        assert judged(brought, brought, **pins)["passed"] is None, pins
    for design, gates, why in (("assign y = 1'b0;", "", "nothing in the gates drives y"), ("assign y = d;", "wire open; assign y = en ? open : d;", "drives open"),
                               ("assign y = 1'b1;", "reg f; always @(posedge clk) f <= 1; assign y = f;", "no partner"),
                               ("assign y = en ? d : 1'bz;", "assign y = d;", "lets go of its wire"),
                               ("reg z; assign y = z; always @* case ({rst_n, en}) 2'd0: z = d; 2'd1: z = 1'b0; default: z = 1'bz; endcase", "assign y = d & ~en;", "lets go of its wire"),
                               ("assign y = 1'bz;", "assign y = 1'b0;", "lets go of its wire")):
        r = judged(design, gates)
        assert r["passed"] is None and why in r["why"], (design, gates, r)
    assert judged("assign y = d & en;", "assign y = ~(~d | ~en);")["passed"] is True
