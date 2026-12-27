"""Run fw/tick.c on Renode models: SysTick at the reset core clock gives one interrupt per millisecond of
emulated time; on chips with a clock change (SWITCH), still one per millisecond after it. The reset clock and
the clock change are the reference manual's, cited per chip below; the firmware is told them as ST's HAL
would be (SystemCoreClock), and Renode's time is the chip's time, so the tick count must match it.
PLANT=1 also runs each model with planted faults: (a) the NVIC's systickFrequency doubled; (b) on a chip
with a clock change, the RCC's link to the NVIC removed (the SysTick no longer follows the clock). Each
planted run must fail where the model has what it removes.
usage: RENODE=<renode binary> [PLANT=1] python -I tick_run.py <out dir> <name>=<repl> ..."""
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G  # noqa: E402
RENODE = os.environ.get("RENODE", "renode")

CHIPS = {
    # STM32F4 (RM0090 6.2): "After a system reset, the HSI oscillator is selected as the system clock"; "The HSI
    # clock signal is generated from an internal 16 MHz RC oscillator"; AHB prescaler 1 at reset (RCC_CFGR 0).
    "stm32f4": ("cortex-m4", 0x08000000, 0x100000, 0x20000000, 0x20000, 16000000, ""),
    # STM32F7 (RM0385 5.2): HSI, 16 MHz, as on the F4.
    "stm32f746": ("cortex-m7", 0x08000000, 0x100000, 0x20010000, 0x40000, 16000000, ""),
    # STM32F103 (RM0008 7.2): "After a system reset, the HSI oscillator is selected as system clock"; "internal
    # 8 MHz RC Oscillator".
    "stm32f103": ("cortex-m3", 0x08000000, 0x80000, 0x20000000, 0x10000, 8000000, ""),
    # STM32G4 (RM0440 7.2): "After a system reset, the HSI16 oscillator is selected as system clock"; 16 MHz.
    "stm32g431": ("cortex-m4", 0x08000000, 0x20000, 0x20000000, 0x5800, 16000000, ""),
    # STM32C0 (RM0490 6.2): "Upon system reset, the HSISYS clock derived from HSI48 oscillator is selected as
    # system clock"; HSI48 is 48 MHz; RCC_CR HSIDIV "010: 4 (reset value)": 12 MHz.
    "stm32c011": ("cortex-m0plus", 0x08000000, 0x8000, 0x20000000, 0x1800, 12000000, ""),
    # STM32L1 (RM0038 6.2): "MSI is used as system clock source after startup from Reset"; MSIRANGE "range 5
    # around 2.097 MHz (reset value)".
    "stm32l151": ("cortex-m3", 0x08000000, 0x40000, 0x20000000, 0x8000, 2097000, ""),
    # STM32L0 (RM0367 7.2, 7.3.2): MSI at reset, MSIRANGE range 5 around 2.097 MHz. Clock change: RCC_ICSCR
    # (RCC 0x40021000 + 0x04) MSIRANGE[2:0] bits 15:13 = 110, "range 6 around 4.194 MHz".
    "stm32l071": ("cortex-m0plus", 0x08000000, 0x20000, 0x20000000, 0x5000, 2097000,
                  "-DSW_REG=0x40021004u -DSW_MASK=0xE000u -DSW_VAL=0xC000u -DCLK2_HZ=4194000u"),
    # STM32H7 (RM0433 8.5.6, 8.7.6): "After a system reset, the HSI is selected as system clock"; "hsi(_ker)_ck =
    # 64 MHz (default after reset)"; D1CPRE "sys_ck not divided (default after reset)". Clock change: RCC_D1CFGR
    # (RCC 0x58024400 + 0x018) D1CPRE[3:0] bits 11:8 = 1000, "sys_ck divided by 2": 32 MHz. SysTick counts
    # the CPU clock (RM0433 19.1.1).
    "stm32h7": ("cortex-m7", 0x08000000, 0x100000, 0x24000000, 0x80000, 64000000,
                "-DSW_REG=0x58024418u -DSW_MASK=0xF00u -DSW_VAL=0x800u -DCLK2_HZ=32000000u"),
}
FIRST, REST = 0.05, 0.25         # seconds of emulated time: read after the first, and after both
FAMILY = os.environ.get("FAMILY_MEMORY")   # =1: the memory familychips.json puts in its models (16 KB flash at
                                           # 0x08000000, 8 KB SRAM at 0x20000000), not the chip's own


def chip(name):
    cpu, cb, cs, rb, rs, hz, defs = CHIPS[name]
    return (cpu, 0x08000000, 0x4000, 0x20000000, 0x2000, hz, defs) if FAMILY else CHIPS[name]


