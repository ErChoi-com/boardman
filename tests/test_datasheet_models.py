"""Each shipped register table's Renode model answers as its datasheet says the part does: reset
values, read-only registers that ignore writes, the temperature / voltage encodings, which bits a
write reaches, and where the register pointer goes after an access.

The tables in kicad_mcp/data/register_tables/ were written from the manufacturers' datasheets (the
link in each); a table that looks right but models the part wrongly (a 9-bit encoding for an 11-bit
part, a read-only bit left writable, a lost reset value, auto-increment on a part that keeps its
pointer) shows here as a byte that differs from the datasheet. Every expected value cites its
datasheet page (NXP's LM75B, whose PDF could not be downloaded, its table or section). All models run
in one headless Renode session (Renode from $RENODE or PATH, as in the server), on the stm32f4
platform's I2C1-3 and SPI1. What the tables cannot model (alerts,
saturation at the top of a range, conversion timing, computed registers) is listed in docs/register-tables.md.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from kicad_mcp.datasheets import register_check as RC
from kicad_mcp.datasheets import renode_stub as RS

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))
from common import renode_cmd, renode_root  # noqa: E402
from quality import properties as P  # noqa: E402

TABLES = ROOT / "kicad_mcp" / "data" / "register_tables"
PLATFORM = "platforms/cpus/stm32f4.repl"
PARENT = {"lm75": "i2c1", "tmp102": "i2c2", "lm75b": "i2c3", "ina219": "i2c1", "tca9555": "i2c1", "mcp9808": "i2c1",
          "lis3dh": "spi1"}
TIMEOUT_S = 300
MARK = "@@"
END = "-"                           # marks the end of a check's read
READ = 0x80                         # LIS3DH: RW bit of the SPI command byte
MS = 0x40                           # LIS3DH: auto-increment bit of the SPI command byte
TREE_GAP = 40                       # chars of tree drawing between "name (Class)" and "Address:" in `peripherals`

# (table, check, steps, expected bytes of the last read, datasheet page or table / section) -- steps:
#   ("w", b...) I2C write transaction (pointer, data...); ("r", n) I2C read of n bytes;
#   ("x", b...) SPI transfer (command, data...): the bytes it returns after the command count as a read;
#   ("set", property, value) the model's input (temperature, voltage).
CHECKS = [
    # TI LM75B (SNIS153D): 9-bit, 0.5 C per count; THYST 75 C, TOS 80 C; pointer latched
    ("lm75", "conf_reset", [("w", 1), ("r", 1)], [0x00], 16),
    ("lm75", "thyst_reset", [("w", 2), ("r", 2)], [0x4B, 0x00], 17),
    ("lm75", "tos_reset", [("w", 3), ("r", 2)], [0x50, 0x00], 17),
    ("lm75", "temp_30p125_9bit", [("set", "Temperature", 30.125), ("w", 0), ("r", 2)], [0x1E, 0x00], 16),  # 1 LSB = 0.5 C
    ("lm75", "temp_125", [("set", "Temperature", 125), ("w", 0), ("r", 2)], [0x7D, 0x00], 14),       # 0FAh
    ("lm75", "temp_m0p5", [("set", "Temperature", -0.5), ("w", 0), ("r", 2)], [0xFF, 0x80], 14),    # 1FFh
    ("lm75", "temp_m55", [("set", "Temperature", -55), ("w", 0), ("r", 2)], [0xC9, 0x00], 14),      # 192h
    ("lm75", "temp_read_only", [("set", "Temperature", 25), ("w", 0, 0x12, 0x34), ("w", 0), ("r", 2)], [0x19, 0x00], 16),
    ("lm75", "pointer_latched", [("w", 3), ("r", 2), ("r", 2)], [0x50, 0x00], 15),
    # NXP LM75B (rev 6.1): 11-bit, 0.125 C per count in D15..D5 (Table 9, examples Table 10); Tos / Thyst
    # 9-bit (7.4.4); POR Table 5; the pointer is kept (7.4.1). Values that tell 11 bits from TI's 9.
    ("lm75b", "conf_reset", [("w", 1), ("r", 1)], [0x00], "Table 5"),
    ("lm75b", "thyst_reset", [("w", 2), ("r", 2)], [0x4B, 0x00], "Table 5"),
    ("lm75b", "tos_reset", [("w", 3), ("r", 2)], [0x50, 0x00], "Table 5"),
    ("lm75b", "temp_126p125", [("set", "Temperature", 126.125), ("w", 0), ("r", 2)], [0x7E, 0x20], "Table 10"),  # 3F1h
    ("lm75b", "temp_0p125", [("set", "Temperature", 0.125), ("w", 0), ("r", 2)], [0x00, 0x20], "Table 10"),     # 001h
    ("lm75b", "temp_m0p125", [("set", "Temperature", -0.125), ("w", 0), ("r", 2)], [0xFF, 0xE0], "Table 10"),   # 7FFh
    ("lm75b", "temp_m54p875", [("set", "Temperature", -54.875), ("w", 0), ("r", 2)], [0xC9, 0x20], "Table 10"),  # 649h
    ("lm75b", "temp_read_only", [("set", "Temperature", 25), ("w", 0, 0x12, 0x34), ("w", 0), ("r", 2)], [0x19, 0x00],
     "Table 5"),
    ("lm75b", "thyst_9_bits", [("w", 2, 0xFF, 0xFF), ("w", 2), ("r", 2)], [0xFF, 0x80], "7.4.4"),
    ("lm75b", "pointer_latched", [("w", 3), ("r", 2), ("r", 2)], [0x50, 0x00], "7.4.1"),
    # TI TMP102 (SBOS397I): 12-bit left-justified, 0.0625 C per count; R1/R0 and AL read-only
    ("tmp102", "config_reset", [("w", 1), ("r", 2)], [0x60, 0xA0], 17),
    ("tmp102", "tlow_reset", [("w", 2), ("r", 2)], [0x4B, 0x00], 19),
    ("tmp102", "thigh_reset", [("w", 3), ("r", 2)], [0x50, 0x00], 19),
    ("tmp102", "temp_25", [("set", "Temperature", 25), ("w", 0), ("r", 2)], [0x19, 0x00], 9),        # 190h
    ("tmp102", "temp_m25", [("set", "Temperature", -25), ("w", 0), ("r", 2)], [0xE7, 0x00], 9),      # E70h
    ("tmp102", "temp_0p0625", [("set", "Temperature", 0.0625), ("w", 0), ("r", 2)], [0x00, 0x10], 9),  # 001h
    ("tmp102", "temp_127p9375", [("set", "Temperature", 127.9375), ("w", 0), ("r", 2)], [0x7F, 0xF0], 9),
    ("tmp102", "temp_read_only", [("set", "Temperature", 25), ("w", 0, 0, 0), ("w", 0), ("r", 2)], [0x19, 0x00], 17),
    ("tmp102", "config_r_al_read_only", [("w", 1, 0, 0), ("w", 1), ("r", 2)], [0x60, 0x20], 18),
    ("tmp102", "pointer_kept", [("w", 3), ("r", 2), ("r", 2)], [0x50, 0x00], 11),
    # TI INA219 (SBOS448G): shunt 10 uV per count, bus 4 mV per count in bits 15:3; FS0 void
    ("ina219", "config_reset", [("w", 0), ("r", 2)], [0x39, 0x9F], 19),
    ("ina219", "calibration_reset", [("w", 5), ("r", 2)], [0x00, 0x00], 18),
    ("ina219", "shunt_p320mv", [("set", "ShuntVoltage", 0.32), ("w", 1), ("r", 2)], [0x7D, 0x00], 21),
    ("ina219", "shunt_m320mv", [("set", "ShuntVoltage", -0.32), ("w", 1), ("r", 2)], [0x83, 0x00], 21),
    ("ina219", "bus_32v", [("set", "BusVoltage", 32), ("w", 2), ("r", 2)], [0xFA, 0x02], 23),           # 1F40h << 3 | CNVR
    ("ina219", "rst_resets_every_register", [("w", 5, 0x10, 0x00), ("w", 0, 0x80, 0x00), ("w", 5), ("r", 2)], [0x00, 0x00], 19),
    ("ina219", "rst_clears_itself", [("w", 0, 0x80, 0x00), ("w", 0), ("r", 2)], [0x39, 0x9F], 19),
    ("ina219", "shunt_read_only", [("set", "ShuntVoltage", 0), ("w", 1, 0x12, 0x34), ("w", 1), ("r", 2)], [0x00, 0x00], 18),
    ("ina219", "calibration_fs0_void", [("w", 5, 0xFF, 0xFF), ("w", 5), ("r", 2)], [0xFF, 0xFE], 24),
    ("ina219", "pointer_kept", [("w", 0), ("r", 2), ("r", 2)], [0x39, 0x9F], 15),
    # its worked example, Table 8: 20 mV over the shunt, 11.98 V, calibration 5000h: 10 A at 1 mA a bit, 119.8 W at 20 mW a bit
    ("ina219", "example_current", [("set", "ShuntVoltage", 0.02), ("set", "BusVoltage", 11.98), ("w", 5, 0x50, 0x00), ("w", 4), ("r", 2)], [0x27, 0x10], "Table 8"),
    ("ina219", "example_power", [("w", 3), ("r", 2)], [0x17, 0x66], "Table 8"),
    ("ina219", "shunt_stops_at_pg", [("set", "ShuntVoltage", 0.1), ("w", 0, 0x21, 0x9F), ("w", 1), ("r", 2)], [0x0F, 0xA0], "Table 4"),   # PG = /1: 40 mV
    ("ina219", "overflow_flag", [("w", 0, 0x39, 0x9F), ("w", 5, 0xFF, 0xFE), ("w", 2), ("r", 2)], [0x5D, 0x9B], 23),
    # TI TCA9555 (SCPS200E): outputs and configuration 1s, polarity 0s at reset; input ports read-only
    ("tca9555", "output_reset", [("w", 2), ("r", 2)], [0xFF, 0xFF], 24),
    ("tca9555", "polarity_reset", [("w", 4), ("r", 2)], [0x00, 0x00], 24),
    ("tca9555", "configuration_reset", [("w", 6), ("r", 2)], [0xFF, 0xFF], 24),
    ("tca9555", "input_read_only", [("w", 0, 0x55), ("w", 0), ("r", 1)], [0xFF], 24),
    ("tca9555", "inputs_follow_the_pins", [("set", "Port1", 0x3C), ("w", 1), ("r", 1)], [0x3C], 23),
    ("tca9555", "output_pair_write", [("w", 2, 0xAA, 0x55), ("w", 2), ("r", 2)], [0xAA, 0x55], 21),
    ("tca9555", "an_output_reads_back", [("w", 6, 0xF0), ("w", 0), ("r", 1)], [0xFA], 23),                # low half out: A of AAh; high half in: 1s
    ("tca9555", "polarity_turns_inputs", [("w", 4, 0xFF), ("w", 0), ("r", 1)], [0x05], 24),
    # Microchip MCP9808 (DS20005095B): TA 13-bit two's complement, 0.0625 C per count; POR Table 5-3
    ("mcp9808", "config_reset", [("w", 1), ("r", 2)], [0x00, 0x00], 33),
    ("mcp9808", "manufacturer_id", [("w", 6), ("r", 2)], [0x00, 0x54], 33),
    ("mcp9808", "device_id", [("w", 7), ("r", 2)], [0x04, 0x00], 33),
    ("mcp9808", "resolution_reset", [("w", 8), ("r", 1)], [0x03], 33),
    # bits 15:13 on top: the three limits are 0 C after power-up, so 25 C is over two of them and -25 C under the third (p24)
    ("mcp9808", "ta_25", [("set", "Temperature", 25), ("w", 5), ("r", 2)], [0xC1, 0x90], 25),
    ("mcp9808", "ta_m25", [("set", "Temperature", -25), ("w", 5), ("r", 2)], [0x3E, 0x70], 25),
    ("mcp9808", "manufacturer_id_read_only", [("w", 6, 0, 0), ("w", 6), ("r", 2)], [0x00, 0x54], 27),
    ("mcp9808", "tupper_bits_12_to_2", [("w", 2, 0xFF, 0xFF), ("w", 2), ("r", 2)], [0x1F, 0xFC], 22),
    ("mcp9808", "resolution_bits_1_0", [("w", 8, 0xFF), ("w", 8), ("r", 1)], [0x03], 29),
    ("mcp9808", "ta_over_tupper", [("w", 4, 0x05, 0x00), ("w", 2, 0x01, 0xE0), ("set", "Temperature", 31), ("w", 5), ("r", 2)], [0x41, 0xF0], 24),   # 80 and 30 C
    ("mcp9808", "interrupt_clear_reads_0", [("w", 1, 0x00, 0x20), ("w", 1), ("r", 2)], [0x00, 0x00], 19),
    ("mcp9808", "pointer_kept", [("w", 6), ("r", 2), ("r", 2)], [0x00, 0x54], 13),
    # ST LIS3DH (DocID17530 Rev 2), SPI: command = RW | MS | address
    ("lis3dh", "who_am_i", [("x", READ | 0x0F, 0)], [0x33], 34),
    ("lis3dh", "ctrl_reg0_reset", [("x", READ | 0x1E, 0)], [0x10], 31),
    ("lis3dh", "ctrl_reg1_reset", [("x", READ | 0x20, 0)], [0x07], 31),
    ("lis3dh", "who_am_i_read_only", [("x", 0x0F, 0), ("x", READ | 0x0F, 0)], [0x33], 31),
    ("lis3dh", "ms_writes_then_reads_on", [("x", MS | 0x20, 0x57, 0x01), ("x", READ | MS | 0x20, 0, 0)], [0x57, 0x01], 27),
    ("lis3dh", "without_ms_it_stays", [("x", READ | 0x20, 0, 0)], [0x57, 0x57], 27),
    ("lis3dh", "data_ready", [("x", READ | 0x27, 0)], [0x0F], 40),
    ("lis3dh", "one_g_10_bits", [("x", READ | MS | 0x2C, 0, 0)], [0x80, 0x3E], "Table 4"),                # 250 digits of 4 mg, left-justified
    ("lis3dh", "m0p35_g_high_resolution", [("x", 0x23, 0x08), ("set", "AccelerationX", -0.35), ("x", READ | MS | 0x28, 0, 0)], [0x20, 0xEA], "Table 4"),
    ("lis3dh", "two_g_at_16_g", [("x", 0x23, 0x38), ("set", "AccelerationY", 2), ("x", READ | MS | 0x2A, 0, 0)], [0x70, 0x0A], "Table 4"),    # 167 of 12 mg
    ("lis3dh", "stops_at_full_scale", [("x", 0x23, 0x08), ("set", "AccelerationY", 3), ("x", READ | MS | 0x2A, 0, 0)], [0xF0, 0x7F], "Table 4"),
    ("lis3dh", "boot_clears_itself", [("x", 0x24, 0x80), ("x", READ | 0x24, 0)], [0x00], 38),
]


def _script(models, out):
    """The Renode script (checks marked MARK<label>) and the instance per table."""
    lines, dev = [], {}
    for name, g in models.items():
        lines.append("include @" + Path(g["include"]).as_posix())
        dev[name] = f"sysbus.{PARENT[name]}.{g['instance']}"
    lines += ["mach create", "logLevel 3", "machine LoadPlatformDescription @" + PLATFORM]   # errors only: a
    # warning (a write to a read-only register) is logged from another thread and can land in a read's line
    lines += ["machine LoadPlatformDescription @" + Path(g["repl"]).as_posix() for g in models.values()]
    lines.append("peripherals")
    for name, label, steps, _, _ in CHECKS:
        d = dev[name]
        for i, (op, *a) in enumerate(steps):
            last = i == len(steps) - 1
            mark = [f'echo "{MARK}{name}.{label}"'] if last else []
            end = [f'echo "{MARK}{END}"'] if last else []
            if op == "set":
                lines.append(f"{d} {a[0]} {a[1]}")
            elif op == "w":
                lines += [f"{d} Write [{', '.join(f'0x{b:02X}' for b in a)}]", f"{d} FinishTransmission"]
            elif op == "r":
                lines += mark + [f"{d} Read {a[0]}"] + end
            else:                                   # "x": SPI command byte, then data bytes
                lines.append(f"{d} Transmit 0x{a[0]:02X}")
                lines += mark + [f"{d} Transmit 0x{b:02X}" for b in a[1:]] + end + [f"{d} FinishTransmission"]
    path = out / "check.resc"
    path.write_text("\n".join(lines + ["quit"]) + "\n", encoding="utf-8")
    return path


def _results(log):
    """label -> the bytes Renode printed after its marker (log lines dropped)."""
    out, cur = {}, None
    for ln in log.splitlines():
        m = re.search(re.escape(MARK) + r"(\S+)", ln)
        if m:
            cur = None if m.group(1) == END else m.group(1)
            if cur:
                out[cur] = []
        elif cur and not re.search(r"\[(NOISY|DEBUG|INFO|WARNING|ERROR)\]", ln):
            out[cur] += [int(h, 16) for h in re.findall(r"\b0x([0-9A-Fa-f]{1,2})\b", ln)]
    return out


def _shipped():
    """name -> the shipped table's JSON, for each model checked."""
    return {n: json.loads((TABLES / f"{n}.json").read_text(encoding="utf-8")) for n in PARENT}


