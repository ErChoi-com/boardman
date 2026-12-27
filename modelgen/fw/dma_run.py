"""Run fw/dma.c on Renode models: USART1 receives "DMA!" by DMA into RAM, with the DMA's transfer-complete
interrupt. Every number the firmware uses is the reference manual's (cited per chip below), none is ST's
stm32-data table that the generator reads: the check is independent of the generator's DMA source.
Each model also runs with a planted fault: USART1's receive request moved to the next DMA input (or DMAMUX
request). The planted run must fail, or the check cannot see a wrong number.
usage: RENODE=<renode binary> python -I dma_run.py <out dir> <name>=<repl> ...
Renode's USART classes raise a DMA request only on reception (STM32_UART's DMAT and STM32F7_USART's DMAT are
flags with no request behind them), so transmit by DMA is checked only on our GPDMA (H5, U5), which sees for itself
that a USART is ready: there the firmware sends the bytes back."""
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
import svdrepl as G  # noqa: E402
RENODE = os.environ.get("RENODE", "renode")
TEXT = b"DMA!"

# name: (cpu, code base, code size, ram base, ram size, defines). Sources:
CHIPS = {
    # Fixed streams. STM32F407, RM0090: USART1_RX is DMA2 stream 2, channel 4 (Table 43, DMA2 request mapping);
    # DMA2_Stream2 is IRQ 58 (p.376); TCIF2 is LISR bit 21, cleared in LIFCR (p.327, p.329); DMA2EN is
    # RCC_AHB1ENR (0x40023830) bit 22 (p.182), USART1EN RCC_APB2ENR (0x40023844) bit 4.
    "stm32f4": ("cortex-m4", 0x08000000, 0x100000, 0x20000000, 0x20000,
                "-DUSART=0x40011000u -DUSART_F4 -DDMA=0x40026400u -DDMA_IRQ=58 -DSTREAM=2 -DCHSEL=4 -DFLAGS=0x00 "
                "-DTC_BIT=21 -DRCC_EN1=0x40023830u -DRCC_EN1_BIT=0x400000u -DRCC_EN2=0x40023844u -DRCC_EN2_BIT=0x10u"),
    # Fixed channels with a request select. STM32L0x1/L0x3, RM0367: USART1_RX on DMA1 channel 3 with C3S = 0011
    # (Table 51, p.266); DMA1_Channel2_3 is IRQ 10 (p.289); DMAEN is RCC_AHBENR (0x40021030) bit 0, USART1EN
    # RCC_APB2ENR (0x40021034) bit 14.
    "stm32l071": ("cortex-m0plus", 0x08000000, 0x20000, 0x20000000, 0x5000,
                  "-DUSART=0x40013800u -DDMA=0x40020000u -DDMA_IRQ=10 -DCHANNEL=3 -DCSELR=3 "
                  "-DRCC_EN1=0x40021030u -DRCC_EN1_BIT=1u -DRCC_EN2=0x40021034u -DRCC_EN2_BIT=0x4000u"),
    # Fixed channels. STM32F103, RM0008: USART1_RX on DMA1 channel 5 (Table 78); DMA1_Channel5 is IRQ 15;
    # DMA1EN is RCC_AHBENR (0x40021014) bit 0, USART1EN RCC_APB2ENR (0x40021018) bit 14.
    "stm32f103": ("cortex-m3", 0x08000000, 0x80000, 0x20000000, 0x10000,
                  "-DUSART=0x40013800u -DUSART_F4 -DDMA=0x40020000u -DDMA_IRQ=15 -DCHANNEL=5 "
                  "-DRCC_EN1=0x40021014u -DRCC_EN1_BIT=1u -DRCC_EN2=0x40021018u -DRCC_EN2_BIT=0x4000u"),
    # DMAMUX with a slot gap. STM32G431 (category 2), RM0440: USART1_RX is DMAMUX request 24; DMAMUX channels
    # 6 to 11 serve DMA2 channels 1 to 6 (p.420) and sit at register slots x = 8 to 13 (p.429, note a): DMA2
    # channel 1 is configured in DMAMUX_C8CR. DMA2_CH1 is IRQ 56 (p.439). DMA1EN, DMA2EN, DMAMUX1EN are
    # RCC_AHB1ENR (0x40021048) bits 0-2 (p.306); USART1EN is RCC_APB2ENR (0x40021060) bit 14 (p.313).
    "stm32g431": ("cortex-m4", 0x08000000, 0x20000, 0x20000000, 0x5800,
                  "-DUSART=0x40013800u -DDMA=0x40020400u -DDMA_IRQ=56 -DCHANNEL=1 -DDMAMUX=0x40020800u -DMUX_SLOT=8 "
                  "-DMUX_REQ=24 -DRCC_EN1=0x40021048u -DRCC_EN1_BIT=7u -DRCC_EN2=0x40021060u -DRCC_EN2_BIT=0x4000u"),
    # DMAMUX. STM32C011, RM0490: usart1_rx_dma is DMAMUX request 50 (p.245); DMAMUX channel 0 serves DMA1
    # channel 1; DMA1_Channel1 is IRQ 9; DMA1EN (DMA1 and DMAMUX) is RCC_AHBENR (0x40021038) bit 0 (p.149);
    # USART1EN is RCC_APB2ENR (0x40021040) bit 14.
    "stm32c011": ("cortex-m0plus", 0x08000000, 0x8000, 0x20000000, 0x1800,
                  "-DUSART=0x40013800u -DDMA=0x40020000u -DDMA_IRQ=9 -DCHANNEL=1 -DDMAMUX=0x40020800u -DMUX_SLOT=0 "
                  "-DMUX_REQ=50 -DRCC_EN1=0x40021038u -DRCC_EN1_BIT=1u -DRCC_EN2=0x40021040u -DRCC_EN2_BIT=0x4000u"),
    # GPDMA. STM32H562, RM0481: usart1_rx_dma is request 21, usart1_tx_dma 22 (p.681); GPDMA1_CH0 is IRQ 27
    # (p.771); GPDMA1EN is RCC_AHB1ENR (0x44020C88) bit 0 (p.552), USART1EN RCC_APB2ENR (0x44020CA4) bit 14 (p.561).
    "stm32h562": ("cortex-m33", 0x08000000, 0x4000, 0x20000000, 0x2000,
                  "-DUSART=0x40013800u -DDMA=0x40020000u -DDMA_IRQ=27 -DGPDMA=21 -DSEND=22 "
                  "-DRCC_EN1=0x44020C88u -DRCC_EN1_BIT=1u -DRCC_EN2=0x44020CA4u -DRCC_EN2_BIT=0x4000u"),
    # GPDMA. STM32U575, RM0456: requests 24 and 25 (p.688); GPDMA1_CH0 is IRQ 29 (p.914); RCC_AHB1ENR
    # (0x46020C88) bit 0 (p.555), RCC_APB2ENR (0x46020CA4) bit 14 (p.567).
    "stm32u575": ("cortex-m33", 0x08000000, 0x4000, 0x20000000, 0x2000,
                  "-DUSART=0x40013800u -DDMA=0x40020000u -DDMA_IRQ=29 -DGPDMA=24 -DSEND=25 "
                  "-DRCC_EN1=0x46020C88u -DRCC_EN1_BIT=1u -DRCC_EN2=0x46020CA4u -DRCC_EN2_BIT=0x4000u"),
}