def build(name, out):
    cpu, cb, cs, rb, rs, hz, defs = chip(name)
    out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    elf = out / "tick.elf"
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", f"-DCLK_HZ={hz}u", *defs.split(),
                    "-T", str(out / "link.ld"), "-o", str(elf), str(HERE / "tick.c"), "-lgcc"], check=True)
    return elf


def near(got, want):
    return abs(got - want) <= 2 + 0.02 * want


def run(name, repl, outdir):
    cpu, cb, cs, rb, rs, hz, defs = chip(name)
    out = pathlib.Path(outdir) / name
    elf = build(name, out)
    reads = lambda tag: "; ".join(f'echo "{tag}{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}'
                                  for i in range(3))
    script = ("".join(f"include @{n}; " for n in G.needs(repl)) +
              f"mach create; machine LoadPlatformDescription @{repl}; sysbus LoadELF @{elf}; "
              f'cpu VectorTableOffset {hex(cb)}; logLevel 3; emulation RunFor "{FIRST}"; {reads("A")}; '
              f'emulation RunFor "{REST}"; {reads("B")}; quit')
    p = subprocess.run(["timeout", "600", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    vals, lines = {}, p.stdout.splitlines()
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"\s*([AB])(\d)\s*", ln)
        if m:
            v = next((re.search(r"0x[0-9A-Fa-f]+", x) for x in lines[i + 1:i + 4] if re.search(r"0x[0-9A-Fa-f]+", x)), None)
            if v:
                vals[m.group(1) + m.group(2)] = int(v.group(0), 16)
    ms1, total = round(FIRST * 1000), round((FIRST + REST) * 1000)
    got = {"booted": vals.get("A0") == 0xD0D0, "ticks_first": vals.get("A1", 0),
           "ticks_before_change": vals.get("B1", 0), "ticks_after_change": vals.get("B2", 0)}
    ok = got["booted"]
    verdict = {f"{ms1} ticks in {ms1} ms at the reset clock ({hz} Hz)": ok and near(got["ticks_first"], ms1)}
    if "SW_REG" in defs:
        verdict[f"{total - 100} ticks in the {total - 100} ms after the clock change"] = \
            ok and got["ticks_before_change"] == 100 and near(got["ticks_after_change"], total - 100)
    else:
        verdict[f"{total} ticks in {total} ms"] = ok and near(got["ticks_before_change"], total)
    errs = sorted(set(re.findall(r"(?:error|Error)[^\n]{0,160}", p.stdout + p.stderr)))[:5]
    return got, verdict, errs


def plants(name, repl, outdir):
    """[(label, planted repl)]: the NVIC's systickFrequency doubled, unless the RCC is linked to the NVIC (the
    RCC then sets the frequency at reset, and the value is never used); on a chip with a clock change, the
    RCC's reference to the NVIC removed. Only the faults the model has a target for."""
    text, out = pathlib.Path(repl).read_text(), []
    r = re.search(r"^rcc\b[^\n]*\n((?:[ \t]+[^\n]*\n)*)", text, re.M)
    linked = bool(r and re.search(r"^[ \t]+(?:systick|nvic):\s*nvic\s*$", r.group(1), re.M))
    m = not linked and re.search(r"^(nvic\b[^\n]*\n(?:[ \t]+[^\n]*\n)*?[ \t]+systickFrequency:\s*)([\d_]+)", text, re.M)
    if m:
        out.append(("systickFrequency doubled",
                    text[:m.start(2)] + str(2 * int(m.group(2).replace("_", ""))) + text[m.end(2):]))
    if "SW_REG" in CHIPS[name][6]:
        body = r and re.sub(r"^[ \t]+(?:systick|nvic):\s*nvic\s*\n", "", r.group(1), flags=re.M)
        if r and body != r.group(1):
            out.append(("rcc's link to the nvic removed", text[:r.start(1)] + body + text[r.end(1):]))
    res = []
    for i, (label, t) in enumerate(out):
        p = pathlib.Path(outdir) / f"{name}.planted{i}.repl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t)
        res.append((label, p))
    return res


def show(v):
    return {k: "passed" if x else "FAILED" for k, x in v.items()}


if __name__ == "__main__":
    outdir = sys.argv[1]
    for arg in sys.argv[2:]:
        name, repl = arg.split("=", 1)
        got, verdict, errs = run(name, repl, outdir)
        print(name, repl, got, show(verdict), errs)
        if os.environ.get("PLANT"):
            ps = plants(name, repl, outdir)
            if not ps:
                print("  planted: n/a (no systickFrequency, no rcc link to the nvic)")
            for label, bad in ps:
                got, verdict, _ = run(name, str(bad), pathlib.Path(outdir) / "planted")
                caught = got["booted"] and not all(verdict.values())
                print(f"  planted ({label}): {'caught' if caught else 'MISSED'}", got, show(verdict))
