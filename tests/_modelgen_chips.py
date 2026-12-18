"""Tiny synthetic chips for the modelgen tests: SVD and .repl text written by the test, a Renode-like folder
(platforms/cpus) to hold them, and known-block entries as svdrepl.learn makes them.  Nothing here needs
Renode or the downloaded SVDs; expectations are read off these inputs, not off the generator."""
from __future__ import annotations

import json
import sys
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))

# Entries copied from classes.json (Renode's own constructors and outputs) for the classes the chips use.
CATALOGUE = {
    "UART.STM32F7_USART": {"outputs": ["IRQ", "ReceiveDmaRequest"], "ctors": [[["frequency", True], ["lowPowerMode", False]]], "bus": True},
    "Timers.STM32_Timer": {"outputs": ["IRQ", "UpdateInterrupt"], "ctors": [[["frequency", True], ["initialLimit", True]]], "bus": True},
    "Python.PythonPeripheral": {"outputs": [], "ctors": [[["size", True], ["initable", False], ["filename", False]]], "bus": True},
    "Memory.MappedMemory": {"outputs": [], "ctors": [[["size", True]]], "bus": True},
    "GPIOPort.NXPGPIOPort": {"outputs": [], "ctors": [[]], "bus": False},
}


def reg(name, offset, fields=(), dim=0):
    """A register; dim > 1 makes it an array name[%s] of dim registers 4 bytes apart."""
    return (name, offset, tuple(fields), dim)


def svd_text(name, peripherals, cpu="CM4"):
    """A CMSIS SVD: peripherals are dicts with name, base and optionally size, regs [(name, offset, fields)],
    irqs {name: n}, derived (derivedFrom), group, desc."""
    out = ['<?xml version="1.0" encoding="utf-8"?>', "<device>", f"  <name>{name}</name>", "  <vendor>Demo</vendor>"]
    if cpu:
        out.append(f"  <cpu><name>{cpu}</name><nvicPrioBits>4</nvicPrioBits></cpu>")
    out.append("  <peripherals>")
    for p in peripherals:
        out.append(f'    <peripheral{" derivedFrom=" + chr(34) + p["derived"] + chr(34) if p.get("derived") else ""}>')
        out.append(f"      <name>{p['name']}</name>")
        for tag in ("desc", "group"):
            if p.get(tag):
                out.append(f"      <{'description' if tag == 'desc' else 'groupName'}>{p[tag]}</{'description' if tag == 'desc' else 'groupName'}>")
        out.append(f"      <baseAddress>0x{p['base']:08X}</baseAddress>")
        if not p.get("derived"):
            out.append(f"      <addressBlock><offset>0</offset><size>0x{p.get('size', 0x400):X}</size></addressBlock>")
        for n, v in p.get("irqs", {}).items():
            out.append(f"      <interrupt><name>{n}</name><value>{v}</value></interrupt>")
        if p.get("regs"):
            out.append("      <registers>")
            for rn, off, fields, *dim in p["regs"]:
                fs = "".join(f"<field><name>{f}</name><bitOffset>{i}</bitOffset><bitWidth>1</bitWidth></field>"
                             for i, f in enumerate(fields))
                arr = f"<dim>{dim[0]}</dim><dimIncrement>4</dimIncrement>" if dim and dim[0] > 1 else ""
                out.append(f"        <register>{arr}<name>{rn}{'[%s]' if arr else ''}</name><addressOffset>0x{off:X}"
                           f"</addressOffset><size>32</size>{'<fields>' + fs + '</fields>' if fs else ''}</register>")
            out.append("      </registers>")
        out.append("    </peripheral>")
    out += ["  </peripherals>", "</device>", ""]
    return "\n".join(out)


USART_REGS = [reg("CR1", 0, ["UE", "RE", "TE"]), reg("CR2", 4, ["STOP"]), reg("BRR", 0xC), reg("ISR", 0x1C, ["RXNE", "TXE"]),
              reg("RDR", 0x24), reg("TDR", 0x28)]
TIM_REGS = [reg("CR1", 0, ["CEN"]), reg("DIER", 0xC, ["UIE"]), reg("SR", 0x10, ["UIF"]), reg("CNT", 0x24),
            reg("PSC", 0x28), reg("ARR", 0x2C)]
PWR_REGS = [reg("CR1", 0, ["LPDS"]), reg("CSR1", 4, ["WUIF"])]


