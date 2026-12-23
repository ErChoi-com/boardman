"""modelgen/gen/evaluate.py's score() is the measure every generator change is judged by, so each kind of wrong
model must lower a number: a model that wires the right line numbers to the wrong outputs, reverses a DMA's
channels, copies a wrong channel count, drops a link to another block or adds a block the chip's file does not
have must not score like the shipped file.  Each test plants one error in a copy of a small shipped file and
checks that exactly the count it concerns drops, and that the old set-of-lines measure (kept so history stays
comparable) is blind to the wiring errors it is blind to."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))
import evaluate as EV  # noqa: E402

SHIPPED = """nvic: IRQControllers.NVIC @ sysbus 0xE000E000
    IRQ -> cpu@0

dma1: DMA.STM32DMA @ sysbus 0x40026000
    [0-6] -> nvic@[11, 12, 13, 14, 15, 16, 17]

i2c1: I2C.STM32F1_I2C @ sysbus 0x40005400
    EventInterrupt -> nvic@31
    ErrorInterrupt -> nvic@32

usart1: UART.STM32_UART @ sysbus 0x40011000
    -> nvic@37
    DMARequest -> dma1@4

timer2: Timers.STM32_Timer @ sysbus 0x40000000
    -> nvic@28
    frequency: 10000000
    initialLimit: 0xFFFFFFFF
"""


def _model():
    """The generated model that is the shipped file exactly."""
    p = {
        "dma1": {"type": "DMA.STM32DMA", "addr": 0x40026000, "props": {}, "from": "t",
                 "irqs": {"[0-6]": [11, 12, 13, 14, 15, 16, 17]}, "links": []},
        "i2c1": {"type": "I2C.STM32F1_I2C", "addr": 0x40005400, "props": {}, "from": "t",
                 "irqs": {"EventInterrupt": [31], "ErrorInterrupt": [32]}, "links": []},
        "usart1": {"type": "UART.STM32_UART", "addr": 0x40011000, "props": {}, "from": "t",
                   "irqs": {"IRQ": [37]}, "links": [("DMARequest", "dma1", [4])]},
        "timer2": {"type": "Timers.STM32_Timer", "addr": 0x40000000, "from": "t", "irqs": {"IRQ": [28]},
                   "props": {"frequency": "10000000", "initialLimit": "0xFFFFFFFF"}, "links": [],
                   "sourced": ["initialLimit"]},
    }
    return {"peripherals": p}


def _score(work, model):
    f = work / "chip.repl"
    f.write_text(SHIPPED)
    return {r["ship"]: r for r in EV.score(f, model)}


def _counts(rows):
    rows = [r for r in rows.values() if r["found"]]
    pr = [p for r in rows for p in r["props"].values()]
    return {"irq_ok": sum(r["irq_ok"] for r in rows), "irq_exact": sum(r["irq_exact"] for r in rows),
            "links_ok": sum(r["links_judged"] and r["links_ok"] for r in rows),
            "props_ok": sum(p["ok"] for p in pr)}


def test_the_shipped_file_itself_scores_full(work):
    """The baseline every planted error is measured from: all four blocks right on every count; '-> nvic@37'
    (no output name) is the class's default output, so the model's IRQ wire is the same wire."""
    c = _counts(_score(work, _model()))
    assert c == {"irq_ok": 4, "irq_exact": 4, "links_ok": 1, "props_ok": 2}, c


def test_swapped_event_and_error_lines_lower_the_exact_wiring_only(work):
    """I2C Event on 32 and Error on 31: the same set of lines, so the old measure cannot see it."""
    m = _model()
    m["peripherals"]["i2c1"]["irqs"] = {"EventInterrupt": [32], "ErrorInterrupt": [31]}
    r = _score(work, m)
    assert r["i2c1"]["irq_ok"] and not r["i2c1"]["irq_exact"]
    assert r["i2c1"]["wires_missing"] == [["ErrorInterrupt", 32], ["EventInterrupt", 31]] or \
        r["i2c1"]["wires_missing"] == [("ErrorInterrupt", 32), ("EventInterrupt", 31)]
    assert _counts(r)["irq_exact"] == 3


def test_reversed_dma_channels_lower_the_exact_wiring(work):
    m = _model()
    m["peripherals"]["dma1"]["irqs"] = {"[0-6]": [17, 16, 15, 14, 13, 12, 11]}
    r = _score(work, m)
    assert r["dma1"]["irq_ok"] and not r["dma1"]["irq_exact"]


def test_a_wrong_count_lowers_the_values_and_says_where_it_came_from(work):
    """initialLimit is the generator's own (sourced); frequency copied from an example: each is counted under
    its kind, so a wrong sourced value and a wrong copied one are told apart."""
    m = _model()
    m["peripherals"]["timer2"]["props"] = {"frequency": "8000000", "initialLimit": "0xFFFF"}
    r = _score(work, m)
    p = r["timer2"]["props"]
    assert p["initialLimit"]["kind"] == "sourced" and not p["initialLimit"]["ok"]
    assert p["frequency"]["kind"] == "copied" and not p["frequency"]["ok"]
    assert _counts(r)["props_ok"] == 0
    m["peripherals"]["timer2"]["props"] = {"frequency": "10000000", "initialLimit": "4294967295"}
    assert _counts(_score(work, m))["props_ok"] == 2          # 0xFFFFFFFF and 4294967295 are one value


def test_a_missing_link_lowers_the_links(work):
    m = _model()
    m["peripherals"]["usart1"]["links"] = []
    r = _score(work, m)
    assert r["usart1"]["links_judged"] and not r["usart1"]["links_ok"] and r["usart1"]["irq_exact"]
    assert _counts(r)["links_ok"] == 0


def test_a_link_to_the_wrong_block_lowers_the_links(work):
    """A link is judged by its target's address, not its name: dma1@5 and a renamed dma both count."""
    m = _model()
    m["peripherals"]["usart1"]["links"] = [("DMARequest", "dma1", [5])]
    assert _counts(_score(work, m))["links_ok"] == 0
    m = _model()
    m["peripherals"]["dma"] = m["peripherals"].pop("dma1")
    m["peripherals"]["usart1"]["links"] = [("DMARequest", "dma", [4])]
    r = _score(work, m)
    assert _counts(r)["links_ok"] == 1 and not r["dma1"]["name_ok"]


