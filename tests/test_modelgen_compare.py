"""compare.py's hybrid model is the shipped chip file with every block its SVD describes replaced by the
generated one, and it still loads with the platform's other files: shipped names kept, blocks a board or
variant declares left alone, references to what is gone pruned, and a shipped block inside a generated one
dropped only when the generated block models its register.

The hybrid is what compare.py and loadcheck.py run, so a wrong hybrid is a wrong verdict on the generator:
a shim dropped under a block that does not model its register loses a test the generator did not lose (or
hides a failure), a renamed block breaks a board that names it. The run itself is checked with a stand-in
for Renode's robot runner, so no Renode or test binaries are needed.
"""
from __future__ import annotations

import json
import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402
import compare as M  # noqa: E402
import svdrepl as G  # noqa: E402

K = C.known
TIM_LAYOUT = frozenset({("CR1", 0), ("SR", 0x10), ("CNT", 0x24), ("ARR", 0x2C)})


def _g(typ, addr, size, registers=None, base=None):
    return {"type": typ, "addr": addr, "size": size, "registers": registers, "base": addr if base is None else base,
            "props": {}, "irqs": {}, "links": []}


def test_fit_inside_drops_only_what_the_generated_block_models():
    """A ticker shim on CNT (+0x24) inside a TIM5 built as STM32_Timer goes: the class's example has CNT there
    and nothing else of its chip stands on it. A flipflop shim on PWR CSR1 (+4) inside a PWR built from another
    chip's CR1 shim stays (that example had its own CSR1 shim: shadowed; another chip's shim of the same generic
    class, covering all of its PWR, says nothing of this one), and PWR is narrowed to what lies
    before it; a shim on CR2 (+8), a register the PWR example models, then lies outside the narrowed PWR and
    stays too; FDCAN message RAM past FDCAN1's registers stays and FDCAN1 takes its register window widened to
    0x100 (registers end at +0x2F4: it ends at +0x300); a block with no example of its class models nothing,
    whatever its registers. Catches: the f777 pwrCsr1 and every shim under a register-less block dropped as
    'covered', a narrowed block that still covers what stays, a shim dropped that no block covers any more
    (pwrCr2), a register window cut at the last listed register instead of the 0x100 boundary."""
    known = [K(type="Timers.STM32_Timer", layout=TIM_LAYOUT),
             K(type="Python.PythonPeripheral", layout=frozenset({("CR1", 0), ("CSR1", 4), ("CR2", 8)}), shadowed={4},
               chip="stm32f746", renode_name="pwrCr1"),
             K(type="Python.PythonPeripheral", layout=frozenset({("CR1", 0), ("CSR1", 4)}), chip="stm32h7", renode_name="pwr"),
             K(type="CAN.FDCAN", layout=frozenset({("CCCR", 0x18)}))]
    model = {"peripherals": {
        "timer5": _g("Timers.STM32_Timer", 0x40000C00, 0x400, (0x40000C00, 0x40000C50)),
        "pwr": dict(_g("Python.PythonPeripheral", 0x40007000, 0x400, (0x40007000, 0x4000700C)), example=("stm32f746", "pwrCr1")),
        "fdcan1": _g("CAN.FDCAN", 0x4000A400, 0xC00, (0x4000A400, 0x4000A6F4)),
        "lone": _g("Misc.Lone", 0x50000000, 0x400)}}
    rest = {"tick": {"addr": 0x40000C24}, "pwrCsr1": {"addr": 0x40007004}, "pwrCr2": {"addr": 0x40007008}, "ram": {"addr": 0x4000AC00},
            "shim": {"addr": 0x50000010}, "far": {"addr": 0x60000000}}
    gone = M.fit_inside(model, rest, lambda e: [e["addr"]], known)
    assert gone == {"tick"}, gone
    p = model["peripherals"]
    assert (p["pwr"]["addr"], p["pwr"]["size"]) == (0x40007000, 4), p["pwr"]
    assert (p["fdcan1"]["addr"], p["fdcan1"]["size"]) == (0x4000A400, 0x300), p["fdcan1"]
    assert (p["lone"]["addr"], p["lone"]["size"]) == (0x50000000, 0x10), p["lone"]
    assert (p["timer5"]["addr"], p["timer5"]["size"]) == (0x40000C00, 0x400)
    assert len(model["notes"]) == 3 and any("pwr: narrowed to <0x40007000, +0x4> clear of pwrCsr1" == n
                                            for n in model["notes"]), model["notes"]


