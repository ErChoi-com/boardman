"""boardman's BME280 in Renode reads as a real one would: Bosch's compensation of its registers gives the values that were set.

Renode's own class has the pressure in steps of several kPa, and 101.325 kPa read as 51 562 Pa: useless for a weather station or an altimeter,
and nothing said so. The compensation here is the integer code of Bosch's datasheet (BST-BME280-DS002, 4.2.3), which firmware uses; the
model works the other way round, from the floating point formulas of 8.1.
"""
from __future__ import annotations

import json
import random

from kicad_mcp.sim import firmware as F
from kicad_mcp.sim.backend_renode import Renode
from kicad_mcp.sim.renode_parts import DATA, MENDED
from fw_boards import board


def _signed(v: int, bits: int) -> int:
    return v - (1 << bits) if v >> bits - 1 else v


def _idiv(a: int, b: int) -> int:
    """C's division, towards 0."""
    return abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)


def compensated(r: dict) -> tuple[float, float, float]:
    """(C, Pa, % humidity) from the registers {address: byte}, by the datasheet's BME280_compensate_T_int32, _P_int64 and _H_int32."""
    word = lambda a: r[a] | r[a + 1] << 8  # noqa: E731
    t1, p1 = word(0x88), word(0x8E)
    t2, t3 = (_signed(word(a), 16) for a in (0x8A, 0x8C))
    p2, p3, p4, p5, p6, p7, p8, p9 = (_signed(word(a), 16) for a in range(0x90, 0xA0, 2))
    h1, h2, h3, h6 = r[0xA1], _signed(word(0xE1), 16), r[0xE3], _signed(r[0xE7], 8)
    h4, h5 = _signed(r[0xE4] << 4 | r[0xE5] & 15, 12), _signed(r[0xE6] << 4 | r[0xE5] >> 4, 12)
    raw_p, raw_t = (r[a] << 12 | r[a + 1] << 4 | r[a + 2] >> 4 for a in (0xF7, 0xFA))
    raw_h = r[0xFD] << 8 | r[0xFE]
    v1 = (((raw_t >> 3) - (t1 << 1)) * t2) >> 11
    v2 = (((((raw_t >> 4) - t1) * ((raw_t >> 4) - t1)) >> 12) * t3) >> 14
    fine = v1 + v2
    t = (fine * 5 + 128) >> 8
    v1 = fine - 128000
    v2 = v1 * v1 * p6 + ((v1 * p5) << 17) + (p4 << 35)
    v1 = ((v1 * v1 * p3) >> 8) + ((v1 * p2) << 12)
    v1 = (((1 << 47) + v1) * p1) >> 33
    p = _idiv((((1048576 - raw_p) << 31) - v2) * 3125, v1)
    p = ((p + ((p9 * (p >> 13) * (p >> 13)) >> 25) + ((p8 * p) >> 19)) >> 8) + (p7 << 4)
    x = fine - 76800
    x = ((((raw_h << 14) - (h4 << 20) - h5 * x) + 16384) >> 15) * (((((((x * h6) >> 10) * (((x * h3) >> 11) + 32768)) >> 10) + 2097152) * h2 + 8192) >> 14)
    x -= ((((x >> 15) * (x >> 15)) >> 7) * h1) >> 4
    return t / 100, p / 256, (min(max(x, 0), 419430400) >> 12) / 1024


