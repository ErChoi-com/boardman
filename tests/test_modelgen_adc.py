"""The ADC recipe checker and build script (modelgen/adc).

They read the chips' SVDs and the manuals' text. By default those are the stand-ins in tests/data/modelgen_adc:
ADC blocks cut from the SVDs that may be shared, the others fetched by tests/fetch_modelgen_svds.py, and manual
stand-ins holding only contents, figure numbers and the names on cited pages (modelgen/adc/make_test_manuals.py),
since the manuals may not be copied. SVD_ROOT and MANUALS point them at the full downloads instead."""
import copy
import json
import os
import sys
from pathlib import Path

import pytest

ADC = Path(__file__).resolve().parent.parent / "modelgen" / "adc"
DATA = Path(__file__).resolve().parent / "data" / "modelgen_adc"
SVD = Path(os.environ.get("SVD_ROOT", DATA / "svd"))
MANUALS = Path(os.environ.get("MANUALS", DATA / "manuals"))
sys.path.insert(0, str(ADC.parent / "gen"))


def adc(name):
    """A module of modelgen/adc, imported with that folder on sys.path only while importing: left there, its
    run_tests.py would stand in for tests/run_tests.py in the rest of the suite."""
    import importlib
    saved = list(sys.path)
    sys.path.insert(0, str(ADC))
    try:
        return importlib.import_module(name)
    finally:
        sys.path[:] = saved

pytestmark = pytest.mark.skipif(
    not (SVD / "cmsis-svd-data" / "data" / "STMicro" / "STM32F103xx.svd").exists(),
    reason="SVDs not fetched: run tests/fetch_modelgen_svds.py")

CHIPS = ["stm32f103", "stm32f407", "stm32g431", "stm32c011", "stm32l151", "stm32g071", "stm32l476", "stm32h562",
         "stm32u575"]


def check(recipe, tmp_path):
    check_recipe = adc("check_recipe")
    p = tmp_path / "r.json"
    p.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
    return check_recipe.check(str(p), str(SVD), str(MANUALS))


