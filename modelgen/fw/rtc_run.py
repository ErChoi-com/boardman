"""Run fw/rtc.c on Renode models: RTC alarm A through EXTI line 17 (masked: polled, no interrupt; unmasked:
an interrupt with EXTI PR17 set). Every number is the reference manual's, cited per chip below.
PLANT=1 also runs each model with a planted fault: the RTC's link into EXTI line 17 moved to line 18 (and
the EXTI's output 17 with it), so the alarm reaches the wrong line. The planted run must fail.
usage: RENODE=<renode binary> [PLANT=1] python -I rtc_run.py <out dir> <name>=<repl> ..."""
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
    # STM32F4 (RM0090): RTC 0x40002800, EXTI 0x40013C00, PWR 0x40007000 (Table 1); RTC_Alarm IRQ 41 "through
    # EXTI line" (RM0090 Table 62); RCC_APB1ENR 0x40023840 PWREN bit 28 (7.3.13), RCC_BDCR 0x40023870 (7.3.20),
    # RCC_CSR 0x40023874 (7.3.21); RTC_CR 0x08, RTC_ISR 0x0C, RTC_ALRMAR 0x1C, RTC_WPR 0x24 (26.6).
    "stm32f4": ("cortex-m4", 0x08000000, 0x100000, 0x20000000, 0x20000,
                "-DRTC=0x40002800u -DEXTI=0x40013C00u -DALARM_IRQ=41 -DRCC_PWREN=0x40023840u -DRCC_PWREN_BIT=0x10000000u "
                "-DPWR_CR=0x40007000u -DRCC_BDCR=0x40023870u -DRCC_CSR=0x40023874u"),
    # STM32H7 (RM0433): RTC 0x58004000, EXTI 0x58000000, PWR 0x58024800, RCC 0x58024400 (Table 8); RTC_ALARM
    # IRQ 41 (Table 147); PWR_CR1 0x000 DBP bit 8 (6.8.1); RCC_BDCR 0x070 (8.7.26), RCC_CSR 0x074 (8.7.27);
    # EXTI CPUIMR1 0x80, RTSR1 0x00, CPUPR1 0x88 (20.6); RTC registers as on the F4 (46.6).
    "stm32h7": ("cortex-m7", 0x08000000, 0x100000, 0x24000000, 0x80000,
                "-DRTC=0x58004000u -DEXTI=0x58000000u -DEXTI_H7 -DALARM_IRQ=41 -DPWR_CR=0x58024800u "
                "-DRCC_BDCR=0x58024470u -DRCC_CSR=0x58024474u"),
}


def build(name, out):
    cpu, cb, cs, rb, rs, defs = CHIPS[name]
    out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    elf = out / "rtc.elf"
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", *defs.split(), "-T", str(out / "link.ld"),
                    "-o", str(elf), str(HERE / "rtc.c"), "-lgcc"], check=True)
    return elf


def run(name, repl, outdir):
    cpu, cb, cs, rb, rs, _ = CHIPS[name]
    out = pathlib.Path(outdir) / name
    elf = build(name, out)
    reads = "; ".join(f'echo "R{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}' for i in range(5))
    script = ("".join(f"include @{n}; " for n in G.needs(repl)) +
              f"mach create; machine LoadPlatformDescription @{repl}; sysbus LoadELF @{elf}; "
              f'cpu VectorTableOffset {hex(cb)}; cpu PerformanceInMips 1; logLevel 3; '   # the polling loop: cheap
              f'emulation RunFor "5"; {reads}; quit')
    p = subprocess.run(["timeout", "600", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    vals, lines = {}, p.stdout.splitlines()
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"\s*R(\d+)\s*", ln)
        if m:
            v = next((re.search(r"0x[0-9A-Fa-f]+", x) for x in lines[i + 1:i + 4] if re.search(r"0x[0-9A-Fa-f]+", x)), None)
            if v:
                vals[int(m.group(1))] = int(v.group(0), 16)
    got = {"booted": vals.get(0) == 0xD0D0, "polled_masked": vals.get(1, 0), "irq_masked": vals.get(2, 0),
           "irq_unmasked": vals.get(3, 0), "irq_with_pr17": vals.get(4, 0)}
    ok = got["booted"]
    verdict = {"alarm runs (polled twice while masked)": ok and got["polled_masked"] >= 2,
               "no interrupt while EXTI line 17 is masked": ok and got["polled_masked"] >= 2 and got["irq_masked"] == 0,
               "interrupt once unmasked, with EXTI PR17 set": ok and got["irq_unmasked"] >= 1
                                                              and got["irq_with_pr17"] == got["irq_unmasked"]}
    errs = sorted(set(re.findall(r"(?:error|Error)[^\n]{0,160}", p.stdout + p.stderr)))[:5]
    return got, verdict, errs


def _block(lines, name):
    """(first, end) line indices of block name's entry: its header and the indented lines after it."""
    i = next((k for k, ln in enumerate(lines) if re.match(rf"{name}:\s", ln)), None)
    if i is None:
        return None
    j = i + 1
    while j < len(lines) and (lines[j].startswith((" ", "\t")) and lines[j].strip()):
        j += 1
    return i, j


def plant(name, repl, outdir):
    """The RTC's links into EXTI line 17 moved to line 18, and the EXTI's output 17 to 18: the alarm then
    arrives on a line the firmware never unmasks. None if the RTC has no link to exti@17."""
    lines = pathlib.Path(repl).read_text().split("\n")
    rtc, exti = _block(lines, "rtc"), _block(lines, "exti")
    if not rtc or not any("exti@17" in ln for ln in lines[rtc[0]:rtc[1]]):
        return None
    for k in range(*rtc):
        lines[k] = lines[k].replace("exti@17", "exti@18")
    for k in range(*(exti or (0, 0))):
        lines[k] = re.sub(r"^(\s+)17 -> ", r"\g<1>18 -> ", lines[k])
    out = pathlib.Path(outdir) / f"{name}.planted.repl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    return out


def show(v):
    return {k: "passed" if x else "FAILED" for k, x in v.items()}


if __name__ == "__main__":
    outdir = sys.argv[1]
    for arg in sys.argv[2:]:
        name, repl = arg.split("=", 1)
        got, verdict, errs = run(name, repl, outdir)
        print(name, repl, got, show(verdict), errs)
        if os.environ.get("PLANT"):
            bad = plant(name, repl, outdir)
            if bad is None:
                print("  planted: n/a (no rtc -> exti@17)")
                continue
            got, verdict, _ = run(name, str(bad), pathlib.Path(outdir) / "planted")
            caught = got["booted"] and not all(verdict.values())
            print(f"  planted (rtc -> exti@18): {'caught' if caught else 'MISSED'}", got, show(verdict))