def build(name, out):
    cpu, cb, cs, rb, rs, defs = CHIPS[name]
    out.mkdir(parents=True, exist_ok=True)
    ld = (HERE / "link.ld.in").read_text().replace("CODE_BASE", hex(cb)).replace("CODE_SIZE", hex(cs)) \
        .replace("RAM_BASE", hex(rb)).replace("RAM_SIZE", hex(rs))
    (out / "link.ld").write_text(ld)
    elf = out / "dma.elf"
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", f"-DRAM_BASE={hex(rb)}u", *defs.split(), "-T", str(out / "link.ld"),
                    "-o", str(elf), str(HERE / "dma.c"), "-lgcc"], check=True)
    return elf


def plant(text: str) -> tuple[str, str]:
    """The model with USART1's receive request moved to inputs none of which it had (dma2@2 | dma2@5 | dma2@7 ->
    dma2@3 | dma2@6 | dma2@8; dma1@4 | dma1@5 -> dma1@6 | dma1@7; dmamux@24 -> dmamux@25):
    what a wrong channel, stream or request number looks like. Returns the text and what was changed."""
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if re.match(r"usart1\s*:", ln))
    for i in range(start + 1, len(lines)):
        if lines[i] and not lines[i][0].isspace():
            break
        m = re.match(r"(\s*(?:DMARequest|ReceiveDmaRequest)\s*->\s*)(.*)", lines[i])
        if m:
            nums = {int(x) for x in re.findall(r"@(\d+)", m.group(2))}
            d = next(d for d in range(1, 64) if not {n + d for n in nums} & nums)   # every number off the right set
            new = re.sub(r"@(\d+)", lambda x: "@" + str(int(x.group(1)) + d), m.group(2))
            lines[i] = m.group(1) + new
            return "\n".join(lines) + "\n", f"{m.group(2)} -> {new}"
    return text, "no DMA request link on usart1 to move"


