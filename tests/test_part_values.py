"""A part's Value is read as KiCad reads it, in one place, and never guessed.

The reference is KiCad itself: kicad-cli's SPICE netlist of the same Values (it writes '1M' as 1Meg, '10 k' as
10k). Where this reader differs from KiCad on purpose, the reason is in simulate.read_value's docstring."""
from __future__ import annotations

import re

import _validation as V
import pytest
from quality import properties as P

from kicad_mcp.app import cli
from kicad_mcp.checks.simulate import _spice_value, kicad_value, read_value


def _written(rng):
    num = rng.choice(["1", "10", "4.7", "4,7", "0.47", "0,47", "4E7", "1E3", "1,500", "1.5", "2 200", "1.000,5", "1,000.5", "33"])
    pre = rng.choice(["", "p", "n", "u", "µ", "μ", "m", "k", "K", "M", "Meg", "G"])
    if num in ("4E7", "1E3"):
        pre = ""
    if rng.random() < 0.3 and pre and pre != "Meg":
        return rng.choice(["4", "0", "12"]) + pre + rng.choice(["7", "22"]) + rng.choice(["", "Ω"])
    return num + rng.choice(["", " "]) + pre + rng.choice(["", "Ω", "Ω", "ohm", "R", " ohm" if pre else ""])


def test_values_are_what_kicad_puts_in_its_netlist(work):
    """Mistake caught: SPICE rules applied to a part (1M a milliohm, 10 k ten ohm), a comma or a space ending the
    number, one of the two micro characters not known, 4k7 read as 4k."""
    import random
    rng = random.Random(7)
    vals = sorted({_written(rng) for _ in range(45)})
    sch = V.schematic(work / "p", {f"R{i}": v for i, v in enumerate(vals, 1)},
                      {"+5V": [f"R{i}.1" for i in range(1, len(vals) + 1)], "GND": [f"R{i}.2" for i in range(1, len(vals) + 1)]})
    cli("sch", "export", "netlist", "--format", "spice", "-o", str(work / "o.cir"), sch)
    said = {t[0]: t[3] for t in (ln.split() for ln in (work / "o.cir").read_text(encoding="utf-8").splitlines())
            if len(t) == 4 and t[0][0] == "R"}
    assert len(said) > 0.9 * len(vals), "KiCad took most of these for behavioural models: nothing compared"
    for i, v in enumerate(vals, 1):
        if f"R{i}" in said:
            want = _spice_value(said[f"R{i}"])
            assert abs(read_value(v) - want) <= 1e-9 * abs(want), (v, read_value(v), said[f"R{i}"])


def test_what_follows_the_value_is_left_out_of_it():
    """Mistake caught: a tolerance, rating or size read into the number, or a readable value refused for it."""
    for text, kind, want in (
            ("10k 1%", "R", 1e4), ("10k/1%", "R", 1e4), ("10k±5%", "R", 1e4), ("10 1%", "R", 10), ("10R 1/4W", "R", 10),
            ("0R 0603", "R", 0), ("4k02 0.1% 25ppm", "R", 4020), ("1M 5% 0805", "R", 1e6), ("R47 1W", "R", 0.47),
            ("100n 16V", "C", 1e-7), ("100nF/50V/X7R", "C", 1e-7), ("22uF 25V X5R 1206", "C", 22e-6),
            ("10µF, 6.3V", "C", 1e-5), ("1F 5.5V", "C", 1), ("4p7", "C", 4.7e-12), ("1e-7", "C", 1e-7),
            ("0.1uF_50V", "C", 1e-7), ("10uH 2A", "L", 1e-5), ("2.2 µH 3.5A", "L", 2.2e-6), ("10k NTC", "R", 1e4)):
        got = read_value(text, kind)
        assert abs(got - want) <= 1e-9 * abs(want), (text, got, want)


def test_an_unreadable_value_is_an_error_never_a_guess():
    """Mistake caught: a number made out of text that is not a value, or that can be read two ways."""
    for text, kind in (("", "R"), ("DNP", "R"), ("R", "R"), ("~", "C"), ("?", "R"), ("red", "L"), ("10 5", "R"),
                       ("10 0603 5", "R"), ("10E", "R"), ("104", "C"), ("100", "C"), ("10MF", "C"), ("10k", "C"),
                       ("100nF", "R"), ("10k", "L"), ("1/4W", "R"), ("10k 100k", "R"), ("1.2.3", "R"), ("1,2,3k", "R"),
                       ("-5k", "R"), ("nan", "R"), ("inf", "R"), ("5V1", "R"), ("2N7002", "R"), ("2N7002", ""), ("4n7", "R"), ("1E3k", "R"), ("1k5k", "R"), ("10%", "R")):
        assert kicad_value(text, kind) is None, (text, kind, kicad_value(text, kind))
        with pytest.raises(ValueError, match=re.escape(repr(text))):
            read_value(text, kind)
    P.never_crashes(read_value, lambda rng: "".join(rng.choice("0159.,kMmuµΩRF%V eE-+/_ ") for _ in range(rng.randrange(8))),
                    allowed=(ValueError,), seeds=range(400))


def test_every_check_reads_a_value_as_its_part_kind(work):
    """Mistake caught: a capacitor "104" or "0.1" taken as 104 or 0.1 farad by a check that reads values without the
    kind of part, so a good filter fails, or a circuit is solved with it."""
    import _validation as V
    from kicad_mcp.generated_tests import circuit_props
    from kicad_mcp.sim import cosim
    from kicad_mcp.checks import stress
    from kicad_mcp.checks.design_check import _Board, check_design, load_intent
    it = {"rails": {"+3V3": 3.3}, "filters": {"FILT": [1000, 2500]}}
    for i, (c, ok) in enumerate((("100n", True), ("0.1u", True), ("104", None), ("0.1", None), ("100 ohm", None))):
        sch = V.schematic(work / f"f{i}", {"R1": "1k", "R2": "10k", "R3": "10k", "C1": c},
                          {"+3V3": ["R2.1"], "IN": ["R2.2", "R3.1", "R1.1"], "FILT": ["R1.2", "C1.1"], "GND": ["C1.2", "R3.2"]})
        out = check_design(sch, it)
        assert out["passed"] is ok, (c, out)
        if ok is None:
            assert "C1" in out["why"] and repr(c) in out["why"], out
            b = _Board(sch, load_intent(it, sch))
            with pytest.raises(ValueError, match="C1"):
                b.value("C1")
        assert (cosim._value(c, "C") is None) is (ok is None)