def test_drop_blocks_and_flatten_keep_multiline_entries_whole(work):
    """drop_blocks removes a named entry with its multi-line '@ { }' registration (whose '}' stands in the
    first column) and a Python script's lines, and nothing else; flatten inlines 'using' files, './'-relative
    from the including file, each once. Catches: the '}' line read as a new declaration (the block's tail
    left behind), a script line 'x: 1' read as a declaration, a file included twice."""
    text = textwrap.dedent('''\
        a: Memory.MappedMemory @ {
            sysbus 0x1000;
            sysbus 0x2000
        }
            size: 0x10
        py: Python.PythonPeripheral @ sysbus 0x3000
            script: \'\'\'
        x: 1
        \'\'\'
        b: Timers.T @ sysbus 0x4000
        ''')
    assert M.drop_blocks(text, {"a", "py"}).strip() == "b: Timers.T @ sysbus 0x4000"
    (work / "platforms" / "cpus").mkdir(parents=True)
    (work / "platforms" / "cpus" / "base.repl").write_text("base: Memory.MappedMemory @ sysbus 0x0\n")
    top = work / "platforms" / "cpus" / "top.repl"
    top.write_text('using "./base.repl"\nusing "platforms/cpus/base.repl"\ntop: Timers.T @ sysbus 0x10\n')
    flat = M.flatten(top.resolve(), work.resolve())
    assert flat.count("base: Memory.MappedMemory") == 1 and "top: Timers.T" in flat, flat


def _family(work):
    """demo_b, whose SVD lists the NVIC, with a ticker shim on TIM3's CNT, a variant (declares its own rng over the generated TIM4's
    address, a shim inside USART2's registers in the '<address, +size>' form, and a block named like a
    generated one) and a board that hangs a button on a block the generator leaves out."""
    R, pairs, svds = C.demo_family(work)
    odd = {"name": "ODD", "base": 0x50070000, "regs": [C.reg("Q", 0)]}
    nvic = {"name": "NVIC", "base": 0xE000E000, "regs": [C.reg("ISER0", 0x100)]}     # some SVDs list the core's blocks
    svds["demo_b"].write_text(C.chip_svd("DEMOB", timers=(2, 3, 4), usarts=(1, 2, 3), extra=[odd, nvic]), encoding="utf-8")
    b = C.chip_repl(timers=(2, 3, 4), usarts=(1, 2, 3)).replace("usart3:", "uart3:")
    b += ("\nodd: Timers.Odd @ sysbus 0x50070000\n\nbutton: Miscellaneous.Button @ odd 1\n"
          "\ntick3: Python.PythonPeripheral @ sysbus 0x40000424\n    size: 0x4\n")
    cpus = R / "platforms" / "cpus"
    (cpus / "demo_b.repl").write_text(b, encoding="utf-8")
    (cpus / "demo_bplus.repl").write_text('using "./demo_b.repl"\nrng: Python.PythonPeripheral @ sysbus 0x40000800\n'
                                          '    size: 0x4\ntimer2: Python.PythonPeripheral @ sysbus 0x60000000\n    size: 0x4\n'
                                          'usart2Shim: Python.PythonPeripheral @ sysbus <0x40004810, +0x4>\n')
    return R, pairs, svds


