"""modelgen/gen/stdata.py takes a chip's interrupts from ST's per-chip tables (stm32-data-generated) where
they cover a peripheral.  An SVD names a group of parts, so the data is used only where every part the name
stands for agrees; an SVD line ST files under another peripheral is dropped, one ST does not know is kept.
Each test writes the chip files it reads, so expectations come from the input, not from ST's real data."""
from __future__ import annotations

import json
import sys
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))
import stdata  # noqa: E402


def _chip(root: Path, name: str, interrupts: dict, peripherals: list, core="cm0"):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{name}.json").write_text(json.dumps({"name": name, "cores": [{
        "name": core,
        "interrupts": [{"name": k, "number": v} for k, v in interrupts.items()],
        "peripherals": peripherals}]}))


def _per(name, address, pairs):
    return {"name": name, "address": address,
            "interrupts": [{"signal": s, "interrupt": i} for s, i in pairs]}


def test_device_pattern_reads_x_as_any_part():
    pat, core = stdata.device_pattern("STM32L0x3")
    assert core is None and pat.match("STM32L053C8") and pat.match("STM32L073RZ") and not pat.match("STM32L151")
    pat, core = stdata.device_pattern("STM32H7x5_CM4")
    assert core == "cm4" and pat.match("STM32H745ZI") and not pat.match("STM32H743ZI")
    assert stdata.device_pattern("NRF52840") == (None, None)
    pat, _ = stdata.device_pattern("STM32L15xC")       # line L15x, any pin count, flash C
    assert pat.match("STM32L151RC") and pat.match("STM32L152CC") and not pat.match("STM32L151C8")


def test_a_core_suffix_keeps_only_parts_with_that_core(tmp_path):
    """STM32H7x5_CM4 is the CM4 view of the dual-core H745/H755; the single-core H725 and H7P5 match the
    pattern too but have no CM4. Catches: their peripherals mixed into H745's (PWR 129/132, IWDG 3)."""
    _chip(tmp_path, "STM32H745ZI", {"USART1": 37}, [_per("USART1", 0x40011000, [("GLOBAL", "USART1")])], core="cm4")
    _chip(tmp_path, "STM32H725ZG", {"IWDG": 3}, [_per("IWDG", 0x58004800, [("GLOBAL", "IWDG")])], core="cm7")
    _chip(tmp_path, "STM32H7P5ZI", {"PWR": 0}, [_per("PWR", 0x58024800, [("GLOBAL", "PWR")])], core="cm7")
    assert [f.stem for f in stdata.chips("STM32H7x5_CM4", tmp_path)] == ["STM32H745ZI"]
    assert set(stdata.for_device("STM32H7x5_CM4", tmp_path)) == {0x40011000}


def test_signals_sharing_a_line_each_get_it(tmp_path):
    irqs = {"DMA1_CHANNEL1": 9, "DMA1_CHANNEL2_3": 10}
    _chip(tmp_path, "STM32F030C6", irqs, [_per("DMA1", 0x40020000,
          [("CH1", "DMA1_CHANNEL1"), ("CH2", "DMA1_CHANNEL2_3"), ("CH3", "DMA1_CHANNEL2_3")])])
    d = stdata.for_device("STM32F030", tmp_path)
    assert d[0x40020000]["signals"] == {"CH1": 9, "CH2": 10, "CH3": 10}
    assert d[0x40020000]["irqs"] == irqs


def test_parts_that_disagree_give_no_answer(tmp_path):
    _chip(tmp_path, "STM32F030C6", {"USART1": 27}, [_per("USART1", 0x40013800, [("GLOBAL", "USART1")])])
    _chip(tmp_path, "STM32F031C6", {"USART1": 28}, [_per("USART1", 0x40013800, [("GLOBAL", "USART1")])])
    _chip(tmp_path, "STM32F031K6", {"TIM2": 15}, [_per("TIM2", 0x40000000, [("GLOBAL", "TIM2")])])
    d = stdata.for_device("STM32F03x", tmp_path)
    assert 0x40013800 not in d                    # 27 on one part, 28 on another
    assert d[0x40000000]["irqs"] == {"TIM2": 15}  # one part lacks TIM2: says nothing against it


