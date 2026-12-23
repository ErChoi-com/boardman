from ed import *
app('tests/test_design_check.py','''

def test_vref_is_the_parts_own_or_none():
    """Mistake caught: the table matched anywhere in the Value, so a neighbour's or a fixed version's part got its Vref
    (LMR16006 0.8 V for 0.765, TPS563200 0.768 for 0.765, TPS62133 'adjustable'). Typical values of each part's datasheet."""
    v = lambda value, lib="": (_D()._table_vref({"value": value, "lib": lib}) or (None,))[0]  # noqa: E731
    for want, names in ((0.765, "LMR16006 LMR16006Y LMR16006YQ LMR16006XDDCR TPS563200 TPS562200DDCR"), (0.75, "LMR16010 LMR16030SDDAR LMR14020 lmr14030"),
                        (0.8, "TPS62130 TPS62130ARGTR MP1584 MP1584EN MP1584EN-LF-Z"), (1.23, "LM2596 LM2596S-ADJ LM2596S-ADJ/NOPB LM2576HVT-ADJ LM2576T-ADJ"),
                        (1.221, "TPS5430 TPS5430DDAR TPS5431DDA TPS5450-Q1"), (1.225, "LM5017MR/NOPB LM5018"), (0.596, "TPS54302DDCR TPS54202"),
                        (1.25, "LM317 LM317T LM317_TO-220 AMS1117 AMS1117-ADJ LM1117MP-ADJ LD1117V TLV1117-ADJ XL4015E1 XL4016")):
        for n in names.split():
            assert v(n) == want, (n, v(n))
    assert v("LM317 SOT-223") == 1.25 and v("AMS1117 (SOT-223)") == 1.25
    for n in ("LMR16006YQ3", "LMR16006YQ5", "LMR16020", "LMR160061", "TPS62131", "TPS62133", "TPS62140", "TPS563201", "TPS563208", "TPS54308",
              "TPS54331", "LM2596S-5.0", "LM2596S-3.3", "LM2576T-12", "AMS1117-3.3", "LD1117V33", "LD1117S33TR", "TLV1117-33", "LM1117MP-3.3",
              "XLM317", "LM3170", "LM337", "MP1584X", "not an LM317", "LM2596 5V", "XYZ9000", ""):
        assert v(n) is None, (n, v(n))
    assert v("LM2596", "Regulator_Switching:LM2596S-5") is None and v("LM2596", "Regulator_Switching:LM2596S-ADJ") == 1.23
    assert v("LM317", "Regulator_Linear:LM317_SOT-89") == 1.25
''')
app('tests/test_bus_checks.py','''

_BME = ("Sensor:BME280", "BME280")               # 3 SDI, 4 SCK, 5 SDO, 2 CSB, 6 VDDIO, 8 VDD, 1 and 7 GND
_EE = ("Memory_EEPROM:24LC02", "24LC02")          # 5 SDA, 6 SCL
_BUS = {"+3V3": ["R1.1", "R2.1"], "GND": ["U1.4"]}
_PULL = {"R1": "4.7k", "R2": "4.7k"}


def _order(work, parts, nets):
    import _validation as V
    out = _D().check_design(V.schematic(work / f"o{len(list(work.iterdir()))}", parts, nets), {})
    return {(f["part"], *f["parts"]): f["ok"] for f in _find(out, "i2c_order")}, _need(out, "i2c_order")


def test_swapped_i2c_lines_fail(work):
    """Mistake caught: a chip's SDA on the clock line and SCL on the data line said by nobody: against the net's name,
    against the other chips where the net has a neutral name, behind a series resistor, and at pins named SDI and SCK."""
    for clock, data, more in (("U1.5", "U1.6", {}), ("R3.1", "R4.1", {"Net3": ["R3.2", "U1.5"], "Net4": ["R4.2", "U1.6"]})):
        got, need = _order(work, {"U1": _EE, **_PULL, **({"R3": "33", "R4": "33"} if more else {})},
                           {**_BUS, "SENS_SCL": ["R1.2", clock], "SENS_SDA": ["R2.2", data], **more})
        assert got == {("SENS_SCL", "U1"): False, ("SENS_SDA", "U1"): False} and not need, got
    got, _ = _order(work, {"U1": _EE, "U2": _EE, **_PULL}, {**_BUS, "GND": ["U1.4", "U2.4"], "BUS_A": ["R1.2", "U1.6", "U2.5"],
                                                           "BUS_B": ["R2.2", "U1.5", "U2.6"]})
    assert got == {("BUS_A", "U1", "U2"): False, ("BUS_B", "U1", "U2"): False}, got
    got, _ = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**_BUS, "BUS_A": ["R1.2", "U1.6", "U2.3"], "BUS_B": ["R2.2", "U1.5", "U2.4"]})
    assert got == {("BUS_A", "U2"): False, ("BUS_B", "U2"): False}, got


def test_i2c_lines_that_are_right_do_not_fail(work):
    """The boards the check above must leave alone."""
    good = {**_BUS, "I2C_SCL": ["R1.2", "U1.6"], "I2C_SDA": ["R2.2", "U1.5"]}
    got, need = _order(work, {"U1": _EE, **_PULL}, good)
    assert got == {("I2C_SCL", "U1"): True, ("I2C_SDA", "U1"): True} and not need, got
    names = (("SDA/SDI", "SCL/SCK"), ("SDI/SDA", "SCL/SPC"), ("SDA2", "SCL2"), ("SDAB", "SCLB"), ("I2C1_SDA", "I2C1_SCL"), ("SMBDAT", "SMBCLK"))
    from kicad_mcp.bus_checks import _i2c_role
    for d, c in names:
        assert (_i2c_role(d)[0], _i2c_role(c)[0]) == ("SDA", "SCL"), (d, c)
    for n in ("PB6", "~{SCLR}", "SYSCLK", "SDO", "MISO", "PA9/SDA/SCL", "GND", ""):
        assert _i2c_role(n)[0] is None, n
    # a level shifter with neutral names, two buses of a mux, a sensor used with SPI on neutral or SPI names
    shift = ("Logic_LevelTranslator:TXS0102DCU", "TXS0102")
    got, need = _order(work, {"U1": _EE, "U2": shift, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.5"], "I2C_SDA": ["R2.2", "U1.5", "U2.4"]})
    assert all(got.values()) and not need, got
    mux = ("Interface_Expansion:TCA9548APWR", "TCA9548A")      # 22 SCL, 23 SDA, 4 SD0, 5 SC0
    got, need = _order(work, {"U1": _EE, "U2": mux, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U2.22"], "I2C_SDA": ["R2.2", "U2.23"],
                                                              "CH0_SDA": ["U2.4", "U1.5"], "CH0_SCL": ["U2.5", "U1.6"]})
    assert len(got) == 4 and all(got.values()) and not need, got
    for a, z in (("SPI_MOSI", "SPI_SCK"), ("N1", "N2")):
        got, need = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**good, a: ["U2.3"], z: ["U2.4"]})
        assert set(got) == {("I2C_SCL", "U1"), ("I2C_SDA", "U1")} and all(got.values()) and not need, got
    got, need = _order(work, {"U1": _EE, "U2": _BME, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.4"], "I2C_SDA": ["R2.2", "U1.5", "U2.3"]})
    assert all(got.values()) and not need, got
    pic = ("MCU_Microchip_PIC16:PIC16F877-XXP", "PIC16F877")     # 18 RC3/SCK/SCL, 23 RC4/SDI/SDA: could be plain port pins here
    got, need = _order(work, {"U1": _EE, "U2": pic, **_PULL}, {**good, "I2C_SCL": ["R1.2", "U1.6", "U2.23"], "I2C_SDA": ["R2.2", "U1.5", "U2.18"]})
    assert all(got.values()) and set(need) == {"I2C_SCL", "I2C_SDA"}, (got, need)
''')
app('tests/test_check_voltages.py','''

def _opened(work, nets, nc=(), part=("Sensor:BME280", "BME280"), edit=None, ref="U1"):
    from pathlib import Path
    import _validation as V
    sch = V.schematic(work / f"os{len(list(work.iterdir()))}", {ref: part}, nets, nc=list(nc))
    if edit:
        Path(sch).write_text(edit(Path(sch).read_text(encoding="utf-8")), encoding="utf-8")
    out = M.check_voltages(sch)
    return [[x["pin"] for x in out[k] if x["check"] == "open_supply"] for k in ("violations", "warnings")]


def test_a_supply_or_ground_pin_wired_to_nothing_fails(work):
    """Mistake caught: a chip's VDD or second GND left open, or on a label nothing else has, said by nobody (ERC is quiet about
    one marked no-connect)."""
    rest = {"SDA": ["U1.3"], "SCL": ["U1.4"], "CS": ["U1.2"], "AD": ["U1.5"]}
    ok = {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1", "U1.7"], **rest}
    assert _opened(work, ok) == [[], []]
    for nc in ((), ("U1.8", "U1.7")):
        assert _opened(work, {"+3V3": ["U1.6"], "GND": ["U1.1"], **rest}, nc) == [["U1.7", "U1.8"], []], nc
    assert _opened(work, {**ok, "+3V3": ["U1.6"], "SENS_PWR": ["U1.8"]}) == [["U1.8"], []]


def test_supply_pins_left_open_on_purpose_do_not_fail(work):
    """The boards the check above must leave alone: a part not fitted, a no-connect pin, a spare supply marked no-connect,
    a unit that is not used, pins the symbol joins, a module's spare grounds."""
    half = {"+3V3": ["U1.6"], "GND": ["U1.1"]}
    assert _opened(work, half, ("U1.8", "U1.7"), edit=lambda t: t.replace("(dnp no)", "(dnp yes)")) == [[], []]
    join = lambda t: t.replace('(symbol "Sensor:BME280"', '(symbol "Sensor:BME280" (jumper_pin_groups ("1" "7") ("6" "8"))', 1)  # noqa: E731
    assert _opened(work, half, ("U1.8", "U1.7"), edit=join) == [[], []]
    vbat = lambda t: t.replace('(name "VDD"', '(name "VBAT"')  # noqa: E731
    assert _opened(work, {**half, "GND": ["U1.1", "U1.7"]}, ("U1.8",), edit=vbat) == [[], ["U1.8"]]
    assert _opened(work, {**half, "GND": ["U1.1", "U1.7"]}, edit=vbat) == [["U1.8"], []]          # not marked: forgotten
    module = lambda t: t.replace("Sensor:BME280", "MCU_Module:BME280")  # noqa: E731
    assert _opened(work, {"+3V3": ["U1.6", "U1.8"], "GND": ["U1.1"]}, ("U1.7",), edit=module) == [[], ["U1.7"]]
    amp = ("Amplifier_Operational:LM358", "LM358")
    assert _opened(work, {"+5V": ["U1.8"], "GND": ["U1.4"], "A": ["U1.1", "U1.2"], "B": ["U1.3"]}, part=amp) == [[], []]
''')
