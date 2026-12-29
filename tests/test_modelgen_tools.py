"""The modelgen command-line steps do what their reports say: catalogue.py flags the Renode classes that take a
plain '@ sysbus <address>' registration and --extend adds fields without losing classes; loadcheck.py
reports each chip's load verdict with everything the hybrid gave up; evaluate.py scores a leave-one-out
rebuild against the shipped file.

These are the numbers the reports quote: a class flagged wrongly is offered where Renode rejects it, a
verdict read from the wrong log line hides a load failure, a score that counts the chip's own blocks as
examples is not leave-one-out. Renode is replaced by stand-ins (assembly tables, a launcher), except in one
optional test that loads a tiny generated chip in the real Renode when it is installed.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402
import catalogue as CAT  # noqa: E402
import common as CM  # noqa: E402
import evaluate as EV  # noqa: E402
import loadcheck as L  # noqa: E402
import svdrepl as G  # noqa: E402

PFX = "Antmicro.Renode.Peripherals."


def _ref(name):
    return NS(row=NS(TypeName=name)) if name else None


def _type(name, ns="", extends=None, interface=False, abstract=False, ctors=()):
    methods = [NS(row=NS(Name=".ctor", ParamList=[NS(row=NS(Name=p, Sequence=i + 1, Flags=NS(pdHasDefault=opt, pdOptional=False)))
                                                  for i, (p, opt) in enumerate(c)])) for c in ctors]
    return NS(TypeName=name, TypeNamespace=ns, Extends=_ref(extends), Flags=NS(tdInterface=interface, tdAbstract=abstract),
              MethodList=methods, FieldList=[])


def _tables():
    """A UART reached through an abstract base implementing IDoubleWordPeripheral, a timer through an interface
    that extends IWordPeripheral, a GPIO port implementing only IBusPeripheral, a DMA mux only IPeripheral,
    and a helper that is no peripheral."""
    types = [_type("UARTBase", PFX + "UART", abstract=True), _type("DemoUART", PFX + "UART", "UARTBase",
             ctors=[[("machine", False), ("frequency", False), ("fifo", True)]]),
             _type("ITimer", PFX + "Timers", interface=True), _type("DemoTimer", PFX + "Timers"),
             _type("DemoGPIOPort", PFX + "GPIOPort"), _type("DemoDmaMux", PFX + "DMA"), _type("Helper", PFX + "UART"),
             _type("Lone", PFX[:-1], extends="UARTBase"), _type("Series", PFX + "UART", extends="Enum")]
    types[-1].FieldList = [NS(row=NS(Name="value__")), NS(row=NS(Name="F0")), NS(row=NS(Name="L5"))]
    impl = [("UARTBase", "IDoubleWordPeripheral"), ("UARTBase", "IPeripheral"), ("ITimer", "IWordPeripheral"),
            ("DemoTimer", "ITimer"), ("DemoGPIOPort", "IBusPeripheral"), ("DemoDmaMux", "IPeripheral")]
    return [NS(TypeDef=types, InterfaceImpl=[NS(Class=_ref(c), Interface=_ref(i)) for c, i in impl], PropertyMap=None)]


def test_catalogue_flags_classes_that_take_a_plain_bus_registration(work):
    """A class takes '@ sysbus <address>' when it or a base class or an interface it implements is an
    I(Byte/Word/DoubleWord/QuadWord)Peripheral; IBusPeripheral alone (per-region methods) and IPeripheral
    alone do not; a type that is no peripheral, an interface and an abstract class are not listed; the
    injected machine argument is not a constructor parameter. Catches: NXPGPIOPort offered at an SVD address
    (Renode rejects it), a UART whose interface comes from its base flagged false and never generated."""
    with C.patched(CAT, assemblies=lambda R: _tables()):
        c = CAT.catalogue(work)
        assert CAT.enums(work) == {"Series": ["F0", "L5"]}
    assert {k: v["bus"] for k, v in c.items()} == {"DMA.DemoDmaMux": False, "GPIOPort.DemoGPIOPort": False,
                                                   "Lone": True, "Timers.DemoTimer": True, "UART.DemoUART": True}, c
    assert c["UART.DemoUART"]["ctors"] == [[("frequency", True), ("fifo", False)]], c["UART.DemoUART"]


def test_catalogue_extend_keeps_every_class_and_value_and_adds_missing_fields(work):
    """--extend: a class only the old catalogue has stays as it was, an old field keeps its value even where
    this Renode differs, a field the old entry lacks (bus, numbered, nvic_params) is added; enums.json is not touched; without
    --extend both files are written anew. Catches: 101 classes of Renode 1.17.1 lost on a 1.17.0 machine, the
    user's constructors overwritten. Assemblies come from the Renode folder or its bin/."""
    old = {"UART.DemoUART": {"outputs": ["IRQ"], "ctors": [[["frequency", True]]]}, "Old.Gone": {"outputs": [], "ctors": []}}
    (work / "classes.json").write_text(json.dumps(old))
    (work / "enums.json").write_text('{"keep": []}')
    with C.patched(CAT, assemblies=lambda R: _tables()):
        got = CAT.main(work, "--extend", here=work)
        assert got["Old.Gone"] == {"outputs": [], "ctors": []} and json.loads((work / "enums.json").read_text()) == {"keep": []}
        assert got["UART.DemoUART"] == {"outputs": ["IRQ"], "ctors": [[["frequency", True]]], "bus": True,
                                        "numbered": False, "nvic_params": []}, got
        assert set(got) == set(old)
        CAT.main(work, here=work)
        assert "Old.Gone" not in json.loads((work / "classes.json").read_text())
        assert json.loads((work / "enums.json").read_text()) == {"Series": ["F0", "L5"]}