def test_an_extra_block_is_counted_not_hidden(work):
    """A block the shipped file does not have is no shipped row: one() counts it (extra) among the blocks at the
    SVD's addresses, and score() leaves every shipped row as it was."""
    m = _model()
    m["peripherals"]["spi9"] = {"type": "SPI.STM32SPI", "addr": 0x40013000, "props": {}, "irqs": {"IRQ": [35]},
                                "from": "t", "links": []}
    r = _score(work, m)
    assert set(r) == {"nvic", "dma1", "i2c1", "usart1", "timer2"} or set(r) == {"dma1", "i2c1", "usart1", "timer2"}
    assert _counts(r) == _counts(_score(work, _model()))


def test_losses_name_each_count_that_got_worse():
    """A block right on every count before and wired wrong now is a loss on 'wiring'; an eval file from before
    the exact wiring was scored does not make every block a wiring loss."""
    prev = {"c": {"wrong": [], "irq_exact": 4}}
    now = {"c": {"wrong": [{"ship": "i2c1", "found": True, "type_ok": True, "irq_ok": True, "irq_exact": False,
                            "links_ok": True, "props": {}}]}}
    assert EV.losses(prev, now) == [(("c", "i2c1"), ["wiring"])]
    old = {"c": {"wrong": [{"ship": "x", "found": True, "type_ok": False, "irq_ok": True}]}}
    assert EV.losses(old, now) == []
    assert EV.losses(copy.deepcopy(now), now) == []