def _run(work, tables):
    """Generate each table's model in work, run every check in one Renode session: (models, log)."""
    models = {}
    for n, t in tables.items():
        path = work / f"{n}.json"
        path.write_text(json.dumps(t), encoding="utf-8")
        models[n] = RS.generate(str(path), str(work), PARENT[n])
    root = renode_root()
    p = subprocess.run(renode_cmd(root) + ["--disable-gui", "--console", "--plain", "-e",
                                           "include @" + _script(models, work).as_posix()],
                       cwd=root, capture_output=True, text=True, timeout=TIMEOUT_S)
    return models, p.stdout + p.stderr


def _wrong(work, tables):
    """The checks whose bytes differ from the datasheet's, and the models not on their address."""
    models, log = _run(work, tables)
    got = _results(log)
    bad = [f"{n}.{lbl} (datasheet {f'p{page}' if isinstance(page, int) else page}): want {[hex(b) for b in want]}, got "
           f"{[hex(b) for b in got.get(f'{n}.{lbl}', [])] or 'nothing'}"
           for n, lbl, _, want, page in CHECKS if got.get(f"{n}.{lbl}") != want]
    for n, g in models.items():
        t = RS.load(str(work / f"{n}.json"))
        if t["bus"] == "i2c" and not re.search(rf"{g['instance']} \({RS.class_name(t)}\)[^:]{{0,{TREE_GAP}}}"
                                               rf"Address: {RS.num(t['i2c_address'])}\b", log):
            bad.append(f"{n}: not attached at {t['i2c_address']}")
    return bad, log