def test_catalogue_reads_both_assemblies_from_the_renode_folder_or_its_bin(work):
    """Renode's Infrastructure.dll and Renode.dll are read from the folder itself (portable build) or its bin/
    (package), one table set each; a folder without them is an error naming where it looked, also when run from
    the command line. Catches: a package install read as having no classes, a missing assembly skipped."""
    class PE:
        def __init__(self, f):
            self.net = NS(mdtables=Path(f).relative_to(work).as_posix())
    for d in ("portable", "package/bin"):
        (work / d).mkdir(parents=True)
        for dll in CAT.ASSEMBLIES:
            (work / d / dll).write_bytes(b"MZ")
    with C.patched(sys, modules=dict(sys.modules, dnfile=NS(dnPE=PE))):
        assert CAT.assemblies(work / "portable") == ["portable/Infrastructure.dll", "portable/Renode.dll"]
        assert CAT.assemblies(work / "package") == ["package/bin/Infrastructure.dll", "package/bin/Renode.dll"]
        for run in (lambda: CAT.assemblies(work / "none"), lambda: C.run_script("catalogue.py", work / "none")):
            try:
                run()
                raise AssertionError("assemblies found in an empty folder")
            except FileNotFoundError as e:
                assert "Infrastructure.dll not in" in str(e), e


LAUNCHER = '''
import re, sys
cmd = sys.argv[sys.argv.index("-e") + 1]
repl = re.search(r"LoadPlatformDescription @(\\S+);", cmd).group(1)
text = open(repl).read()
if "uart3:" in text:
    print("There was an error executing command 'machine LoadPlatformDescription'")
    print("Error E39: Address overlap of uart3.")
    print("At " + repl + ":" + str(text.splitlines().index(next(l for l in text.splitlines() if l.startswith("uart3:"))) + 1) + ":1")
else:
    print("Warning: a property is set twice")
    print("At " + repl + ":1:1")
    print(re.search(r'echo "(\\w+)"', cmd).group(1))
'''


def test_loadcheck_reports_verdict_and_everything_given_up(work):
    """Each paired NVIC chip's hybrid is written and loaded (a stand-in launcher): demo_a loads; demo_b, whose
    hybrid carries uart3, fails with E39, and the report gives that error and the hybrid's line it points to,
    with the lists of blocks left out, references adjusted, shims covered, references pruned and blocks
    yielded; demo_a's log points at a line for a warning only, and no line is reported for a chip that loads.
    A chip not named is not run. Catches: an error read from the wrong line, a warning's line reported as
    the failing line of a chip that loads, LOADS reported for a Renode that printed nothing, a chip's gave-up
    lists missing from loadcheck.json."""
    R, pairs, svds = C.demo_family(work)
    (R / "platforms/cpus/demo_b.repl").write_text(C.chip_repl(timers=(2, 3), usarts=(1, 2, 3)).replace("usart3", "uart3"))
    fake = work / "launcher.py"
    fake.write_text(LAUNCHER)
    out = work / "load"
    with C.patched(L, renode_cmd=lambda root: [sys.executable, str(fake)]):
        rep = L.main(R, pairs, out)
        assert set(L.main(R, pairs, work / "one", "demo_a")) == {"demo_a"}
    assert rep["demo_a"]["verdict"] == "LOADS" and rep["demo_a"]["at"] == "", rep["demo_a"]
    b = rep["demo_b"]
    assert b["verdict"] == "Error E39: Address overlap of uart3." and b["at"].startswith("uart3: UART.STM32F7_USART"), b
    assert set(b) == {"verdict", "at", "left_out", "adjusted", "covered", "pruned", "yielded"}
    assert json.loads((out / "loadcheck.json").read_text()) == rep
    with C.patched(L, renode_cmd=lambda root: [sys.executable, "-c", "pass"]):
        assert L.load(R, out / "demo_a.hybrid.repl", work / "x.log").startswith("NO RESULT")
    with C.patched(CM, renode_cmd=lambda root: [sys.executable, str(fake)]):
        C.run_script("loadcheck.py", R, pairs, work / "cli", "demo_a")
    assert json.loads((work / "cli" / "loadcheck.json").read_text()) == {"demo_a": rep["demo_a"]}