def test_a_port_routed_to_the_wrong_input_lowers_the_links(work):
    """'[0-15] -> syscfg#1@[0-15]' is judged with its input number: port B on input 1 matches the shipped file,
    on input 0 (or straight to the EXTI) it does not. Catches: per-port links read as nothing, so a model
    wiring every port onto one line scores like the chip's file."""
    shipped = ("exti: IRQControllers.STM32F4_EXTI @ sysbus 0x40013C00\n\n"
               "syscfg: Miscellaneous.STM32_SYSCFG @ sysbus 0x40013800\n    [0-15] -> exti@[0-15]\n\n"
               "gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40020400, +0x400>\n    [0-15] -> syscfg#1@[0-15]\n")
    f = work / "f7.repl"
    f.write_text(shipped)

    def model(link):
        return {"peripherals": {
            "exti": {"type": "IRQControllers.STM32F4_EXTI", "addr": 0x40013C00, "props": {}, "irqs": {}, "links": [],
                     "from": "t"},
            "syscfg": {"type": "Miscellaneous.STM32_SYSCFG", "addr": 0x40013800, "props": {}, "irqs": {},
                       "links": [("[0-15]", "exti", list(range(16)))], "from": "t"},
            "gpioPortB": {"type": "GPIOPort.STM32_GPIOPort", "addr": 0x40020400, "props": {}, "irqs": {},
                          "links": [link], "from": "t"}}}
    ok = lambda link: {r["ship"]: r for r in EV.score(f, model(link))}["gpioPortB"]["links_ok"]
    assert ok(("[0-15]", "syscfg#1", list(range(16))))
    assert not ok(("[0-15]", "syscfg#0", list(range(16))))
    assert not ok(("[0-15]", "exti", list(range(16))))


def test_linksplit_says_whose_fault_each_wrong_link_is(work):
    """A port's link straight to the EXTI line (Renode's F4 form) where the SVD puts EXTICR in SYSCFG is
    Renode's fault, and so is the routed link Renode lacks; a routed link for a pin Renode's per-port file
    leaves out (H7's PK8-15) is ours; a wake-up line Renode's file has no link for cannot be compared; a timer's
    pin link Renode has and we lack is ours, as is a link to a block we did not make. Catches: Renode's
    known-wrong port wiring counted as our fault, or our missing pin functions hidden as 'not comparable'."""
    import linksplit as LS
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _modelgen_chips as C
    cpus = work / "platforms" / "cpus"
    cpus.mkdir(parents=True)
    (cpus / "chip.repl").write_text(
        "syscfg: Miscellaneous.STM32_SYSCFG @ sysbus 0x40013800\n\nexti: IRQControllers.STM32F4_EXTI @ sysbus 0x40013C00\n\n"
        "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x40020000, +0x400>\n    [0-15] -> syscfg#0@[0-15]\n\n"
        "gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40020400, +0x400>\n    [0-15] -> exti@[0-15]\n\n"
        "timer2: Timers.STM32_Timer @ sysbus 0x40000000\n    0 -> gpioPortA#05@01\n\n"
        "usart1: UART.STM32F7_USART @ sysbus 0x40011000\n\ndma1: DMA.STM32DMA @ sysbus 0x40026000\n", encoding="utf-8")
    svd = work / "chip.svd"
    svd.write_text(C.svd_text("CHIP", [
        {"name": "SYSCFG", "base": 0x40013800, "regs": [C.reg("EXTICR1", 8, ["EXTI0"])]},
        {"name": "EXTI", "base": 0x40013C00, "regs": [C.reg("IMR", 0, ["MR0"])]}]), encoding="utf-8")
    row = lambda b, miss=(), extra=(): {"ship": b, "found": True, "links_missing": list(miss), "links_extra": list(extra)}
    ev = {"chip": {"found_addrs": ["0x40013800", "0x40013c00", "0x40020000", "0x40020400", "0x40000000", "0x40011000"],
                   "links_judged": 5, "links_ok": 0, "wrong": [
        row("gpioPortB", miss=[["1", "0x40013c00", 1]], extra=[["1", "0x40013800", [1, 1]]]),
        row("gpioPortA", extra=[["9", "0x40013800", [0, 9]]], miss=[["5", "0x40000000", 0]]),
        row("usart1", extra=[["IRQ", "0x40013c00", 25]]),
        row("timer2", miss=[["0", "0x40020000", [5, 1]]]),
        row("dma1", miss=[["0", "0x40026400", 1]])]}}
    res = LS.classify(ev, work, {"chip": svd})
    kind = {(r["block"], r["side"], r["link"][0]): (r["kind"], r["what"]) for r in res["rows"]}
    assert kind[("gpioPortB", "missing", "1")] == ("renode wrong", None)
    assert kind[("gpioPortB", "extra", "1")] == ("renode wrong", None)
    assert kind[("gpioPortA", "extra", "9")] == ("ours", "port select")
    assert kind[("gpioPortA", "missing", "5")] == ("ours", "pins (alternate functions)")
    assert kind[("usart1", "extra", "IRQ")] == ("not comparable", None)
    assert kind[("timer2", "missing", "0")] == ("ours", "pins (alternate functions)")
    assert kind[("dma1", "missing", "0")] == ("ours", "target block not generated")
    assert dict(res["blocks"]) == {"renode wrong": 1, "ours": 3, "not comparable": 1}, res["blocks"]