def test_hybrid_keeps_shipped_names_and_yields_to_variants(work):
    """demo_b's hybrid, learning from demo_a: the generated usart3 takes the shipped name uart3; TIM4, where a
    variant declares its own rng, and USART2, inside whose registers (+0x10, not its base) the variant
    declares a shim at '<address, +size>' (as stm32f412 declares its usart6), are left out and counted as
    yielded; the ticker shim on TIM3's CNT goes (the timer models CNT) and is counted covered; a generated block named like a variant's
    block (timer2) is suffixed _gen; ODD (no class) is gone and counted left out, and the board button hung on
    it is pruned; the PWR shims stay (the PWR example models neither) with the generated pwr narrowed to CR1;
    the shipped NVIC stays though the SVD lists one at its address (the generator writes no core blocks).
    When the variant declares a uart3 of its own, the generated USART3 keeps its own name (the variant's block
    is the one boards mean by uart3). Catches: a board's 'uart3' reference broken, two blocks at the variant's
    address (E39), two timer2 blocks, a block on a missing parent (Renode rejects the file), pwrCsr1 dropped
    under a shim, a generated block taking (and then suffixing) a name a variant declares, a dependent's
    '<address, +size>' registration or one off the generated block's base not seen (two blocks over one
    register), a covered shim not reported, the shipped NVIC replaced by nothing (every interrupt line gone)."""
    R, pairs, svds = _family(work)
    known = G.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    text, st = M.hybrid(R / "platforms/cpus/demo_b.repl", svds["demo_b"], known, C.CATALOGUE, R, work)
    assert st["yielded"] == ["timer4", "usart2"] and st["left_out"] == ["ODD"], st
    assert "timer4" not in text and "0x40000800" not in text, text
    assert "uart3: UART.STM32F7_USART @ sysbus <0x40004C00, +0x400>" in text and "usart3" not in text
    assert "timer2_gen: Timers.STM32_Timer" in text and "\ntimer2:" not in text
    assert "button" not in text and any("button" in n for n in st["pruned"]), st["pruned"]
    assert "pwrCsr1: Python.PythonPeripheral @ sysbus 0x40007004" in text and st["covered"] == ["tick3"], st
    assert "tick3" not in text and "usart2" not in text and "0x40004800" not in text, text
    assert "nvic: IRQControllers.NVIC @ sysbus 0xE000E000" in text and "    nvic: nvic" in text, text
    assert "pwrCr1: Python.PythonPeripheral @ sysbus <0x40007000, +0x4>" in text, text
    assert (work / "demo_b.gen.repl").is_file()
    G.read_repl(work / "demo_b.gen.repl")
    variant = R / "platforms/cpus/demo_bplus.repl"         # the variant declares a uart3 of its own
    variant.write_text(variant.read_text() + "uart3: Python.PythonPeripheral @ sysbus 0x60001000\n    size: 0x4\n")
    text, st = M.hybrid(R / "platforms/cpus/demo_b.repl", svds["demo_b"], known, C.CATALOGUE, R)
    assert "usart3: UART.STM32F7_USART @ sysbus <0x40004C00, +0x400>" in text and "uart3" not in text, text


def test_hybrid_gives_a_shipped_name_to_one_generated_block_only(work):
    """A TrustZone part's shipped usart2 is registered at both its non-secure and its secure address, and the SVD
    lists USART2 and SEC_USART2 there: the generated USART2 (the lower address) takes the name usart2 and
    SEC_USART2 keeps its own, both in the hybrid. Catches: both generated blocks renamed usart2, one of them
    then lost (the firmware's secure or non-secure view of the UART unimplemented)."""
    R, _, svds = C.demo_family(work)
    sec = {"name": "SEC_USART2", "base": 0x50004800, "derived": "USART1", "irqs": {"SEC_USART2": 60}}
    svds["demo_b"].write_text(C.chip_svd("DEMOB", timers=(2, 3), usarts=(1, 2, 3), extra=[sec], cpu="CM33"),
                              encoding="utf-8")
    b = C.chip_repl(timers=(2, 3), usarts=(1, 2, 3)).replace(
        "usart2: UART.STM32F7_USART @ sysbus 0x40004800", "usart2: UART.STM32F7_USART @ { sysbus 0x40004800; sysbus 0x50004800 }")
    (R / "platforms/cpus/demo_b.repl").write_text(b, encoding="utf-8")
    known = G.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    text, st = M.hybrid(R / "platforms/cpus/demo_b.repl", svds["demo_b"], known, C.CATALOGUE, R)
    assert "usart2: UART.STM32F7_USART @ sysbus <0x40004800, +0x400>" in text, text
    assert "sec_usart2: UART.STM32F7_USART @ sysbus <0x50004800, +0x400>" in text and st["generated"] == 7, (text, st)