def test_evaluate_scores_a_leave_one_out_rebuild(work):
    """demo_b rebuilt from demo_a alone, and demo_a from demo_b: every shipped peripheral at an SVD address is
    found with its class and interrupt, and its name except PWR's, which the generator names after the SVD block
    (pwr) where the shipped file names its shim after the register (pwrCr1); the PWR shim on CSR1 sits inside PWR, not at an SVD base, so it is
    not judged; a chip whose file applies an SVD (ApplySVD) pairs with it before pairs.tsv's row, one applying an
    SVD the folder lacks does not pair, and pairs.tsv's comment and blank lines are no pairs. Catches: the
    chip's own blocks used as its examples (not leave-one-out), shims at no SVD base counted as missing,
    pairs.tsv overriding the SVD Renode's own file applies."""
    R, pairs, svds = C.demo_family(work)
    svd_dir = work / "svd"
    svd_dir.mkdir()
    (svd_dir / "DEMOA_APPLIED.svd").write_text(svds["demo_a"].read_text())
    a = R / "platforms/cpus/demo_a.repl"
    a.write_text(a.read_text() + "\nsysbus:\n    init:\n        ApplySVD @https://example.com/svd/DEMOA_APPLIED.svd\n")
    assert [s.name for _, s in EV.pairs(R, svd_dir, pairs)] == ["DEMOA_APPLIED.svd", "DEMOB.svd"]
    out = work / "eval.json"
    s = EV.main(R, svd_dir, pairs, out)
    assert json.loads(out.read_text()) == json.loads(json.dumps(s, default=str))
    C.run_script("evaluate.py", R, svd_dir, pairs, work / "cli.json")
    assert json.loads((work / "cli.json").read_text()) == json.loads(out.read_text())
    for chip, n in (("demo_a", 4), ("demo_b", 6)):
        v = s[chip]
        assert (v["shipped"], v["found"], v["type_ok"], v["name_ok"], v["irq_ok"], v["wrong"]) == (n, n, n, n - 1, n, []), (chip, v)
    (R / "platforms/cpus/demo_c.repl").write_text("sysbus:\n    init:\n        ApplySVD @https://example.com/svd/GONE.svd\n")
    assert [s.name for _, s in EV.pairs(R, svd_dir)] == ["DEMOA_APPLIED.svd"]
    noted = work / "noted.tsv"
    noted.write_text("# repl\tsvd\n\n" + pairs.read_text())
    assert EV.pairs(R, svd_dir, noted) == EV.pairs(R, svd_dir, pairs)


def test_a_generated_chip_loads_in_renode(work):
    """Optional, when Renode is installed: demo_b's hybrid, generated from demo_a, loads in the real Renode.
    Catches: a generated file that only the stand-ins accept (a property or class name Renode refuses)."""
    try:
        root = CM.renode_root()
        CM.renode_cmd(root)
    except FileNotFoundError:
        raise unittest.SkipTest("Renode is not installed")      # a skip under pytest and run_tests.py alike
    R, pairs, svds = C.demo_family(work)
    known = G.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    import compare
    text, _ = compare.hybrid(R / "platforms/cpus/demo_b.repl", svds["demo_b"], known,
                             json.loads((C.GEN / "classes.json").read_text()), R)
    f = work / "demo_b.hybrid.repl"
    f.write_text(text.replace('filename: "scripts/pydev/flipflop.py"', f'filename: "{root.as_posix()}/scripts/pydev/flipflop.py"'))
    verdict = L.load(root, f, work / "renode.log")
    assert verdict == "LOADS", (verdict, (work / "renode.log").read_text()[-2000:])


def test_classprobe_finds_the_registers_a_class_leaves_unhandled(work):
    """classprobe reads each block at every register offset of its SVD twin in headless Renode and keeps the
    ones the block logs as unhandled: Renode's STM32F4_EXTI models IMR..PR (0x00-0x14) but not a G0's EXTICR1
    (0x60) or IMR1 (0x80); STM32WBA_EXTI models all four offsets probed here. A Python peripheral is not
    probed (it logs nothing). Catches: a probe that reads nothing (every class "models everything"), offsets
    taken from the wrong block, another block's warning charged to this one."""
    import classprobe as CP
    R = CM.renode_root()
    svd = C.svd_text("PROBE", [
        {"name": "EXTI", "base": 0x40021800, "regs": [C.reg("RTSR1", 0), C.reg("IMR", 0x14), C.reg("EXTICR1", 0x60),
                                                      C.reg("IMR1", 0x80)]},
        {"name": "EXTI2", "base": 0x40022000, "regs": [C.reg("RTSR1", 0), C.reg("RPR1", 0x0C), C.reg("EXTICR1", 0x60),
                                                       C.reg("IMR1", 0x80)]}])
    (work / "p.svd").write_text(svd, encoding="utf-8")
    (work / "p.repl").write_text(
        "nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n\n"
        "exti: IRQControllers.STM32F4_EXTI @ sysbus <0x40021800, +0x400>\n    numberOfOutputLines: 24\n\n"
        "exti2: IRQControllers.STM32WBA_EXTI @ sysbus <0x40022000, +0x400>\n    numberOfOutputLines: 16\n",
        encoding="utf-8")
    got = CP.probe_chip(R, work / "p.repl", work / "p.svd", work)
    assert got["exti"] == {"type": "IRQControllers.STM32F4_EXTI", "probed": [0, 0x14, 0x60, 0x80],
                           "unhandled": [0x60, 0x80]}, got
    assert got["exti2"]["unhandled"] == [] and got["exti2"]["probed"] == [0, 0x0C, 0x60, 0x80], got