def test_linksplit_does_not_blame_renode_where_its_port_select_takes_the_ports_as_a_property():
    """Renode's F1 AFIO (STM32F1AFIO) names the ports in its gpioPorts property and routes them itself, so its
    ports need no links: a port link of ours there is not comparable, not Renode's fault."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "modelgen" / "gen"))
    import linksplit as LS
    RR = {"afio": {"props": {"gpioPorts": "[gpioPortA, gpioPortB]"}}, "syscfg": {"props": {}}}
    assert LS._takes_ports(RR, {0x40010000: "afio"}, {0x40010000}, "gpioPortB")
    assert not LS._takes_ports(RR, {0x40013800: "syscfg"}, {0x40013800}, "gpioPortB")


def test_linksplit_classify_uses_the_property_rule_for_f1_ports(work):
    """The rule above as classify() applies it: our port link to F1's AFIO is not comparable, with the property
    reason; a port link Renode simply lacks elsewhere does not get that reason."""
    import linksplit as LS
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _modelgen_chips as C
    cpus = work / "platforms" / "cpus"
    cpus.mkdir(parents=True)
    (cpus / "f1.repl").write_text(
        "gpioPortA: GPIOPort.STM32F1GPIOPort @ sysbus <0x40010800, +0x400>\n\n"
        "afio: GPIOPort.STM32F1AFIO @ sysbus 0x40010000\n    gpioPorts: [gpioPortA]\n    [0-15] -> exti@[0-15]\n\n"
        "exti: IRQControllers.STM32F4_EXTI @ sysbus 0x40010400\n", encoding="utf-8")
    svd = work / "f1.svd"
    svd.write_text(C.svd_text("F1", [
        {"name": "AFIO", "base": 0x40010000, "regs": [C.reg("EXTICR1", 8, ["EXTI0"])]},
        {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0, ["MR0"])]}]), encoding="utf-8")
    ev = {"f1": {"found_addrs": ["0x40010800", "0x40010000", "0x40010400"], "links_judged": 1, "links_ok": 0,
                 "wrong": [{"ship": "gpioPortA", "found": True, "links_missing": [],
                            "links_extra": [["[0-15]", "0x40010000", [0, 0]]]}]}}
    rows = LS.classify(ev, work, {"f1": svd})["rows"]
    assert [(r["kind"], r["why"]) for r in rows] == [("not comparable", LS.WHY["not comparable property"])], rows