def chip_svd(name, timers=(2,), usarts=(1, 2), cpu="CM4", extra=()):
    """A DEMO-family SVD: USARTs (USART1 the base the others derive from), TIMx, PWR."""
    ps = [{"name": "USART1", "base": 0x40011000, "regs": USART_REGS, "irqs": {"USART1": 37}, "group": "USART"}]
    ps += [{"name": f"USART{i}", "base": 0x40004000 + 0x400 * i, "derived": "USART1", "irqs": {f"USART{i}": 36 + i}}
           for i in usarts if i != 1]
    ps += [{"name": f"TIM{i}", "base": 0x40000000 + 0x400 * (i - 2), "regs": TIM_REGS, "irqs": {f"TIM{i}": 26 + i},
            "group": "TIM"} for i in timers]
    ps.append({"name": "PWR", "base": 0x40007000, "regs": PWR_REGS, "group": "PWR"})
    return svd_text(name, ps + list(extra), cpu)


def chip_repl(timers=(2,), usarts=(1, 2), shims=True):
    """The shipped model of a DEMO chip: core, memories, USARTs, timers, a flipflop shim on each PWR register."""
    out = ["nvic: IRQControllers.NVIC @ sysbus 0xE000E000", "    priorityMask: 0xF0", "    IRQ -> cpu@0", "",
           "cpu: CPU.CortexM @ sysbus", '    cpuType: "cortex-m4"', "    nvic: nvic", "",
           "flash: Memory.MappedMemory @ sysbus 0x08000000", "    size: 0x10000", "",
           "sram: Memory.MappedMemory @ sysbus 0x20000000", "    size: 0x8000", ""]
    for i in usarts:
        a = 0x40011000 if i == 1 else 0x40004000 + 0x400 * i
        out += [f"usart{i}: UART.STM32F7_USART @ sysbus 0x{a:08X}", "    frequency: 8000000", f"    -> nvic@{36 + i}", ""]
    for i in timers:
        out += [f"timer{i}: Timers.STM32_Timer @ sysbus 0x{0x40000000 + 0x400 * (i - 2):08X}", "    frequency: 10000000",
                "    initialLimit: 0xFFFFFFFF", f"    -> nvic@{26 + i}", ""]
    if shims:
        for n, a in (("pwrCr1", 0x40007000), ("pwrCsr1", 0x40007004)):
            out += [f"{n}: Python.PythonPeripheral @ sysbus 0x{a:08X}", "    size: 0x4", "    initable: true",
                    '    filename: "scripts/pydev/flipflop.py"', ""]
    return "\n".join(out)


def renode_tree(root: Path, chips: dict) -> Path:
    """A Renode-like folder: platforms/cpus/<chip>.repl for each {chip: repl text}; returns the folder."""
    cpus = root / "platforms" / "cpus"
    cpus.mkdir(parents=True, exist_ok=True)
    for chip, text in chips.items():
        (cpus / f"{chip}.repl").write_text(text, encoding="utf-8")
    return root


def demo_family(root: Path):
    """Two DEMO chips Renode 'ships' (demo_a: USART1-2, TIM2; demo_b: USART1-3, TIM2-3) with their SVDs.
    Returns (renode folder, pairs.tsv, {chip: svd path})."""
    R = renode_tree(root / "renode", {"demo_a": chip_repl(), "demo_b": chip_repl(timers=(2, 3), usarts=(1, 2, 3))})
    svds = {"demo_a": root / "DEMOA.svd", "demo_b": root / "DEMOB.svd"}
    svds["demo_a"].write_text(chip_svd("DEMOA"), encoding="utf-8")
    svds["demo_b"].write_text(chip_svd("DEMOB", timers=(2, 3), usarts=(1, 2, 3)), encoding="utf-8")
    pairs = root / "pairs.tsv"
    pairs.write_text("".join(f"{c}.repl\t{p}\n" for c, p in svds.items()), encoding="utf-8")
    return R, pairs, svds


def known(**kw):
    """A known block as svdrepl.learn returns it, with every field it can have."""
    k = {"chip": "demo", "svd_name": "X", "stem": "X", "regs": frozenset(), "type": "Misc.X", "layout": frozenset(),
         "prefix": None, "renode_name": "x", "props": {}, "conns": {}, "ranges": {}, "refprops": [], "reftypes": {},
         "refaddrs": {}, "shadowed": set(), "links": [], "deps": {}, "lines": []}
    k.update(kw)
    return k


def write_json(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_script(name: str, *argv):
    """Run gen/<name> as from the command line (python name argv...); returns its globals."""
    import runpy
    old, sys.argv = sys.argv, [str(GEN / name), *map(str, argv)]
    try:
        return runpy.run_path(str(GEN / name), run_name="__main__")
    finally:
        sys.argv = old


class patched:
    """with patched(module, NAME=value): ... sets module attributes for the block and restores them."""
    def __init__(self, obj, **attrs):
        self.obj, self.attrs, self.old = obj, attrs, {}

    def __enter__(self):
        for k, v in self.attrs.items():
            self.old[k] = getattr(self.obj, k)
            setattr(self.obj, k, v)
        return self.obj

    def __exit__(self, *exc):
        for k, v in self.old.items():
            setattr(self.obj, k, v)
        return False