def test_parts_naming_a_line_differently_still_agree(tmp_path):
    """F103xB calls line 24 TIM1_BRK, F103xG TIM1_BRK_TIM9: each signal is on the same line on both, so ST's
    data counts, under the naming with the most to say. Catches: timer1 left to the SVD alone."""
    _chip(tmp_path, "STM32F103CB", {"TIM1_BRK": 24}, [_per("TIM1", 0x40012C00, [("BRK", "TIM1_BRK")])])
    _chip(tmp_path, "STM32F103ZG", {"TIM1_BRK_TIM9": 24}, [_per("TIM1", 0x40012C00, [("BRK", "TIM1_BRK_TIM9")])])
    d = stdata.for_device("STM32F103", tmp_path)[0x40012C00]
    assert d["signals"] == {"BRK": 24} and d["irqs"] == {"TIM1_BRK_TIM9": 24}


def test_a_non_secure_block_st_files_under_its_secure_line_keeps_the_svds(tmp_path):
    """L552: ST lists the RTC at its non-secure address with RTC_S 3 alone; the SVD declares RTC 2 and RTC_S 3
    on that block (RM0438: 2 is the non-secure line). Catches: rtc wired to the secure line 3."""
    _chip(tmp_path, "STM32L552ZE", {"RTC_S": 3, "DMAMUX1_S": 28},
          [_per("RTC", 0x40002800, [("ALARM", "RTC_S"), ("WKUP", "RTC_S")]),
           _per("DMAMUX1", 0x40020800, [("OVR", "DMAMUX1_S")])])
    svd = {"name": "STM32L552", "peripherals": {
        "RTC": {"base": 0x40002800, "irqs": {"RTC": 2, "RTC_S": 3}},
        "DMAMUX1": {"base": 0x40020800, "irqs": {"DMAMUX1_OVR": 27, "DMAMUX1_OVR_S": 28}}}}
    stdata.apply(svd, tmp_path)
    assert svd["peripherals"]["RTC"]["irqs"] == {"RTC": 2}
    assert svd["peripherals"]["RTC"]["signals"] == {"ALARM": 2, "WKUP": 2}
    assert svd["peripherals"]["DMAMUX1"]["irqs"] == {"DMAMUX1_OVR": 27}


def test_apply_keeps_only_svd_lines_st_gives_to_no_one_else(tmp_path):
    _chip(tmp_path, "STM32L053C8", {"LPUART1": 29, "TIM22": 22},
          [_per("LPUART1", 0x40004800, [("GLOBAL", "LPUART1")]), _per("TIM22", 0x40011400, [("GLOBAL", "TIM22")])])
    svd = {"name": "STM32L0x3", "peripherals": {
        "LPUSART1": {"base": 0x40004800, "irqs": {"LPUSART1": 29, "TIM22": 22, "AES": 30}},
        "OTHER": {"base": 0x50000000, "irqs": {"X": 5}}}}
    assert stdata.apply(svd, tmp_path) == 1
    p = svd["peripherals"]["LPUSART1"]
    assert p["irqs"] == {"LPUART1": 29, "AES": 30}  # TIM22's line is TIM22's; 30 is unknown to ST, kept
    assert p["signals"] == {"GLOBAL": 29}
    assert svd["peripherals"]["OTHER"] == {"base": 0x50000000, "irqs": {"X": 5}}


def test_no_data_changes_nothing(tmp_path):
    svd = {"name": "STM32F103xx", "peripherals": {"A": {"base": 1, "irqs": {"A": 3}}}}
    assert stdata.apply(svd, tmp_path / "missing") == 0
    assert svd["peripherals"]["A"]["irqs"] == {"A": 3}