def test_models_answer_as_their_datasheets_say(work):
    """Every check's last read gives the bytes its datasheet page gives, and each model sits on its
    bus at the table's address. Catches: a wrong reset value, a read-only register or bit that takes
    a write, a wrong count-per-unit or shift (9- vs 11-bit, 12-bit left-justified), a void bit made
    writable, a pointer that moves on a part that keeps it, a model that does not compile or attach."""
    bad, log = _wrong(work, _shipped())
    assert not bad, "\n".join(bad) + "\n" + log[-3000:]


# one mistake per table, and the check that must catch it
MISTAKES = {
    "lm75": (lambda t: (t["hooks"][0].update(counts_per_unit=8, shift=5),                           # LM75B's 11 bits
                        t["registers"][0]["fields"][0].update(lsb=5, width=11)), "lm75.temp_30p125_9bit"),
    "lm75b": (lambda t: t["hooks"][0].update(counts_per_unit=2, shift=7), "lm75b.temp_0p125"),        # TI's 9 bits
    "tmp102": (lambda t: t.update(auto_increment=True), "tmp102.pointer_kept"),
    "ina219": (lambda t: t["registers"][5]["fields"][1].update(access="rw"), "ina219.calibration_fs0_void"),
    "tca9555": (lambda t: t["registers"][2].update(reset=0), "tca9555.output_reset"),
    "mcp9808": (lambda t: t["registers"][6].update(access="rw"), "mcp9808.manufacturer_id_read_only"),
    "lis3dh": (lambda t: t["registers"][7].update(reset="0x32"), "lis3dh.who_am_i"),
}