EXTI_REPL = """exti: IRQControllers.BoardmanExtiG0 @ sysbus <0x40021800, +0x400>
    configurableLines1: 0xFFFF
    lines1: 0x0008FFFF
    mask1Reset: 0x00080000
{faults}    1 -> gpioPortC@1
    19 -> gpioPortC@3

gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x50000000, +0x400>
    numberOfAFs: 8
    [0-15] -> exti#0@[0-15]

gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x50000400, +0x400>
    numberOfAFs: 8
    [0-15] -> exti#1@[0-15]

gpioPortC: GPIOPort.STM32_GPIOPort @ sysbus <0x50000800, +0x400>
    numberOfAFs: 8
"""


def _monitor(model, repl, steps):
    """Load a platform with one of our models in the real Renode, run the monitor commands, and return the
    words the (name, address) steps read; (name, address, "Word" or "Byte") reads 16 or 8 bits."""
    import subprocess
    cmds = [f"include @{(G.MODELS / model).as_posix()}", "mach create",
            f"machine LoadPlatformDescription @{repl.as_posix()}", "logLevel 3"]   # an INFO line can split an echo
    cmds += [s if isinstance(s, str) else f'echo "{s[0]}"; sysbus Read{(*s, "DoubleWord")[2]} {s[1]}' for s in steps] + ["quit"]
    script = repl.with_suffix(".resc")      # a file: Windows takes 32 767 characters of a command line at most
    script.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    R = CM.renode_root()
    p = subprocess.run(CM.renode_cmd(R) + ["--disable-gui", "--plain", "--console", "-e", f"include @{script.as_posix()}"],
                       capture_output=True, text=True, timeout=120, cwd=R)
    lines = p.stdout.splitlines()
    got = {}
    for i, ln in enumerate(lines):
        if ln.strip() in {s[0] for s in steps if not isinstance(s, str)}:
            got[ln.strip()] = int(next(x for x in lines[i + 1:] if x.strip().startswith("0x")).strip(), 16)
    assert len(got) == sum(not isinstance(s, str) for s in steps), p.stdout[-3000:]
    return got


def test_the_exti_does_what_the_manual_says_over_any_history(work):
    """Random writes and pin edges, bit by bit against RM0490 written out here: an edge of the port EXTICR picks sets its line in
    RPR1 or FPR1 where RTSR1 or FTSR1 has it, SWIER1 sets RPR1, a 1 written to RPR1 or FPR1 clears that bit and only that, a
    0 or a 1 on a bit not pending does nothing.
    Catches: a write that sets a bit not pending, a write to one register clearing the other, an edge filed in both."""
    import random
    f = work / "exti.repl"
    f.write_text(EXTI_REPL.format(faults=""), encoding="utf-8")
    base, steps, want = 0x40021800, [], {}
    lines = 0xFFFF
    for seed in range(8):
        rng = random.Random(seed)
        reg = {0x00: 0, 0x04: 0, 0x0C: 0, 0x10: 0}
        port = [rng.randrange(2) for _ in range(16)]
        steps += [f"sysbus WriteDoubleWord {base + 0x60 + i:#x} {sum(port[i + k] << 8 * k for k in range(4)):#x}" for i in range(0, 16, 4)]
        level = [[0] * 16, [0] * 16]
        for n in range(40):
            what = rng.choice(["edge", "edge", "edge", 0x00, 0x04, 0x08, 0x0C, 0x10, 0x10])
            if what == "edge":
                p, x = rng.randrange(2), rng.randrange(16)
                level[p][x] ^= 1
                steps.append(f"sysbus.gpioPort{'AB'[p]} OnGPIO {x} {'true' if level[p][x] else 'false'}")
                if port[x] == p:
                    trigger, pending = (0x00, 0x0C) if level[p][x] else (0x04, 0x10)
                    reg[pending] |= reg[trigger] & 1 << x
            else:
                v = rng.randrange(1 << 16)
                steps.append(f"sysbus WriteDoubleWord {base + what:#x} {v:#x}")
                if what in (0x0C, 0x10):
                    reg[what] &= ~v
                elif what == 0x08:
                    reg[0x0C] |= v & lines
                else:
                    reg[what] = v & lines
            for at in (0x0C, 0x10):
                name = f"R{seed}_{n}_{at:X}"
                steps.append((name, hex(base + at)))
                want[name] = reg[at]
        for p in range(2):
            steps += [f"sysbus.gpioPort{'AB'[p]} OnGPIO {x} false" for x in range(16) if level[p][x]]
        steps.append("machine Reset")
    got = _monitor("BoardmanExtiG0.cs", f, steps)
    wrong = {k: (hex(got[k]), hex(v)) for k, v in want.items() if got[k] != v}
    assert not wrong, f"(read, by the manual): {dict(list(wrong.items())[:4])}"


