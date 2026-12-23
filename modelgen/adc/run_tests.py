"""Run the manual-written ADC tests (tests/<chip>.c) on a model and compare with tests/<chip>.expected.json.

    python3 -I run_tests.py <chip> recipe|today <generated .repl> <work dir> [fault=<name>] [seconds]

recipe: the generated model with its ADC replaced by TracewrightAdc built from recipes/stm32<chip>.json
        (recipes/<chip>.json for a non-ST chip, py32f030).
today:  the generated model as it is (today's generator, the comparison), voltages fed through the
        Renode class's own interface.
fault=<name>: plant one of the module's faults (faultFlagNotCleared, ...), to see whether the tests catch it.
Prints each word: passed / FAILED / not judged, then a count. Exit code 0 always; the counts are the result.
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build as B  # noqa: E402
import run_fw  # noqa: E402

CPU = {"f103": "cortex-m3", "f407": "cortex-m4", "g431": "cortex-m4", "c011": "cortex-m0plus",
       "l151": "cortex-m3", "l0x3": "cortex-m0plus", "u575": "cortex-m33", "py32f030": "cortex-m0plus"}
# the ADC block's name in the generated model
BLOCK = {"f103": "adc1", "f407": "adc1", "g431": "adc1", "c011": "adc",
         "l151": "adc", "l0x3": "adc", "u575": "adc1", "py32f030": "adc"}


def recipe_file(chip):
    return os.path.join(HERE, "recipes", f"{chip if chip.startswith('py32') else 'stm32' + chip}.json")
# today's model: how its Renode class takes a voltage (run_fw.run's feed)
# The generated models' DMAMUX -> DMA wiring is wrong (G431: not wired; C011: to dma@0.., but Renode's
# STM32G0DMA numbers channels from 1). That is outside the ADC, so it is not fixed in the generator here: the
# harness rewires it for both runs, from the manual, and the report lists it as a generator fault.
DMAMUX_WIRING = {
    "g431": (["[0-5] -> dma1@[1-6]", "[6-11] -> dma2@[1-6]"], "RM0440 p.420 (category 2: STM32G431)"),
    "c011": (["[0-2] -> dma@[1-3]"], "not stated in RM0490 (Table 49 p.245 lists requests only); taken one-to-one"),
}
# Blocks the generated model leaves out that the tests' clock set-up needs (a generator fault, listed in the
# report). Added to both runs. L151: no RCC; RCC_CR's ready bits sit one above their on bits (HSION 0 / HSIRDY 1,
# MSION 8 / MSIRDY 9, HSEON 16 / HSERDY 17, PLLON 24 / PLLRDY 25; RM0038 §6.3.1 p.139-140).
MISSING_BLOCKS = {
    "l151": ("rcc", "0x40023800", "0x400", """if request.IsInit:
    regs = {}
elif request.IsWrite:
    regs[request.Offset] = request.Value
else:
    v = regs.get(request.Offset, 0)
    request.Value = v | (((v & 0x01010101) << 1) if request.Offset == 0 else 0)
""", "RM0038 §6.3.1 p.139-140"),
}
TODAY_FEED = {"STM32_ADC": "feedsample", "STM32H7_ADC": "channel", "STM32G0_ADC": "channel",
              "STM32L5_ADC": "channel", "STM32F0_ADC": "channel"}


def firmware(chip, work):
    elf = os.path.join(work, f"{chip}.elf")
    subprocess.run(["arm-none-eabi-gcc", f"-mcpu={CPU[chip]}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-nostartfiles", "-DRAM_BASE=0x20000000u", "-T", os.path.join(HERE, "tests", "link.ld"),
                    "-o", elf, os.path.join(HERE, "tests", f"{chip}.c"), "-lgcc"], check=True)
    return elf


def judge(exp, got):
    e = exp["expect"]
    if e == "not known":
        return "not judged"
    if isinstance(e, dict):
        return "passed" if e["min"] <= got <= e["max"] else "FAILED"
    return "passed" if got == e else "FAILED"


def main(argv):
    chip, mode, gen_repl, work = argv[1:5]
    fault = next((a[6:] for a in argv[5:] if a.startswith("fault=")), None)
    secs = next((a for a in argv[5:] if re.match(r"^[\d.]+$", a)), "3")
    os.makedirs(work, exist_ok=True)
    exp = json.load(open(os.path.join(HERE, "tests", f"{chip}.expected.json")))
    text = open(gen_repl).read()
    adc = BLOCK[chip]
    if mode == "recipe":
        text = B.build(recipe_file(chip), text,
                       os.environ.get("SVD_ROOT", os.path.join(HERE, "..", "dl")),
                       os.environ.get("MANUALS", "/home/user/dl/st_rm/txt"))
        if fault:
            text = re.sub(rf"(^{adc}: Analog.TracewrightAdc[^\n]*\n)", rf"\1    {fault}: true\n", text, flags=re.M)
        feed = "tracewright"
    else:
        cls = re.search(rf"^{adc}: Analog\.(\w+)", text, re.M).group(1)
        feed = TODAY_FEED.get(cls, "channel")
    if chip in MISSING_BLOCKS and not re.search(rf"^{MISSING_BLOCKS[chip][0]}:", text, re.M):
        name, base, size, script, _ = MISSING_BLOCKS[chip]
        py = os.path.abspath(os.path.join(work, f"{chip}.{name}.py"))
        open(py, "w").write(script)
        text += f'\n{name}: Python.PythonPeripheral @ sysbus {base}\n    size: {size}\n    initable: true\n    filename: "{py}"\n'
    if chip in DMAMUX_WIRING:
        b = B.block(text, "dmamux")
        kept = [ln for ln in b.splitlines() if not re.match(r"\s*\[[\d-]+\]\s*->", ln)]
        text = text.replace(b, "\n".join(kept + ["    " + w for w in DMAMUX_WIRING[chip][0]]))
    repl = os.path.join(work, f"{chip}.{mode}{'.' + fault if fault else ''}.repl")
    open(repl, "w").write(text)
    elf = firmware(chip, work)
    volts = {int(k): v for k, v in exp["inputs"].items()}
    words = len(exp["results"])
    try:
        vals, out = run_fw.run(repl, elf, adc, 0x20000100, words, secs, volts, feed=feed)
    except (RuntimeError, subprocess.TimeoutExpired) as e:   # the model crashed or hung: every word counts as read 0
        out = str(e)
        crash = re.search(r"\[ERROR\] ([^\n]*)", out)
        print(f"{chip} {mode}: the run did not finish ({crash.group(1) if crash else 'timeout'}); "
              "every judged word counts as failed")
        vals = None
    counts = {"passed": 0, "FAILED": 0, "not judged": 0}
    for r in exp["results"]:
        got = vals[r["word"]] if vals else 0
        v = judge(r, got) if vals else ("not judged" if r["expect"] == "not known" else "FAILED")
        counts[v] += 1
        e = r["expect"]
        es = e if isinstance(e, str) else f"{e['min']}..{e['max']}" if isinstance(e, dict) else f"0x{e:X}"
        print(f"{r['word']:3d} {r['name']:28s} got 0x{got:08X} expected {es:>14}  {v}")
    print(f"{chip} {mode}{' ' + fault if fault else ''}: {counts['passed']} passed, {counts['FAILED']} failed, "
          f"{counts['not judged']} not judged (of {words})")
    open(os.path.join(work, f"{chip}.{mode}{'.' + fault if fault else ''}.log"), "w").write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