def test_what_is_set_is_what_firmware_works_out():
    """Over the part's whole range (-40 to 85 C, 30 to 110 kPa), read as a driver reads it, in forced and in normal mode. Tolerances: the datasheet's
    resolution, and for humidity its integer code's own rounding. Catches: Renode's class back in its place, a unit off by ten, a byte order or
    a calibration word at the wrong address, a forced measurement that never ends, a skipped one with a value."""
    rng, cases = random.Random(280), [(25.0, 101.325, 50.0), (-40.0, 30.0, 0.0), (85.0, 110.0, 100.0)]
    cases += [(round(rng.uniform(-40, 85), 2), round(rng.uniform(30, 110), 3), round(rng.uniform(5, 95), 1)) for _ in range(30)]
    r = Renode()
    try:
        r.cmd(f'include @{(DATA.parent / "renode" / MENDED["I2C.BME280"][1]).as_posix().replace(" ", chr(92) + " ")}')
        r.cmd('mach create "m"')
        r.cmd("machine LoadPlatformDescription @platforms/cpus/stm32f072.repl")
        r.cmd('machine LoadPlatformDescriptionFromString "U3: I2C.BoardmanBme280 @ i2c1 0x76"')
        r.py("from System import Array, Byte; p = monitor.Machine['sysbus.i2c1.U3']")
        r.py("w = lambda *b: (p.Write(Array[Byte](list(b))), p.FinishTransmission())")
        read = lambda at, n: json.loads(r.py(f"w({at}); print([int(b) for b in p.Read({n})])").strip().splitlines()[-1])  # noqa: E731
        fixed = dict(zip(range(0x88, 0xA2), read(0x88, 26))) | dict(zip(range(0xE1, 0xE8), read(0xE1, 7)))
        assert read(0xD0, 1) == [0x60] and read(0xF7, 8) == [0x80, 0, 0, 0x80, 0, 0, 0x80, 0]
        for i, (t, p, h) in enumerate(cases):
            r.cmd(f"sysbus.i2c1.U3 Temperature {t}")
            r.cmd(f"sysbus.i2c1.U3 Pressure {p}")
            r.cmd(f"sysbus.i2c1.U3 Humidity {h}")
            mode = 1 + 2 * (i % 2)                  # forced, normal
            r.py(f"w(0xF2, 1, 0xF4, {0x24 | mode})")
            assert read(0xF4, 1) == [0x24 | (3 if mode == 3 else 0)]
            got = compensated(fixed | dict(zip(range(0xF7, 0xFF), read(0xF7, 8))))
            assert abs(got[0] - t) <= 0.011 and abs(got[1] - p * 1000) <= 1 and abs(got[2] - h) <= 0.1, ((t, p, h), got)
        r.py("w(0xF2, 0, 0xF4, 0x21)")              # pressure and humidity skipped
        assert read(0xF7, 3) == [0x80, 0, 0] and read(0xFD, 2) == [0x80, 0] and read(0xFA, 3) != [0x80, 0, 0]
    finally:
        r.close()


def test_a_board_has_the_mended_one_and_a_wrong_unit_is_an_error(work):
    """Catches: the model never included in the board's script; 1013.25 (hPa) for the kPa it takes going in without a word."""
    sch = board("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", {"SCL": "PB6", "SDA": "PB7"}, {"U3": ("Sensor:BME280", "BME280")},
                {"SCL": "U3.4", "SDA": "U3.3", "GND": "U3.1 U3.5 U3.7", "+3V3": "U3.2 U3.6 U3.8"})
    ex = F.export_renode(sch, str(work / "a"))
    at = {d["ref"]: d for d in ex["attached"]}
    assert (at["U3"]["cls"], at["U3"]["addr"]) == ("I2C.BoardmanBme280", 0x76) and any(c.endswith("BoardmanBme280.cs") for c in ex["includes"]), ex
    from test_run_firmware_faults import _elf
    for kpa, wrong in ((101.325, False), (1013.25, True)):
        out = F.run_firmware(sch, _elf(work, 0x20000100), seconds=0.01, inputs=[{"at": 0, "part": "U3", "set": {"Pressure": kpa}}], out_dir=str(work / "r"))
        log = (work / "r" / "renode.log").read_text(encoding="utf-8", errors="replace")
        assert bool(out["errors"]) is wrong and ("is outside 30 to 110 kPa" in log) is wrong, (kpa, out["errors"])