def test_the_checks_catch_a_wrong_table(work):
    """The Renode checks fail, naming the check, when a table carries a plausible mistake: an 11-bit
    encoding on the 9-bit LM75 and a 9-bit one on NXP's 11-bit LM75B, auto-increment on the TMP102, the INA219's void FS0 made writable, a
    lost TCA9555 reset value, a writable MCP9808 ID, a wrong LIS3DH WHO_AM_I. Catches a check
    harness that passes whatever the model answers (markers not parsed, every read empty)."""
    runs = iter(("ok", "broken"))

    def check(tables):
        d = work / next(runs)
        d.mkdir()
        bad, _ = _wrong(d, tables)
        assert not bad, "\n".join(bad)

    def break_it(tables):
        for n, (mistake, _) in MISTAKES.items():
            mistake(tables[n])

    P.catches(check, lambda rng: _shipped(), break_it=break_it,
              named=lambda _: [label for _, label in MISTAKES.values()], seeds=range(1))


def test_every_shipped_table_cites_a_manufacturer_datasheet():
    """Every shipped table links its datasheet on the manufacturer's own site (not a distributor or
    aggregator), and every register cites its page unless the table says why none can (no_pages);
    every shipped table has its Renode checks here. Catches: a distributor link, an empty link, a
    register added without its page, a table left out of the Renode checks."""
    for p in sorted(TABLES.glob("*.json")):
        t = RS.load(str(p))
        assert RC.datasheet_host(t["datasheet"])["manufacturer"], (p.name, t["datasheet"])
        assert t.get("no_pages") or all(isinstance(r.get("page"), int) for r in t["registers"]), p.name
        assert p.stem in PARENT and p.stem in {n for n, *_ in CHECKS}, p.name