def load(chip):
    return json.loads((ADC / "recipes" / f"{chip}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("chip", CHIPS)
def test_build_chips_have_no_faults(chip, tmp_path):
    faults, _ = check(load(chip), tmp_path)
    assert faults == []


def test_wrong_field_place_is_caught(tmp_path):
    r = load("stm32g431")
    r["fields"]["EOC"] = ["ISR", 3]
    faults, _ = check(r, tmp_path)
    assert any("field EOC" in f for f in faults)


def test_unmentioned_register_is_caught(tmp_path):
    r = load("stm32f407")
    del r["registers"]["JDR4"]
    faults, _ = check(r, tmp_path)
    assert any("JDR4" in f and "does not name" in f for f in faults)


def test_wrong_reset_is_caught(tmp_path):
    r = load("stm32g431")
    r["registers"]["CR"]["reset"] = "0x0"
    faults, _ = check(r, tmp_path)
    assert any("register CR: reset" in f for f in faults)


def test_svd_wrong_is_no_way_round_the_svd(tmp_path):
    """A recipe may overrule the SVD only by naming the place, with a source, and only where the two differ."""
    r = load("stm32l151")                          # its SVD gives SQR1.L four bits; the manual has five
    said = r.pop("svd_wrong")
    faults, _ = check(r, tmp_path)
    assert any("field L" in f for f in faults), faults
    faults, _ = check(dict(r, svd_wrong=dict(said, **{"CR1.reset": said["SQR1.L"]})), tmp_path)
    assert "svd_wrong CR1.reset: the SVD does not differ from the recipe there" in faults, faults
    faults, _ = check(dict(r, svd_wrong={"SQR1.L": "the SVD is wrong"}), tmp_path)
    assert faults == ["svd_wrong SQR1.L: no page of the manual is cited for it"]


def test_not_modelled_names_a_field_and_says_what_it_does(tmp_path):
    r = load("stm32l151")
    r["not_modelled"].update(NOSUCH="a thing", AWDEN="")
    faults, _ = check(r, tmp_path)
    assert sorted(faults) == ["not_modelled AWDEN: what it switches on is not given",
                              "not_modelled NOSUCH is not a field"]


def test_combination_not_allowed_is_caught(tmp_path):
    r = load("stm32f103")
    r["sections"]["enable"]["version"] = "aden_adrdy"
    faults, _ = check(r, tmp_path)
    assert any("goes only with" in f for f in faults) and any("needs field ADEN" in f for f in faults)


def test_none_fits_is_reported_not_filled(tmp_path):
    r = load("stm32c011")
    r["sections"]["power"] = {"version": "none_fits", "why": "test", "source": "RM0490 §16.4.2 p.292"}
    faults, _ = check(r, tmp_path)
    assert any("fits no version (test)" in f for f in faults)


def test_missing_source_is_caught(tmp_path):
    r = load("stm32c011")
    del r["sections"]["stop"]["source"]
    faults, _ = check(r, tmp_path)
    assert "section stop has no source" in faults


@pytest.mark.parametrize("change,expect", [
    (("RM0008 §11.11 Table 71 p.236", "RM0008 §11.11 Table 71 p.235"), "mentions none of"),
    (("RM0008 §11.4 p.223", "RM0008 §11.5 p.223"), "§11.5 is on p.224"),
])
def test_wrong_page_or_section_is_caught(change, expect, tmp_path):
    r = json.loads((ADC / "recipes" / "stm32f103.json").read_text(encoding="utf-8").replace(*change))
    faults, _ = check(r, tmp_path)
    assert any(expect in f for f in faults)


def test_wrong_figure_page_is_caught(tmp_path):
    r = json.loads((ADC / "recipes" / "stm32g431.json").read_text(encoding="utf-8").replace("Fig.117 p.638", "Fig.117 p.637"))
    faults, _ = check(r, tmp_path)
    assert any("Figure 117 is on p.638" in f for f in faults)


def test_build_replaces_the_block_and_names_the_class(tmp_path):
    build = adc("build")
    gen = "flash: Memory.MappedMemory @ sysbus 0x08000000\n    size: 0x4000\n\n" \
          "adc1: Analog.STM32_ADC @ sysbus <0x40012400, +0x400>\n    IRQ -> nvic@18\n\n" \
          "nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n"
    out = build.build(str(ADC / "recipes" / "stm32f103.json"), gen, str(SVD), str(MANUALS))
    assert "Analog.STM32_ADC" not in out
    assert "adc1: Analog.BoardmanAdc @ sysbus 0x40012400" in out
    assert "// needs: kicad_mcp/data/renode/BoardmanAdc.cs" in out
    assert "    IRQ -> nvic@18" in out and "    DMARequest -> dma1@1" in out
    out = build.set_memory(out, ["flash=0x08000000:0x20000"])
    assert "size: 0x20000" in out and out.count("flash:") == 1


def test_build_refuses_a_recipe_with_faults(tmp_path):
    build = adc("build")
    r = load("stm32f103")
    r["fields"]["EOC"] = ["SR", 3]
    p = tmp_path / "r.json"
    p.write_text(json.dumps(r))
    with pytest.raises(SystemExit):
        build.build(str(p), "adc1: Analog.STM32_ADC @ sysbus 0x40012400\n", str(SVD), str(MANUALS))


def test_every_version_is_in_the_module():
    cs = (ADC.parent.parent / "kicad_mcp" / "data" / "renode" / "BoardmanAdc.cs").read_text(encoding="utf-8")
    spec = json.loads((ADC / "sections.json").read_text(encoding="utf-8"))["sections"]
    for name, sec in spec.items():
        for v, d in sec.get("versions", {}).items():
            impl = d.get("implemented_by", f"{name} {v}").split()[1]
            if impl != "none":
                assert f'"{impl}"' in cs, f"{name} version {v} is not in BoardmanAdc.cs"


def test_the_adc_is_read_by_halves_and_bytes_as_by_words(tmp_path):
    """A half-word DMA or a byte read gets the part of the register that lies at its address, low byte first (Arm). SQR5 of the
    L151 holds what is written: six numbers of 5 bits. Catches: the upper half shifted by 8, or read as the lower one."""
    out = adc("build").build(str(ADC / "recipes" / "stm32l151.json"),
                             "adc: Analog.STM32_ADC @ sysbus 0x40012400\n\ndma1: DMA.STM32DMA @ sysbus 0x40026000\n\n"
                             "nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n", str(SVD), str(MANUALS))
    f = tmp_path / "l151.repl"
    f.write_text(out, encoding="utf-8")
    from test_modelgen_tools import _monitor
    sqr5, steps, want = 0x40012440, [], {}
    for i, value in enumerate((0x12345678, 0x2A5AC3E1, 0x3FFF0000, 0x0000FFFF)):
        steps += [f"sysbus WriteDoubleWord {sqr5:#x} {value:#x}", (f"W{i}", sqr5)]
        want[f"W{i}"] = value
        for size, n in (("Word", 2), ("Byte", 1)):
            for at in range(0, 4, n):
                steps.append((f"{size}{i}_{at}", sqr5 + at, size))
                want[f"{size}{i}_{at}"] = int.from_bytes(value.to_bytes(4, "little")[at:at + n], "little")
    got = _monitor("BoardmanAdc.cs", f, steps)
    assert got == want, {k: (hex(got[k]), hex(v)) for k, v in want.items() if got[k] != v}


@pytest.mark.parametrize("fault", ["", "faultConvertWhileOff"])
def test_l151_adc_converts_in_renode(tmp_path, fault):
    """The model built from the L151 recipe, driven in the real Renode as RM0038 chapter 12 says: ADONS follows ADON,
    a start with ADONS = 0 does nothing, EOC and DR after a conversion of the channel in SQR5 (not SQR3, as on F1),
    a read clears EOC, and
    (once RCNR = 0 says the new sequence is taken) with DELS = 001 the next channel waits until the data are read. The whole firmware test
    (modelgen/adc/tests/l151.c) needs a generated chip; this keeps its core in the suite."""
    out = adc("build").build(str(ADC / "recipes" / "stm32l151.json"),
                             "adc: Analog.STM32_ADC @ sysbus 0x40012400\n\n"
                             "dma1: DMA.STM32DMA @ sysbus 0x40026000\n\n"
                             "nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n", str(SVD), str(MANUALS))
    if fault:                                       # the module's planted fault: a start is taken while the ADC is off
        out = out.replace("    recipe:", f"    {fault}: true\n    recipe:")
    f = tmp_path / "l151.repl"
    f.write_text(out, encoding="utf-8")
    from test_modelgen_tools import _monitor
    sr, cr1, cr2, sqr1, sqr5, dr = (0x40012400 + o for o in (0x00, 0x04, 0x08, 0x30, 0x40, 0x58))
    adon, dels, swstart, scan = 1, 1 << 4, 1 << 30, 1 << 8
    eoc, adons = 1 << 1, 1 << 6

    def w(address, value):
        return f"sysbus WriteDoubleWord {address:#x} {value:#x}"
    a_moment = 'emulation RunFor "0.001"'
    got = _monitor("BoardmanAdc.cs", f, [
        "adc SetChannelVolts 5 1.65", "adc SetChannelVolts 1 0.825",
        w(sqr5, 5 | 1 << 5), a_moment, w(cr2, dels | swstart), a_moment, ("OFF", sr), w(sr, 0),
        w(cr2, adon | dels), ("ADONS_AT_ONCE", sr), w(cr2, adon | dels | swstart), a_moment,
        ("ON", sr), w(cr2, adon | dels | swstart), a_moment, ("CONVERTED", sr), ("CH5", dr), ("READ", sr),
        w(cr1, scan), w(sqr1, 1 << 20), a_moment, w(cr2, adon | dels | 1 << 10 | swstart), a_moment, ("FIRST", sr),
        a_moment, ("SCAN_CH5", dr), a_moment, ("SCAN_CH1", dr)])
    assert bool(got["OFF"] & eoc) == bool(fault), got
    if fault:
        return
    assert got["ADONS_AT_ONCE"] & adons == 0 and got["ON"] & (adons | eoc) == adons, got
    assert got["CONVERTED"] & eoc and not got["READ"] & eoc, got
    assert abs(got["CH5"] - 2048) < 4 and abs(got["SCAN_CH5"] - 2048) < 4 and abs(got["SCAN_CH1"] - 1024) < 4, {k: hex(v) for k, v in got.items()}


def test_puya_manual_contents_and_figures():
    check_recipe = adc("check_recipe")
    txt = MANUALS / "py32f030_rm.txt"
    toc = check_recipe.contents(str(txt))
    assert toc["14.10.8"] == (155, 155) and toc["14.3"][0] == 134
    assert check_recipe.figures(str(txt))["14-1"] == 134
    import re
    assert re.fullmatch(check_recipe.DOC, "PY32F030_RM") and re.fullmatch(check_recipe.DOC, "RM0490")


@pytest.mark.parametrize("edit,expect", [
    (lambda s: s["overrun"].pop("on"), "overrun: on is not given"),
    (lambda s: s["flags"]["EOC"].pop("when"), "EOC: when it is set"),
    (lambda s: s["flags"]["OVR"].pop("clear"), "flag OVR: how it clears"),
    (lambda s: s["data"].pop("align6"), "align6 is not given"),
    (lambda s: s["data"].pop("resolution"), "resolution is not given"),
])
def test_a_behaviour_left_out_is_not_filled_in(edit, expect, tmp_path):
    r = load("stm32c011")
    edit(r["sections"])
    faults, _ = check(r, tmp_path)
    assert any(expect in f for f in faults)