RUNNER = '''
import re, sys
from pathlib import Path
shadow = Path(sys.argv[0]).resolve().parents[1]
suites = [a for a in sys.argv[1:] if a.endswith(".robot")]
out = ['<robot>']
for s in suites:
    out.append(f'<suite source="{s}">')
    for name, want in re.findall(r"^(\\w[\\w ]*)\\n\\s+Requires (\\w+)", Path(s).read_text(), re.M):
        ok = f"\\n{want}:" in (shadow / "platforms" / "cpus" / "demo_b.repl").read_text()
        out.append(f'<test name="{name}"><status status="{"PASS" if ok else "FAIL"}"/></test>')
    out.append("</suite>")
Path("robot_output.xml").write_text("".join(out) + "</robot>")
'''


def test_compare_main_runs_reference_then_hybrid_suites(work):
    """With no reference results the suites that load a paired NVIC chip are first run on the unmodified shadow
    (a stand-in runner: a test passes when the chip file declares the block it requires), then each chip's hybrid is put in
    the shadow, its officially passing suites rerun, and the shipped file put back; demo_b's test that needs
    pwrCsr1 still passes, one that needs odd (left out) does not. Suites are found through a .resc and a board.
    Run again with those results and one chip named: only that chip's hybrid suites run. demo_c, a paired chip
    with no NVIC (a RISC-V PLIC), is not judged: the generator writes NVIC wiring only. Catches: the shadow
    left holding the hybrid, a suite reached only through a board not run, a lost test reported as kept, the
    reference run skipped, or rerun when its results exist, a non-NVIC chip's hybrid judged (an NVIC model of
    a RISC-V part)."""
    R, pairs, svds = _family(work)
    (R / "platforms/cpus/demo_c.repl").write_text("plic: IRQControllers.PlatformLevelInterruptController @ sysbus 0x0C000000\n"
                                                 'cpu: CPU.RiscV32 @ sysbus\n    cpuType: "rv32imac"\n', encoding="utf-8")
    (work / "DEMOC.svd").write_text(C.chip_svd("DEMOC", cpu=None), encoding="utf-8")
    pairs.write_text(pairs.read_text() + f"demo_c.repl\t{work / 'DEMOC.svd'}\n", encoding="utf-8")
    shadow = work / "shadow"
    import shutil
    shutil.copytree(R, shadow)
    (shadow / "tests").mkdir()
    (shadow / "tests" / "run_tests.py").write_text(RUNNER)
    (shadow / "renode").write_text("")
    (shadow / "platforms" / "boards").mkdir()
    (shadow / "platforms" / "boards" / "demo_board.repl").write_text('using "platforms/cpus/demo_b.repl"\n')
    (shadow / "scripts").mkdir()
    (shadow / "scripts" / "demo.resc").write_text("machine LoadPlatformDescription @platforms/boards/demo_board.repl\n")
    (shadow / "tests" / "demo_b.robot").write_text(
        "*** Test Cases ***\nKeeps Shim\n    Requires pwrCsr1\nNeeds Odd\n    Requires odd\n"
        "# platforms/cpus/demo_a.repl is mentioned only in this comment\n"
        "*** Keywords ***\nSetup\n    Execute Script    ${RENODEKEYWORDS}/scripts/demo.resc\n")
    (shadow / "tests" / "demo_b.robot").write_text((shadow / "tests" / "demo_b.robot").read_text()
                                                    .replace("${RENODEKEYWORDS}/", ""))
    off = work / "official.xml"
    out = work / "cmp"
    runs, run = [], M.run_suites
    with C.patched(M, run_suites=lambda *a: runs.append(a) or run(*a)):
        M.main(R, shadow, off, pairs, out)
    assert [len(a) for a in runs] == [3, 4] and runs[1][3] == 2, runs     # the hybrid run counts its 2 tests
    rep = json.loads((out / "compare.json").read_text())
    assert off.is_file() and rep["demo_b"]["reference_tests"] == 2 and rep["demo_b"]["still_pass"] == 1, rep["demo_b"]
    assert rep["demo_b"]["lost"] == ["demo_b.robot::Needs Odd"] and rep["demo_a"]["note"].startswith("no officially")
    assert set(rep) == {"demo_a", "demo_b"}, rep                     # demo_c has no NVIC: not judged
    assert (shadow / "platforms/cpus/demo_b.repl").read_text() == (R / "platforms/cpus/demo_b.repl").read_text()
    assert M.official(off)[("demo_b.robot", "Keeps Shim")] == "PASS"
    with C.patched(M, run_suites=lambda *a: runs.append(a) or run(*a)):
        M.main(R, shadow, off, pairs, work / "cmp1", "demo_b")       # reference results exist: not rerun
    assert len(runs) == 3 and len(runs[2]) == 4, runs
    assert set(json.loads((work / "cmp1" / "compare.json").read_text())) == {"demo_b"}
    (shadow / "tests" / "run_tests.py").write_text("")       # a runner that runs nothing: no reference results
    try:
        C.run_script("compare.py", R, shadow, work / "none.xml", pairs, work / "cmp2")
        raise AssertionError("compare went on with no reference results")
    except SystemExit as e:
        assert str(e.code).startswith("reference run produced no results"), e.code