def _exti_steps(work, fault=None):
    """Drive our BoardmanExtiG0 from the monitor as RM0490 (C0) describes it: EXTICR1 gives line 1 to port
    B, rising triggers on lines 0-1; the EXTI's outputs 1 and 19 drive port C's pins 1 and 3 (read in IDR)."""
    f = work / f"exti_{fault}.repl"
    f.write_text(EXTI_REPL.format(faults=f"    {fault}: true\n" if fault else ""), encoding="utf-8")
    E, out = 0x40021800, 0x50000810
    steps = [f"sysbus WriteDoubleWord {E + 0x60} 0x100", f"sysbus WriteDoubleWord {E} 0x3",
             "sysbus.gpioPortA OnGPIO 1 true", ("A1_RPR", E + 0xC),
             "sysbus.gpioPortB OnGPIO 1 true", ("B1_RPR", E + 0xC), ("B1_FPR", E + 0x10), ("MASKED_OUT", out),
             f"sysbus WriteDoubleWord {E + 0x80} 0x2", ("UNMASKED_OUT", out),
             f"sysbus WriteDoubleWord {E + 0xC} 0x2", ("CLEARED_RPR", E + 0xC), ("CLEARED_OUT", out),
             "sysbus.gpioPortB OnGPIO 1 false", ("FALL_RPR", E + 0xC), ("FALL_FPR", E + 0x10),
             "sysbus.exti OnGPIO 19 true", ("L19_MASKED", out), f"sysbus WriteDoubleWord {E + 0x80} 0x80002",
             ("L19_UNMASKED", out), "machine Reset", ("RESET_IMR", E + 0x80), ("RESET_L19_OUT", out),
             "sysbus.exti OnGPIO 19 false", "sysbus.exti OnGPIO 19 true", ("RESET_L19_RAISED", out), ("RESET_EXTICR", E + 0x60),
             f"sysbus WriteDoubleWord {E} 0x3", "sysbus.gpioPortA OnGPIO 1 false",
             "sysbus.gpioPortA OnGPIO 1 true", ("RESET_RPR", E + 0xC)]
    return _monitor("BoardmanExtiG0.cs", f, steps)


def test_our_exti_behaves_as_the_reference_manual_says(work):
    """Our C0/G0-layout EXTI in the real Renode: the port select picks the port (PA1 does nothing on a line given
    to port B), a rising edge is filed in RPR1 and not FPR1, the interrupt follows IMR1, writing 1 clears the
    pending bit and drops the interrupt, a falling edge with no falling trigger does nothing, a direct line
    (19) follows its input under its mask, a reset clears every register (EXTICR back to port A). Each planted fault is seen by the step it breaks. Catches: the
    defects of Renode's STM32WBA_EXTI (rising edges in FPR1, flags not cleared, IMR1 dropped) in ours."""
    good = {"A1_RPR": 0, "B1_RPR": 2, "B1_FPR": 0, "MASKED_OUT": 0, "UNMASKED_OUT": 2, "CLEARED_RPR": 0,
            "CLEARED_OUT": 0, "FALL_RPR": 0, "FALL_FPR": 0, "L19_MASKED": 0, "L19_UNMASKED": 8,
            "RESET_IMR": 0x80000, "RESET_L19_OUT": 0, "RESET_L19_RAISED": 8, "RESET_EXTICR": 0, "RESET_RPR": 2}
    # after a reset: IMR1 is the SVD's reset value, so direct line 19 reaches the output when raised with no
    # IMR write; input levels are forgotten (the drivers reset too); line 1 is port A's again
    got = _exti_steps(work)
    assert got == good, got
    assert _exti_steps(work, "faultPendingNotCleared")["CLEARED_RPR"] == 2
    assert _exti_steps(work, "faultBothEdges")["FALL_RPR"] == 2
    assert _exti_steps(work, "faultMaskIgnored")["MASKED_OUT"] == 2


