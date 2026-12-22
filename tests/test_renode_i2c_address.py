"""A simulated I2C part gets the address its datasheet gives for how its strap pins are tied and
for its part number, whatever name the symbol gives the strap pin.

The catalogue's straps were filled by a fact-gathering swarm and audited against the datasheets:
LIS2DS12's SA0 is inverted (GND -> 0x1E), TMP108's strap is A0 in TI's datasheet but ADD0 on
TMP10x-style symbols, and SHT45 / TMP103 / LM95245 take their address from the part number. The
old reader matched one pin name only and ignored the part number, so it put a TMP108 drawn with
an A0 pin out of reach and gave SHT45-BD1B, TMP103C and LM95245CIMM-1 the first variant's address.
"""
from __future__ import annotations

from quality import properties as P

from kicad_mcp import renode_parts as M

GND, VCC = "GND", "+3V3"
LEVEL_NET = {"GND": GND, "VCC": VCC, "SDA": "SDA", "SCL": "SCL"}
BUS = {"SCL": "SCL", "SDA": "SDA"}

# datasheet tables, written out as printed (not derived from the catalogue)
INA228 = {(a1, a0): 0x40 + 4 * i + j for i, a1 in enumerate(("GND", "VCC", "SDA", "SCL"))
          for j, a0 in enumerate(("GND", "VCC", "SDA", "SCL"))}             # SLYS021A Table 7-2
TMP108 = {"GND": 0x48, "VCC": 0x49, "SDA": 0x4A, "SCL": 0x4B}              # SBOS663A Table 2, pin A0
LIS2DS12 = {"GND": 0x1E, "VCC": 0x1D}                                       # DocID027753 6.1.1
LM95245 = {("LM95245CIMM", "GND"): 0x18, ("LM95245CIMM", "VCC"): 0x4C,      # SNIS148G SMBus table
           ("LM95245CIMMX/NOPB", "GND"): 0x18, ("LM95245CIMM-1", "GND"): 0x19,
           ("LM95245CIMM-1/NOPB", "VCC"): 0x4D, ("LM95245CIMMX-1", "VCC"): 0x4D}
SHT45 = {"SHT45-AD1B-R2": 0x44, "SHT45-BD1B-R3": 0x45, "SHT45-CD1B": 0x46}  # SHT4x v7.3 Table 11
TMP103 = {f"TMP103{c}YFFR": 0x70 + i for i, c in enumerate("ABCDEFGH")}     # SBOS545 Table 2


class _Board:
    """The part of firmware._Sch that the address reader uses: one part, strap pins on rails."""

    def __init__(self, value, pins):
        self.parts = {"U2": {"value": value, "lib": "x:" + value, "fields": {},
                             "pins": {str(i + 1): {"name": n, "net": net} for i, (n, net) in enumerate(pins)}}}
        self.nets = {}
        for num, d in self.parts["U2"]["pins"].items():
            self.nets.setdefault(d["net"], []).append(("U2", num))

    def supply(self, net):
        return net in (GND, VCC)

    joins: dict = {}            # no resistors or jumpers here: tests/test_conductors.py has those

    def one(self, net):
        return [net]


def _addr(cls, value, pins):
    a, why = M._i2c_addr(_Board(value, pins + [("SCL", "SCL"), ("SDA", "SDA")]), "U2", cls, BUS, False)
    assert why is None, why
    return a


def _gen_ina228(rng):
    return rng.choice(sorted(INA228))


def test_ina228_both_address_pins_follow_table_7_2():
    """Mistake caught: A0 / A1 step sizes swapped (the swarm's claim: A0 steps by 4)."""
    P.matches_reference(lambda c: _addr("Sensors.INA228", "INA228AIDGSR", [("A1", LEVEL_NET[c[0]]), ("A0", LEVEL_NET[c[1]])]),
                        lambda c: INA228[c], _gen_ina228, seeds=range(40))


def _gen_tmp108(rng):
    return rng.choice(["A0", "ADD0", "SDA/A0"]), rng.choice(sorted(TMP108))


def test_tmp108_strap_found_by_datasheet_name_or_alias():
    """Mistake caught: the strap matched under one name only, so a symbol naming it A0 (TI) or
    ADD0 (TMP10x style) was refused with 'no address pin'."""
    P.matches_reference(lambda c: _addr("Sensors.TMP108", "TMP108AIYFFR", [(c[0], LEVEL_NET[c[1]])]),
                        lambda c: TMP108[c[1]], _gen_tmp108, seeds=range(30))


def test_lis2ds12_sa0_is_inverted():
    """Mistake caught: SA0 read as a plain LSB (GND -> 0x1D), the datasheet gives GND -> 0x1E."""
    P.matches_reference(lambda lv: _addr("Sensors.LIS2DS12", "LIS2DS12TR", [("SDO/SA0", LEVEL_NET[lv])]),
                        lambda lv: LIS2DS12[lv], lambda rng: rng.choice(sorted(LIS2DS12)), seeds=range(10))


def test_part_number_variant_sets_the_address():
    """Mistake caught: the part number ignored, so SHT45-BD1B, TMP103C and LM95245CIMM-1 got the
    first variant's address."""
    cases = ([("I2C.SHT45", v, [], a) for v, a in SHT45.items()]
             + [("Sensors.TMP103", v, [], a) for v, a in TMP103.items()]
             + [("I2C.LM95245", v, [("OS/A0", LEVEL_NET[lv])], a) for (v, lv), a in LM95245.items()])
    P.for_all(lambda rng: rng.choice(cases),
              lambda c: _addr(c[0], c[1], c[2]) == c[3], seeds=range(60))


def test_unknown_variant_is_refused_not_guessed():
    """Mistake caught: a part number naming no variant (bare LM95245, ZMOD4510 whose address no
    datasheet confirmed) given the base address instead of asking for an I2C_ADDR field."""
    cases = [("I2C.LM95245", "LM95245", [("OS/A0", GND)]), ("Sensors.ZMOD4xxx", "ZMOD4510AI1V", [])]

    def refused(c):
        a, why = M._i2c_addr(_Board(c[1], c[2] + [("SCL", "SCL"), ("SDA", "SDA")]), "U2", c[0], BUS, False)
        assert a is None and "I2C_ADDR" in why, (a, why)
    P.for_all(lambda rng: rng.choice(cases), refused, seeds=range(6))
