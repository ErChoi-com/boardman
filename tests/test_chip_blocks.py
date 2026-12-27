"""A chip made from what it must do: the ready blocks, the joining of them, and what says that a chip's tests are worth something.

Three things here would be worse wrong than missing: tests that notice nothing and pass all the same, a planted fault that is left out
of the count though a pin shows it, and gates that are called equal to the Verilog and are not.

Needs Verilator, a C++ compiler and Yosys."""
from __future__ import annotations

import json
import re
import shutil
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
    for parts, says in (({"a": {"use": "nothing"}}, "nothing"), ({"a": {"use": "pwm", "N": 99}}, "N"), ({"a": {"use": "pwm", "M": 1}}, "M"),
                        ({"A b": {"use": "pwm"}}, "A b"), ({"host": {"use": "pwm"}}, "host"), ({"a": {"use": "servo", "safe": "b.silent"}}, "b"),
                        ({"a": {"use": "servo"}, "b": {"use": "servo", "safe": "a.pulse"}}, "a")):
        with pytest.raises(ValueError, match=re.escape(says)):
            _made(work, blocks=parts)
        assert not (work / "lamps1").exists() or not any((work / "lamps1").iterdir()), parts
    assert set(create_own_chip(str(work), "LAMPS1")["blocks"]) == set(B.known())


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