def run_one(name, repl, out):
    cpu, cb, cs, rb, rs, defs = CHIPS[name]
    elf = build(name, out)
    feed = "; ".join(f"sysbus.usart1 WriteChar {hex(c)}; emulation RunFor \"0.001\"" for c in TEXT)
    sent = out / "sent.bin" if "-DSEND" in defs else None      # what USART1 sends
    if sent:
        sent.unlink(missing_ok=True)
    reads = "; ".join(f'echo "R{i}"; sysbus ReadDoubleWord {hex(rb + 0x100 + 4 * i)}' for i in range(4))
    script = ("".join(f"include @{n}; " for n in G.needs(repl)) +
              f"mach create; machine LoadPlatformDescription @{repl}; sysbus LoadELF @{elf}; "
              f"cpu VectorTableOffset {hex(cb)}; logLevel 3; "
              + (f"sysbus.usart1 CreateFileBackend @{sent.resolve()} true; " if sent else "") +
              f"emulation RunFor \"0.01\"; {feed}; "
              f'emulation RunFor "0.01"; {reads}; echo "B"; sysbus ReadDoubleWord {hex(rb + 0x200)}; quit')
    p = subprocess.run(["timeout", "180", RENODE, "--disable-gui", "--plain", "--console", "-e", script],
                       capture_output=True, text=True)
    (out / "renode.log").write_text(p.stdout + p.stderr)
    bad = next((ln for ln in p.stdout.splitlines() if "No such command or device" in ln), None)
    if bad:
        raise RuntimeError(f"the test script stopped: {bad.strip()}")
    lines = p.stdout.splitlines()

    def read(label):
        return next((int(v.group(0), 16) for i, ln in enumerate(lines) if ln.strip() == label
                     for nxt in lines[i + 1:i + 4] for v in [re.search(r"0x[0-9A-Fa-f]+", nxt)] if v), None)
    vals = [read(f"R{i}") for i in range(4)]
    buf = read("B")
    got = {"booted": vals[0] == 0xD0D0, "tc_interrupts": vals[1], "count_in_isr": vals[2],
           "buffer": None if buf is None else buf.to_bytes(4, "little")}
    verdict = {"bytes received into RAM by DMA, in order": got["booted"] and got["buffer"] == TEXT,
               "transfer-complete interrupt, once per transfer": got["booted"] and got["tc_interrupts"] == (2 if sent else 1),
               "count register 0 at transfer complete": got["booted"] and got["count_in_isr"] == 0}
    if sent:
        got["sent"] = sent.read_bytes() if sent.exists() else b""
        verdict["bytes sent back by DMA, in order"] = got["booted"] and got["sent"] == TEXT
    errs = sorted(set(re.findall(r"(?:error|Error)[^\n]{0,160}", p.stdout + p.stderr)))[:3]
    return got, verdict, errs


def run(name, repl, outdir):
    """{"model": (got, verdict, errors), "planted": (what, got, verdict, errors)}."""
    out = pathlib.Path(outdir) / name
    res = {"model": run_one(name, repl, out / "model")}
    text, what = plant(pathlib.Path(repl).read_text())
    (out / "planted").mkdir(parents=True, exist_ok=True)
    bad = out / "planted" / pathlib.Path(repl).name
    bad.write_text(text)
    for n in G.needs(repl):                       # a `// needs:` file is found next to the repl
        src = pathlib.Path(repl).parent / n
        if src.exists():
            (out / "planted" / n).parent.mkdir(parents=True, exist_ok=True)
            (out / "planted" / n).write_bytes(src.read_bytes())
    res["planted"] = (what, *run_one(name, str(bad), out / "planted"))
    return res


if __name__ == "__main__":
    outdir = sys.argv[1]
    for arg in sys.argv[2:]:
        name, repl = arg.split("=", 1)
        r = run(name, repl, outdir)
        got, verdict, errs = r["model"]
        print(name, repl, got, {k: "passed" if v else "FAILED" for k, v in verdict.items()}, errs)
        what, pgot, pverdict, perrs = r["planted"]
        caught = pgot["booted"] and not all(pverdict.values())   # a planted run that never booted shows nothing
        state = "n/a" if what.startswith("no DMA") else "caught" if caught else "NOT CAUGHT"
        print(f"  planted ({what}): {state}", pgot,
              {k: "passed" if v else "FAILED" for k, v in pverdict.items()})
