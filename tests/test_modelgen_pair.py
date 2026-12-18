"""pair.py pairs a shipped Renode chip only with an SVD that describes that chip: one that has a peripheral at
nearly every address the model has, for the model's core, named like the model's part or maker, ranked by how
far its source is trusted, then by how closely it names the part.

A wrong pair poisons everything after it: evaluate.py and compare.py judge a generated model against a chip
it was never meant to be, and svdrepl.learn takes another chip's blocks as this chip's examples. Each test
writes a small Renode folder, SVDs and samples.json, so what should pair is read off the inputs.
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402
import pair as M  # noqa: E402
import svdrepl as G  # noqa: E402

from quality import properties as P  # noqa: E402

TIMERS, USARTS = (2, 3, 4), (1, 2, 3)


def test_cpu_fits_judges_every_cortex_m_and_leaves_unknown_ones_open():
    """An SVD for a core the model does not have is refused (CM4 for a cortex-m7 model, a RISC-V file for a
    Cortex-M model); CM85, CM35P and Alif's M55-HE fit their models; a Cortex-M-class name the core table
    lacks (ARMV81MML), or a model core it lacks, cannot be judged, and neither can a side that names none.
    Catches: the right SVD of an M85 / M55 chip refused as 'not Cortex-M', an EZH-V coprocessor file paired
    with a Cortex-M33 model."""
    assert M._cpu_fits("CM85", {"cortex-m85"}) and M._cpu_fits("CM35P", {"cortex-m35p"})
    assert M._cpu_fits("M55-HE", {"cortex-m55"}) and M._cpu_fits("CM0PLUS", {"cortex-m0+", "cortex-m4"})
    assert not M._cpu_fits("CM4", {"cortex-m7"}) and not M._cpu_fits("RV32IMAC", {"cortex-m33"})
    assert not M._cpu_fits("EZHV", {"cortex-m33"}) and M._cpu_fits("RV32IMAC", {G.UNKNOWN_CORE} - {G.UNKNOWN_CORE})
    assert M._cpu_fits("ARMV81MML", {"cortex-m55"}) and M._cpu_fits("CM4", {G.UNKNOWN_CORE})
    assert M._cpu_fits(None, {"cortex-m4"}) and M._cpu_fits("CM4", set())


def test_names_relate_through_a_shared_run_with_x_as_any_part():
    """K6xF (a class vendor token of nxp-k6xf) ~ MK64F12 (an x among capitals stands for any part), sifive-fu540 ~ SiFive-Community; ut32m0r500
    shares no run of three with STM32F7x or ST. An x after an x (LPC43xx) or a capital (STM32U5Fx) stands for a part too, as the generator
    reads a class family (svdrepl.wildcard). A run is symmetric (property). Catches: ut32m0r500 paired
    with STM32F7x by addresses alone, the K6xF model refused its MK64F12 file, pair.py and the generator
    reading an x in a family differently."""
    assert M._related(["nxp-k6xf", "K6xF"], ["MK64F12"]) and M._related(["sifive-fu540"], ["SiFive-Community"])
    assert M._run(G.wildcard("LPC43xx"), G.wildcard("LPC4357")) == 7 == len("LPC4357")
    assert M._run(G.wildcard("STM32U5Fx"), G.wildcard("STM32U5F9")) == 9      # an x after a capital (U5Fx, LPC11Uxx)
    assert not M._related(["ut32m0r500", "Gaisler", "CAES"], ["STM32F7x", "STMicro", "ST"])
    P.for_all(lambda rng: ("".join(rng.choice("AB?C1") for _ in range(rng.randint(0, 6))),
                           "".join(rng.choice("AB?C1") for _ in range(rng.randint(0, 6)))),
              lambda ab: M._run(*ab) == M._run(ab[1], ab[0]), seeds=range(80))


def test_trustzone_alias_and_containment_count_an_address():
    """An Armv8-M SVD lists a peripheral at its secure alias (0x50011000) where the model has the non-secure
    one (0x40011000): based there on a TrustZone SVD only. A shim inside an SVD block's span (PWR+4) is
    covered, though nothing is based there. Catches: an L5 / U5 model refused its own SVD, a CM4 SVD given
    addresses it does not have."""
    x = {"bases": {0x50011000: ["SEC_USART1"]}, "tz": True, "spans": [(0x40007000, 0x40007400)]}
    assert M._based(x, 0x40011000) == ["SEC_USART1"] and M._based(dict(x, tz=False), 0x40011000) is None
    assert M._inside(x, 0x40007004) and not M._inside(x, 0x40007400)


def _svd(work, name, cpu="CM4", timers=TIMERS, usarts=USARTS, vendor_dir="Demo", **kw):
    d = work / "dl" / "svd" / vendor_dir
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.svd"
    f.write_text(C.chip_svd(name, timers=timers, usarts=usarts, cpu=cpu, **kw), encoding="utf-8")
    return f


def _sample(f, device, source="vendor-mirror", score=10, **kw):
    return dict({"file": str(f), "device": device, "defects": [], "score": score, "source": source}, **kw)


def test_pair_chooses_the_trusted_closest_device_file_and_refuses_impostors(work):
    """demo_x (cortex-m4) has seven based blocks. Its candidates: the vendor-mirror DEMOX file (the pair); a
    community copy with a higher score (a weaker source never outranks a stronger one); a family file DEMOXx6
    (a device file first); a CM7 file and an unrelated Gaisler file at the same addresses, both of the
    strongest source (refused: wrong core, names share nothing); a superseded and a defective file (not
    read). demo_y's two core files each cover too little and pair as one description, the second listed in
    the third column; demo_z matches nothing; a variant of demo_x (it uses demo_x's file) is not a model of
    its own. Catches: score before source, a family file over the device's own, the CM7 or Gaisler file
    paired, a multi-core chip left unpaired."""
    R = C.renode_tree(work / "renode", {
        "demo_x": C.chip_repl(timers=TIMERS, usarts=USARTS),
        "demo_xvariant": 'using "platforms/cpus/demo_x.repl"\nextra: Memory.MappedMemory @ sysbus 0x30000000\n    size: 0x100\n',
        "demo_y": C.chip_repl(timers=TIMERS, usarts=USARTS).replace("cortex-m4", "cortex-m33"),
        "demo_z": "\n".join(f"b{i}: Timers.T @ sysbus 0x{0x60000000 + 0x1000 * i:X}" for i in range(6))})
    good = _svd(work, "DEMOX")
    weak = _svd(work, "DEMOX", vendor_dir="Demo-Community")
    fam = _svd(work, "DEMOXx6")
    cm7 = _svd(work, "DEMOX_CM7", cpu="CM7")
    gaisler = _svd(work, "UT32M0R500", cpu=None, vendor_dir="Gaisler")
    gaisler.write_text(gaisler.read_text().replace("<vendor>Demo</vendor>", "<vendor>Gaisler</vendor>"))
    core0 = _svd(work, "DEMOY_CM33_CORE0", cpu="CM33", timers=(2,), usarts=(1, 2, 3))
    core1 = _svd(work, "DEMOY_CM33_CORE1", cpu="CM33", timers=(3, 4), usarts=())
    core1.write_text(core1.read_text().replace("<name>USART1</name>", "<name>UNUSED</name>")
                     .replace("0x40011000", "0x70011000"))
    samples = C.write_json(work / "samples.json", {"svd": [
        _sample(good, "DEMOX"), _sample(weak, "DEMOX", source="community", score=99), _sample(fam, "DEMOXX6"),
        _sample(cm7, "DEMOX_CM7", source="vendor"), _sample(gaisler, "UT32M0R500", source="vendor"),
        _sample(core0, "DEMOY_CM33_CORE0"), _sample(core1, "DEMOY_CM33_CORE1"),
        _sample(good, "OLD", superseded_by=str(good)), dict(_sample(good, "BAD"), defects=["parse"])]})
    out = work / "pairs.tsv"
    M.main(R, samples, out)
    rows = sorted(line.split("\t") for line in out.read_text().splitlines() if line)
    assert rows == [["demo_x.repl", str(good)], ["demo_y.repl", str(core0), str(core1)]], rows


def test_rank_prefers_source_then_name_then_device_file_then_one_file():
    """The ranking key alone, on covering candidates that differ in one thing each: a stronger source wins
    whatever else; then the name closer to the model's; then a device file over a family (x) file; then a
    single file over a multi-core union. Catches: any of the four reordered."""
    X = {0: {"strength": 2, "device": "DEMOX", "name": "DEMOX", "score": 1},
         1: {"strength": 0, "device": "DEMOX", "name": "DEMOX", "score": 9},
         2: {"strength": 2, "device": "DEMOQ", "name": "DEMOQ", "score": 9},
         3: {"strength": 2, "device": "DEMOX", "name": "DEMOXx6", "score": 9},
         4: {"strength": 2, "device": "DEMOX_CM33_CORE0", "name": "DEMOX_CM33_CORE0", "score": 9}}
    key = M.rank_key("demo_x", X)
    assert max([(1,), (0,)], key=lambda c: key((c, {1, 2}))) == (0,)
    assert max([(2,), (0,)], key=lambda c: key((c, {1, 2}))) == (0,)
    assert max([(3,), (0,)], key=lambda c: key((c, {1, 2}))) == (0,)
    assert max([(4, 0), (0,)], key=lambda c: key((c, {1, 2}))) == (0,)


def test_pair_counts_secure_aliases_shims_inside_a_block_and_leaves_out_bit_band(work):
    """demo_s (cortex-m33) is described by a TrustZone SVD that lists every block at its secure alias only
    (0x5...): the model's 0x4... addresses find it there. demo_p (cortex-m4) has five blocks at SVD bases, two
    PWR shims inside the PWR block and two bit-band regions: the shims count as covered, the bit-band regions
    are no SVD's to cover. demo_w shares only half its addresses with DEMOP (judged, not paired); demo_tiny has
    too few blocks to judge. DEMOS_CM33 names one core of a chip whose other core has no file: it pairs alone.
    Catches: an L5 / U5 model with no candidate SVD because an SVD's blocks were indexed only at the secure
    bases it lists, a model refused for its shims (5 of 7 based) or for its bit-band regions (7 of 9), a
    half-matching model paired."""
    regs = dict(timers=(2, 3), usarts=(1, 2))
    p = C.chip_repl(**regs).replace("pwrCsr1", "pwrCr2").replace("0x40007004", "0x40007008")
    p += "".join(f"\nbb{i}: Miscellaneous.BitBanding @ sysbus 0x{a:X}\n    peripheralBase: 0x{a - 0x2000000:X}\n"
                 for i, a in enumerate((0x22000000, 0x42000000)))
    p += "\npwrCsr1: Python.PythonPeripheral @ sysbus 0x40007004\n    size: 0x4\n"
    R = C.renode_tree(work / "renode", {
        "demo_s": C.chip_repl(timers=TIMERS, usarts=USARTS).replace("cortex-m4", "cortex-m33"),
        "demo_p": p,
        "demo_w": C.chip_repl(**regs, shims=False)
        + "".join(f"\nw{i}: Timers.T @ sysbus 0x{0x60000000 + 0x1000 * i:X}\n" for i in range(4)),
        "demo_tiny": "a: Timers.T @ sysbus 0x40000000\nb: Timers.T @ sysbus 0x40000400\n"})
    tz = _svd(work, "DEMOS_CM33", cpu="CM33")
    tz.write_text(tz.read_text().replace("<baseAddress>0x4", "<baseAddress>0x5"))
    plain = _svd(work, "DEMOP", **regs)
    samples = C.write_json(work / "samples.json", {"svd": [_sample(tz, "DEMOS_CM33"), _sample(plain, "DEMOP")]})
    out = work / "pairs.tsv"
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        M.main(R, samples, out)
    rows = sorted(line.split("\t") for line in out.read_text().splitlines() if line)
    assert rows == [["demo_p.repl", str(plain)], ["demo_s.repl", str(tz)]], (rows, log.getvalue())
    lines = {line.split()[0]: line for line in log.getvalue().splitlines() if line.strip()}
    assert lines["demo_p"].split()[3] == "7/7" and lines["demo_w"].split()[1] == "no", lines
    assert "demo_tiny" not in lines, lines


def test_pair_needs_names_that_agree_and_a_name_relating_the_file_to_the_model(work):
    """acme_q's only candidate, QQ7 (filed under Misc), names nothing of the model but its vendor (Acme): that
    relates it, and it pairs. demo_n's DEMON has a peripheral at every address of demo_n, but under names
    that name none of its blocks (ZZA1 for usart1): not paired. Each model sees the other's file at the same
    addresses and refuses it: nothing relates them. Catches: the SVD's vendor not read (acme_q left with no
    file), a file paired on addresses alone whatever its blocks are called."""
    R = C.renode_tree(work / "renode", {"acme_q": C.chip_repl(timers=TIMERS, usarts=USARTS),
                                        "demo_n": C.chip_repl(timers=TIMERS, usarts=USARTS)})
    qq = _svd(work, "QQ7", vendor_dir="Misc")
    qq.write_text(qq.read_text().replace("<vendor>Demo</vendor>", "<vendor>Acme</vendor>"))
    dn = _svd(work, "DEMON")
    dn.write_text(dn.read_text().replace("USART", "ZZA").replace("TIM", "ZZB").replace("PWR", "ZZC"))
    samples = C.write_json(work / "samples.json", {"svd": [_sample(qq, "QQ7"), _sample(dn, "DEMON")]})
    out = work / "pairs.tsv"
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        M.main(R, samples, out)
    rows = sorted(line.split("\t") for line in out.read_text().splitlines() if line)
    assert rows == [["acme_q.repl", str(qq)]], (rows, log.getvalue())
    assert "names 0.00" in next(line for line in log.getvalue().splitlines() if line.startswith("demo_n")), log.getvalue()