def _gpdma_steps(work, fault=None):
    """Drive our BoardmanGpdma from the monitor as RM0481 chapter 16 (H5) describes it. Channel 1 copies two words
    at request 5. Channel 0 then runs a list of two items by software: four bytes packed into a word, then a
    half-word zero-padded into a word, with one event at the end of the list. Outputs 0 and 1 drive port C."""
    f = work / f"gpdma_{fault}.repl"
    f.write_text("dma: DMA.BoardmanGpdma @ sysbus <0x40020000, +0x1000>\n    numberOfChannels: 2\n"
                 '    transmitters: "9=0x20000300:0x1,0x20000304:0x80"\n'
                 + (f"    {fault}: true\n" if fault else "") + "    [0-1] -> gpioPortC@[0-1]\n\n"
                 "ram: Memory.MappedMemory @ sysbus 0x20000000\n    size: 0x1000\n\n"
                 "gpioPortC: GPIOPort.STM32_GPIOPort @ sysbus <0x50000800, +0x400>\n    numberOfAFs: 8\n",
                 encoding="utf-8")
    c0, c1, ram, pins = 0x40020050, 0x400200D0, 0x20000000, 0x50000810
    fcr, sr, cr, tr1, tr2, br1, sar, dar, llr = 0x0C, 0x10, 0x14, 0x40, 0x44, 0x48, 0x4C, 0x50, 0x7C
    tcie, en, sinc, dinc, word = 1 << 8, 1, 1 << 3, 1 << 19, 2

    def w(address, value):
        return f"sysbus WriteDoubleWord {address:#x} {value:#x}"

    def pulse(line):
        return [f"sysbus.dma OnGPIO {line} true", f"sysbus.dma OnGPIO {line} false"]
    a_moment = 'emulation RunFor "0.0001"'
    steps = [w(ram, 0x44332211), w(ram + 4, 0x88776655), w(ram + 8, 0xFFFF9ABC),
             ("IDLE_AT_RESET", c1 + sr),
             w(c1 + tr1, word | sinc | word << 16 | dinc), w(c1 + tr2, 5), w(c1 + br1, 8), w(c1 + sar, ram),
             w(c1 + dar, ram + 0x100), w(c1 + cr, tcie | en), a_moment,
             ("NO_REQUEST_YET", ram + 0x100), ("RUNNING", c1 + sr), *pulse(6), ("OTHER_REQUEST", ram + 0x100),
             *pulse(5), ("FIRST", ram + 0x100), ("SECOND_WAITS", ram + 0x104), ("LEFT", c1 + br1),
             ("NO_IRQ_YET", pins), *pulse(5), a_moment, ("SECOND", ram + 0x104), ("DONE", c1 + sr),
             ("DISABLED", c1 + cr), ("IRQ", pins), w(c1 + fcr, 0x100), ("IRQ_CLEARED", pins),
             # the second item, in memory: TR1 (half-word to word, zero padded), BR1, SAR, DAR, LLR = 0
             w(ram + 0x40, 1 | sinc | word << 16 | dinc), w(ram + 0x44, 2), w(ram + 0x48, ram + 8),
             w(ram + 0x4C, ram + 0x204), w(ram + 0x50, 0),
             w(c0, ram), w(c0 + tr1, 0 | sinc | 2 << 11 | word << 16 | dinc), w(c0 + tr2, 1 << 9 | 3 << 30),
             w(c0 + br1, 4), w(c0 + sar, ram), w(c0 + dar, ram + 0x200),
             w(c0 + llr, 1 << 31 | 1 << 29 | 1 << 28 | 1 << 27 | 1 << 16 | 0x40), w(c0 + cr, tcie | en),
             ("PACKED", ram + 0x200), ("LIST_NOT_DONE", pins), a_moment, ("PADDED", ram + 0x204),
             ("LIST_DONE", pins), ("LIST_IDLE", c0 + sr),
             # memory to a transmitter that says it is ready in two registers: a byte a time out of one word
             w(c0 + fcr, 0x7F00), w(c0 + llr, 0), w(c0 + tr1, word | sinc | 2 << 11 | dinc), w(c0 + tr2, 9 | 1 << 10),
             w(c0 + br1, 4), w(c0 + sar, ram), w(c0 + dar, ram + 0x280), w(ram + 0x300, 1), w(c0 + cr, en), a_moment,
             ("NOT_READY", ram + 0x280), w(ram + 0x304, 0x80), 'emulation RunFor "0.002"', ("SENT", ram + 0x280),
             ("SENT_ALL", c0 + sr),
             # one byte for each request, though a word is read
             w(c0 + fcr, 0x7F00), w(c0 + tr2, 7 | 1 << 10), w(c0 + br1, 4), w(c0 + sar, ram), w(c0 + dar, ram + 0x290),
             w(c0 + cr, en), *pulse(7), ("ONE_BYTE", ram + 0x290), *pulse(7), ("TWO_BYTES", ram + 0x290),
             # a request during a suspension waits for the resume, and is served once though its line is still high
             w(c0 + cr, en | 1 << 2), "sysbus.dma OnGPIO 7 true", ("SUSPENDED", ram + 0x290), w(c0 + cr, en),
             "sysbus.dma OnGPIO 7 false", a_moment, ("RESUMED", ram + 0x290), w(c0 + cr, 1 << 1),
             # no data, and an address with nothing behind it
             w(c0 + fcr, 0x7F00), w(c0 + tr2, 1 << 9), w(c0 + br1, 0), w(c0 + cr, en), ("NO_DATA", c0 + sr),
             w(c0 + fcr, 0x7F00), w(c0 + br1, 4), w(c0 + sar, 0x30000000), w(c0 + cr, en), ("NOTHING_THERE", c0 + sr)]
    return _monitor("BoardmanGpdma.cs", f, steps)