def test_run_suites_gives_every_test_its_own_limit(work):
    """The runner is allowed its per-suite time plus the runner's own per-test limit for every test the suites hold.
    Catches: a model whose firmware hangs (every test running to the limit, as on stm32l552's ramn suite) killing
    the run, and with it the chip's results, before its tests have their verdicts."""
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return type("P", (), {"stdout": "", "stderr": ""})()

    with C.patched(M.subprocess, run=fake_run), C.patched(M, renode_server=lambda shadow: (work, "Renode.dll")):
        assert M.run_suites(work, [work / "a.robot", work / "b.robot"], work / "o", 23) == {}
        assert seen["timeout"] == 2 * M.SUITE_SECONDS + 23 * M.TEST_SECONDS, seen
        assert M.run_suites(work, [work / "a.robot"], work / "o") == {} and seen["timeout"] == M.SUITE_SECONDS
    assert sorted(d.name for d in (work / "o").iterdir()) == ["try0", "try1"]
    assert str(M.TEST_SECONDS) == M.RUNNER_ARGS[M.RUNNER_ARGS.index("--test-timeout") + 1]


def test_runner_leaves_out_the_tests_renode_tags_for_this_host():
    """Renode tags the tests a host cannot run exclude_<host> / skip_<host> (exclude_windows, exclude_osx,
    exclude_linux): the runner is given this host's tags. Catches: on Linux, Renode's Windows exclusions applied
    (79 tests that run on Linux left out of the reference run) and Linux's own not."""
    host = {"win32": "windows", "darwin": "osx"}.get(sys.platform) or ("linux" if sys.platform.startswith("linux") else None)
    if host is None:
        raise unittest.SkipTest(f"no Renode test tag known for {sys.platform}")
    assert M.RUNNER_ARGS[:2] == ["--exclude", f"exclude_{host}"], M.RUNNER_ARGS
    assert M.RUNNER_ARGS[M.RUNNER_ARGS.index("--skip") + 1] == f"skip_{host}", M.RUNNER_ARGS
