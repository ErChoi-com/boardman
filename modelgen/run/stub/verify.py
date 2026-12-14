"""Generate the example stubs (gen/stub_examples, and the LM75 / LM75B tables shipped in
kicad_mcp/data/register_tables) and check them in headless Renode. Usage: python -I run/stub/verify.py"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "gen"))
import stub  # noqa: E402
from common import renode_cmd, renode_root  # noqa: E402

RENODE_DIR = str(renode_root())
OUT = os.path.join(ROOT, "run", "stub", "out")
EX = os.path.join(ROOT, "gen", "stub_examples")
TABLES = os.path.join(ROOT, "..", "kicad_mcp", "data", "register_tables")
MMIO_BASE = 0x50000000
PLATFORM = "platforms/cpus/stm32f4.repl"   # shipped platform providing i2c1 / spi1
I2C_ADDR = 0x48
PTR = {"TEMP": 0, "CONF": 1, "THYST": 2, "TOS": 3}
TIMEOUT_S = 180
MARK = "@@"
TREE_GAP = 40   # max chars of tree drawing between "name (Class)" and its "Address:" line in `peripherals` output


def fwd(p):
    return p.replace("\\", "/")


def run_resc(name, lines):
    path = os.path.join(OUT, name + ".resc")
    open(path, "w").write("\n".join(lines + ["quit"]) + "\n")
    try:
        p = subprocess.run(renode_cmd(RENODE_DIR) + ["--disable-gui", "--console", "--plain", "-e", "include @" + fwd(path)],
                           cwd=RENODE_DIR, capture_output=True, text=True, timeout=TIMEOUT_S)
        log = p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:   # a failed load leaves Renode at its prompt; subprocess.run kills it
        out = e.stdout or ""
        log = (out.decode(errors="replace") if isinstance(out, bytes) else out) + "\nTIMEOUT"
    open(os.path.join(OUT, name + ".log"), "w").write(log)
    return log


def probe(label, cmd):
    return ['echo "%s%s"' % (MARK, label), cmd]


def results(log):
    """Map label -> output lines after its marker (log lines and prompts dropped)."""
    out, cur = {}, None
    for ln in log.splitlines():
        ln = ln.strip()
        m = re.search(re.escape(MARK) + r"(\S+)", ln)
        if m:
            cur = m.group(1)
            continue
        if cur and ln and not ln.startswith(("(", "[0", "[1", "[2")) and ln not in "[]":
            out[cur] = (out.get(cur, "") + " " + ln).strip()
    return out


def check(log, expect):
    res, ok = results(log), True
    for k, want in expect:
        got = res.get(k, "<missing>")
        good = want.lower() in got.lower().replace(" ", "")
        ok &= good
        print("%-4s %-16s want %-20s got %s" % ("OK" if good else "FAIL", k, want, got[:60]))
    return ok


def mmio():
    g = stub.generate(os.path.join(EX, "demo_mmio.json"), OUT, MMIO_BASE)
    a = lambda off: "0x%X" % (MMIO_BASE + off)
    rd = lambda lbl, off: probe(lbl, "sysbus ReadDoubleWord " + a(off))
    lines = ["mach create", "machine LoadPlatformDescription @" + fwd(g["repl"])]
    lines += rd("id_reset", 0) + rd("ctrl_reset", 4) + rd("status_reset", 8) + rd("mixed_reset", 0xC)
    lines += ["sysbus WriteDoubleWord %s 0x12345678" % a(4)] + rd("ctrl_rw", 4)
    lines += ["sysbus WriteDoubleWord %s 0x0" % a(0)] + rd("id_ro", 0)
    lines += ["sysbus WriteDoubleWord %s 0x0F" % a(8)] + rd("status_w1c", 8)
    lines += ["sysbus WriteDoubleWord %s 0xFFFF" % a(0xC)] + rd("mixed_fields", 0xC)
    lines += ["sysbus WriteDoubleWord %s 0xAA" % a(0x10)] + rd("data_wo", 0x10)
    return check(run_resc("mmio", lines), [
        ("id_reset", "0xDEADBEEF"), ("ctrl_reset", "0x00000010"), ("status_reset", "0x000000FF"), ("mixed_reset", "0x00000300"),
        ("ctrl_rw", "0x12345678"), ("id_ro", "0xDEADBEEF"), ("status_w1c", "0x000000F0"), ("mixed_fields", "0x000003FF"),
        ("data_wo", "0x00000000")])


def i2c(example, expect_extra):
    """LM75-family stub on the platform's i2c1 at I2C_ADDR; I2C transaction = Write [ptr(, data..)] + FinishTransmission."""
    g = stub.generate(os.path.join(TABLES, example), OUT)
    dev = "sysbus.i2c1." + g["instance"]
    wr = lambda *b: ["%s Write [%s]" % (dev, ", ".join("0x%02X" % x for x in b)), "%s FinishTransmission" % dev]
    rd = lambda lbl, reg, n: wr(PTR[reg]) + probe(lbl, "%s Read %d" % (dev, n))
    lines = ["include @" + fwd(g["include"]), "mach create", "machine LoadPlatformDescription @" + PLATFORM,
             "machine LoadPlatformDescription @" + fwd(g["repl"])]
    lines += ["peripherals"]
    lines += rd("temp_default", "TEMP", 2) + rd("conf_reset", "CONF", 1) + rd("thyst_reset", "THYST", 2) + rd("tos_reset", "TOS", 2)
    lines += wr(PTR["TOS"], 0x55, 0xFF) + rd("tos_rw_9bit", "TOS", 2)
    lines += wr(PTR["THYST"], 0x3C, 0x80) + rd("thyst_rw", "THYST", 2)
    lines += probe("ptr_kept", "%s Read 2" % dev)          # LM75: read without pointer write reuses last pointer
    lines += wr(PTR["CONF"], 0x1F) + rd("conf_rw", "CONF", 1)
    lines += ["%s Temperature -25" % dev] + rd("temp_m25", "TEMP", 2)
    lines += wr(PTR["TEMP"], 0x12, 0x34) + rd("temp_ro", "TEMP", 2)
    for lbl, val in expect_extra:
        lines += ["%s Temperature %s" % (dev, lbl.split("_", 1)[1].replace("p", "."))] + rd(lbl, "TEMP", 2)
    log = run_resc(g["instance"], lines)
    attached = re.search(r"%s \(%s\)[^:]{0,%d}Address: %d\b" % (g["instance"], os.path.basename(g["code"])[:-3], TREE_GAP, I2C_ADDR), log) is not None
    print("%-4s %-16s %s on i2c1 at 0x%X" % ("OK" if attached else "FAIL", "attached", g["instance"], I2C_ADDR))
    return attached & check(log, [
        ("temp_default", "0x19,0x00"), ("conf_reset", "0x00,"), ("thyst_reset", "0x4B,0x00"), ("tos_reset", "0x50,0x00"),
        ("tos_rw_9bit", "0x55,0x80"), ("thyst_rw", "0x3C,0x80"), ("conf_rw", "0x1F"), ("temp_m25", "0xE7,0x00"),
        ("temp_ro", "0xE7,0x00"), ("ptr_kept", "0x3C,0x80")] + list(expect_extra))