def test_our_gpdma_behaves_as_the_reference_manual_says(work):
    """Our GPDMA in the real Renode: an enabled channel waits for the request its REQSEL names, one word per
    request (single bursts), then ends with TCF, IDLEF, EN = 0 and its interrupt; a linked list loads the registers
    CxLLR names, packs and pads, and gives its one event at the list's end;
    a transmitter without a request output is served once its registers say it is ready, a destination's request
    takes one burst, and a block of no data or a dead address ends in its error flag. Catches: what Renode's
    STM32WBA55_GPDMA does (the block copied when the channel is enabled, before the peripheral has data)."""
    tcf, htf, idle = 1 << 8, 1 << 9, 1
    good = {"IDLE_AT_RESET": idle, "NO_REQUEST_YET": 0, "RUNNING": 0, "OTHER_REQUEST": 0, "FIRST": 0x44332211,
            "SECOND_WAITS": 0, "LEFT": 4, "NO_IRQ_YET": 0, "SECOND": 0x88776655, "DONE": tcf | htf | idle,
            "DISABLED": tcf, "IRQ": 2, "IRQ_CLEARED": 0, "PACKED": 0x44332211, "LIST_NOT_DONE": 0,
            "PADDED": 0x9ABC, "LIST_DONE": 1, "LIST_IDLE": tcf | htf | idle, "NOT_READY": 0,
            "SENT": 0x44332211, "SENT_ALL": tcf | htf | idle, "ONE_BYTE": 0x11, "TWO_BYTES": 0x2211,
            "SUSPENDED": 0x2211, "RESUMED": 0x332211, "NO_DATA": 1 << 12 | idle, "NOTHING_THERE": 1 << 10 | idle}
    got = _gpdma_steps(work)
    assert got == good, {k: (hex(got[k]), hex(v)) for k, v in good.items() if got[k] != v}
    assert _gpdma_steps(work, "faultIgnoresRequests")["NO_REQUEST_YET"] == 0x44332211


def test_family_run_reads_the_firmware_facts_from_the_svd():
    """fw/family_run.py takes every address, interrupt and register offset irq.c needs from the SVD: EXTI lines
    from interrupt names (EXTI2_TSC is line 2, EXTI9_5 lines 5-9, a single line's own name before a pair's),
    register names without the block's or group's prefix, an alternate view (CR1_enabled) as CR1. Catches:
    F3's EXTI2_TSC or U0's USART_CR1 read as missing, so a chip is "not checked" for want of a name."""
    sys.path.insert(0, str(C.GEN.parent / "fw"))
    import family_run as F
    import xml.etree.ElementTree as ET
    assert F._exti_irqs({"EXTI2_TSC": 8, "EXTI9_5": 23, "EXTI0_1": 5, "EXTI1": 7, "EXTI15_10": 40}) == {
        2: 8, 1: 7, 5: 23, 6: 23, 7: 23, 8: 23, 9: 23, 0: 5, 10: 40, 11: 40, 12: 40, 13: 40, 14: 40, 15: 40}
    p = ET.fromstring("<peripheral><name>USART1</name><groupName>USART</groupName><registers>"
                      "<register><name>USART_CR1</name><addressOffset>0x0</addressOffset></register>"
                      "<register><name>USART_CR1_ALTERNATE</name><addressOffset>0x0</addressOffset></register>"
                      "<register><name>USART_RDR</name><addressOffset>0x24</addressOffset></register></registers></peripheral>")
    assert F._regs(p)["CR1"] == 0 and F._regs(p)["RDR"] == 0x24
    q = ET.fromstring("<peripheral><name>USART1</name><registers><register><name>CR1_enabled</name>"
                      "<addressOffset>0x0</addressOffset></register></registers></peripheral>")
    assert F._regs(q)["CR1"] == 0


def test_family_run_refuses_what_irq_c_cannot_drive_and_finds_each_clock(tmp_path):
    """facts() runs the check only where irq.c's writes mean what it intends: GPIOA's MODER at 0x00 (on F1 the
    same write hits CRL and puts PA0 in analog mode), and a clock-enable bit for each block it uses under the
    names ST's SVDs give it (GPIOAEN, IOPAEN on F0/F3/G0/L0, GPIOPAEN on L1; port B's too). A missing block is
    named. Catches: F1 counted as passed though its pins were never set up; G0's ports never clocked."""
    sys.path.insert(0, str(C.GEN.parent / "fw"))
    import family_run as F

    def svd(gpio_reg="MODER", usart=True, rcc_port="IOPAEN"):
        blocks = [{"name": "TIM2", "base": 0x40000000, "regs": [C.reg("CR1", 0, ["CEN"])], "irqs": {"TIM2": 15}},
                  {"name": "EXTI", "base": 0x40021800, "irqs": {"EXTI0_1": 5, "EXTI2_3": 6}, "regs": [
                      C.reg("RTSR1", 0, ["TR0"]), C.reg("RPR1", 0xC, ["RPIF0"]), C.reg("FPR1", 0x10, ["FPIF0"]),
                      C.reg("EXTICR1", 0x60, ["EXTI0"]), C.reg("IMR1", 0x80, ["IM0"])]},
                  {"name": "GPIOA", "base": 0x50000000, "regs": [C.reg(gpio_reg, 0, ["M0"])]},
                  {"name": "GPIOB", "base": 0x50000400, "derived": "GPIOA"},
                  {"name": "RCC", "base": 0x40021000, "regs": [
                      C.reg("IOPENR", 0x34, [rcc_port, rcc_port.replace("A", "B")]),
                      C.reg("APBENR1", 0x3C, ["TIM2EN"]), C.reg("APBENR2", 0x40, ["X", "USART1EN"])]}]
        if usart:
            blocks.append({"name": "USART1", "base": 0x40013800, "irqs": {"USART1": 27},
                           "regs": [C.reg("CR1", 0, ["UE"]), C.reg("RDR", 0x24, ["RDR"])]})
        f = tmp_path / f"{gpio_reg}{usart}{rcc_port}.svd"
        f.write_text(C.svd_text("DEMO", blocks))
        return f

    defs, at = F.facts(svd())
    assert "-DRCC_GPIOA=0x40021034u" in defs and "-DRCC_GPIOB_BIT=0x2u" in defs and "-DEXTI_G0" in defs, defs
    assert "-DRCC_USART_BIT=0x2u" in defs and at["gpiob"] == 0x50000400
    assert "-DRCC_GPIOA_BIT=0x1u" in F.facts(svd(rcc_port="GPIOPAEN"))[0]
    assert F.facts(svd(gpio_reg="CRL")) == (None, "GPIOA has no MODER at 0x00 (F1's CRL/CRH map): irq.c sets "
                                                  "the pins' mode in MODER")
    assert F.facts(svd(usart=False)) == (None, "the SVD has no USART1")
    assert "no clock-enable bit found in RCC for GPIOA" in F.facts(svd(rcc_port="PORTAEN"))[1]


def test_newchip_drops_a_block_whose_text_starts_with_its_comment_lines():
    """A generated block often starts with comment lines saying where a value came from. drop_block once matched
    the name only at the block's first line, so WB55's adc (a comment, then 'adc: ...') was never dropped and the
    chip counted as "does not load"."""
    import newchip as N
    text = ("nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n\n"
            "// IRQ -> exti@75: the example's EXTI line\n// a second note\n"
            "adc: Analog.STM32H7_ADC @ sysbus <0x50040000, +0x400>\n    IRQ -> nvic@18\n\n"
            "timer2: Timers.STM32_Timer @ sysbus 0x40000000\n    -> nvic@28\n")
    out = N.drop_block(text, "adc")
    assert "adc:" not in out and "STM32H7_ADC" not in out and "timer2:" in out and "nvic:" in out, out
    assert N.drop_block(text, "nvic").count("nvic:") == 0


def test_firmware_verdicts_need_both_halves_of_the_masked_line_and_skip_item_4_on_one_pending_register():
    """irq_run.verdicts: item 4 (rising edge in RPR1) is n/a on an EXTI with one pending register; the masked
    line passes only if it was quiet while masked AND counted once unmasked (the positive control: F303's
    model with no line 2 interrupt stayed quiet and once passed)."""
    sys.path.insert(0, str(C.GEN.parent / "fw"))
    import irq_run as I
    good = {"booted": True, "timer": 5, "usart": 2, "byte": 0x42, "exti0": 1, "exti1": 1, "exti1_after_pa1": 0,
            "rising_edge_in_FPR1": 0, "exti0_before_release": 1, "masked_line2": 0, "line2_unmasked": 1}
    assert all(I.verdicts(good, True).values())
    f4 = I.verdicts(good, False)
    assert f4["rising edge filed in RPR1, not FPR1"] is None and all(v for k, v in f4.items() if v is not None)
    dead = I.verdicts(dict(good, line2_unmasked=0), True)      # quiet because line 2 is not wired at all
    assert dead["masked line 2 (PA2) quiet, fires once unmasked"] is False
    assert I.verdicts(dict(good, masked_line2=1), True)["masked line 2 (PA2) quiet, fires once unmasked"] is False
    assert not any(I.verdicts(dict(good, booted=False), True).values())


def test_family_run_reports_a_block_missing_from_a_loaded_model_as_failed(tmp_path, monkeypatch):
    """The SVD has the timer, USART1 and ports, so a loaded model without one is a generator fault: FAILED, not
    "not checked" (C531 once lost five timers at load and read as not checked)."""
    sys.path.insert(0, str(C.GEN.parent / "fw"))
    import family_run as F
    at = {"timer": 0x40000000, "usart": 0x40013800, "gpioa": 0x50000000, "gpiob": 0x50000400}
    monkeypatch.setattr(F, "facts", lambda svd: ("-DX", at))
    (tmp_path / "c.repl").write_text("usart1: UART.STM32F7_USART @ sysbus 0x40013800\n\n"
                                     "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x50000000, +0x400>\n\n"
                                     "gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x50000400, +0x400>\n")
    (tmp_path / "newchip.json").write_text(json.dumps({"c": {"verdict": "LOADS"}}))
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"chips": [{"chip": "c", "svd": "x.svd", "core": "cortex-m0", "memory": []}]}))
    assert F.main(spec, tmp_path, tmp_path / "out") == [("c", "checked", "", {"the model has the timer block": "FAILED"})]