def spi():
    """Same LM75 table on SPI: command byte = read bit | register address."""
    t = json.load(open(os.path.join(TABLES, "lm75.json")))
    t.update(part="LM75SPI", bus="spi")
    t.pop("straps")                                     # I2C address pins: not on the SPI variant
    path = os.path.join(OUT, "lm75spi.json")
    json.dump(t, open(path, "w"), indent=1)
    g = stub.generate(path, OUT)
    dev = "sysbus.spi1." + g["instance"]
    rbit = stub.DEFAULTS["spi_read_bit"]
    tx = lambda lbl, *b: ["%s Transmit 0x%02X" % (dev, b[0])] + sum((probe("%s_%d" % (lbl, i), "%s Transmit 0x%02X" % (dev, x))
                                                                     for i, x in enumerate(b[1:])), []) + ["%s FinishTransmission" % dev]
    lines = ["include @" + fwd(g["include"]), "mach create", "machine LoadPlatformDescription @" + PLATFORM,
             "machine LoadPlatformDescription @" + fwd(g["repl"])]
    lines += tx("tos", rbit | PTR["TOS"], 0, 0) + tx("w", PTR["THYST"], 0x3C, 0x80) + tx("thyst", rbit | PTR["THYST"], 0, 0)
    return check(run_resc("lm75spi", lines), [("tos_0", "0x50"), ("tos_1", "0x00"), ("thyst_0", "0x3C"), ("thyst_1", "0x80")])


if __name__ == "__main__":
    ok = mmio()
    ok &= i2c("lm75.json", [("temp_30p5", "0x1E,0x80"), ("temp_30p125", "0x1E,0x00")])    # 9-bit: 0.5 C steps
    ok &= i2c("lm75b.json", [("temp_30p5", "0x1E,0x80"), ("temp_30p125", "0x1E,0x20")])   # 11-bit: 0.125 C steps
    ok &= spi()
    print("ALL OK" if ok else "FAILURES (see run/stub/out/*.log)")
    sys.exit(0 if ok else 1)
