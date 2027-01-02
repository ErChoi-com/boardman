"""fw/irq.c's checks (timer, USART receive, PA0 button, port select, edge, release, mask) on generated chips
whose firmware facts all come from their SVD: block addresses, interrupt numbers, register offsets, clock
enable bits. A chip the SVD cannot describe for irq.c (another USART or EXTI register map, port B not at port
A + 0x400) is "not checked", with the reason.
usage: RENODE=<renode binary> python -I family_run.py <spec json (gen/familychips.json)> <models dir> <out dir>
The models are newchip.py's output for the spec; memory is the spec's."""
import json
import subprocess
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gen"))
sys.path.insert(0, str(HERE))
import parts  # noqa: E402
import svdrepl as G  # noqa: E402
import irq_run  # noqa: E402

GCC_CPU = {"cortex-m0+": "cortex-m0plus"}


def _regs(p):
    """{register name without the block's or group's prefix: offset}; an alternate view (CR1_enabled,
    USART_CR1_ALTERNATE) also answers to its first word."""
    pre = tuple(x + "_" for x in (p.findtext("name"), p.findtext("groupName")) if x)
    out = {}
    for r in p.iter("register"):
        n = r.findtext("name")
        n = next((n[len(x):] for x in pre if n.startswith(x)), n)
        out.setdefault(n, G._int(r.findtext("addressOffset")))
    for n, o in list(out.items()):
        out.setdefault(n.split("_")[0], o)
    return out


def _exti_irqs(irq):
    """{EXTI line: interrupt number}, from names: EXTI2, EXTI2_TSC (2), EXTI9_5 (5-9), EXTI0_1 (0, 1)."""
    out = {}
    for name, v in sorted(irq.items(), key=lambda t: len(t[0])):   # EXTI1 before EXTI0_1
        m = re.fullmatch(r"EXTI(\d+)(?:_(\d+))?(?:_\D\w*)?", name)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            for line in range(min(a, b), max(a, b) + 1):
                out.setdefault(line, v)
    return out


def facts(svd: pathlib.Path):
    """(defines for irq.c, {block role: base}) or (None, reason)."""
    import xml.etree.ElementTree as ET
    root = ET.parse(svd).getroot()
    P = {p.findtext("name"): p for p in root.iter("peripheral")}
    base = {n: G._int(p.findtext("baseAddress")) for n, p in P.items()}
    regs = {n: _regs(P.get(p.get("derivedFrom"), p) if p.get("derivedFrom") else p) for n, p in P.items()}
    irq = {i.findtext("name"): G._int(i.findtext("value")) for i in root.iter("interrupt")}
    tim = "TIM2" if "TIM2" in P else "TIM3" if "TIM3" in P else None
    lack = [n for n, ok in (("TIM2 or TIM3", tim), ("USART1", "USART1" in P), ("EXTI", "EXTI" in P),
                            ("GPIOA", "GPIOA" in P), ("GPIOB", "GPIOB" in P)) if not ok]
    if lack:
        return None, "the SVD has no " + ", ".join(lack)
    if regs["GPIOA"].get("MODER") != 0x00:
        return None, "GPIOA has no MODER at 0x00 (F1's CRL/CRH map): irq.c sets the pins' mode in MODER"
    if base["GPIOB"] - base["GPIOA"] != 0x400:
        return None, "port B is not at port A + 0x400 (irq.c clears PB1's mode there)"
    u, e = regs["USART1"], regs["EXTI"]
    d = {"GPIOA": base["GPIOA"], "TIM": base[tim], "USART": base["USART1"], "EXTI": base["EXTI"]}
    flags = []
    if {"SR", "DR"} <= set(u) and u.get("DR") == 0x04 and u.get("CR1") == 0x0C:
        flags.append("USART_F4")
    elif not (u.get("CR1") == 0x00 and u.get("RDR") == 0x24):
        return None, "USART1 has neither register map irq.c knows"
    g0 = {"RTSR1": 0x00, "RPR1": 0x0C, "FPR1": 0x10, "EXTICR1": 0x60, "IMR1": 0x80}
    f4 = {"IMR": 0x00, "RTSR": 0x08, "PR": 0x14}
    if all(e.get(k) == v for k, v in g0.items()):
        flags.append("EXTI_G0")
    elif all(e.get(k, e.get(k + "1")) == v for k, v in f4.items()):
        flags.append("EXTI_F4")
        sel = [n for n in P if regs[n].get("EXTICR1") == 0x08 or regs[n].get("SYSCFG_EXTICR1") == 0x08]
        if len(sel) != 1:
            return None, "no single block with EXTICR1 at 0x08"
        d["SYSCFG"] = base[sel[0]]
    else:
        return None, "the EXTI has neither register map irq.c knows"
    lines = _exti_irqs(irq)
    if not {0, 1, 2} <= set(lines):
        return None, "no interrupt named for EXTI lines 0-2"
    for k, word in (("TIM_IRQ", tim), ("USART_IRQ", "USART1")):   # TIM2, TIM2_IRQ, USART1_EXTI25 (F3)
        hit = sorted((n, v) for n, v in irq.items() if n.split("_")[0] == word)
        if not hit:
            return None, f"no interrupt named {word}"
        d[k] = hit[0][1]
    d.update(EXTI_IRQ=lines[0], EXTI1_IRQ=lines[1], EXTI2_IRQ=lines[2])
    d["N_IRQ"] = max(96, max(irq.values()) + 1)   # the vector table must reach the chip's highest line
    rcc = P.get("RCC")
    if rcc is None:
        return None, "the SVD has no RCC: the clock enables cannot be found"
    need = [("GPIOA", ("GPIOAEN", "IOPAEN", "GPIOPAEN")), ("GPIOB", ("GPIOBEN", "IOPBEN", "GPIOPBEN")),
            ("TIM", (f"{tim}EN",)), ("USART", ("USART1EN",))]       # the namings ST's SVDs use (F0/F3/G0/L0: IOPx)
    if "SYSCFG" in d:                             # the port select is in SYSCFG, which has its own clock
        need.append(("SYSCFG", ("SYSCFGEN",)))
    missing = []
    for key, fields in need:
        names = set(fields) | {x.replace("EN", "EN1") for x in fields}
        for r in rcc.iter("register"):
            rn = r.findtext("name") or ""
            f = next((f for f in r.iter("field") if f.findtext("name") in names), None)
            if f is not None and "ENR" in rn and "SMENR" not in rn and "LPENR" not in rn:
                d[f"RCC_{key}"] = base["RCC"] + G._int(r.findtext("addressOffset"))
                d[f"RCC_{key}_BIT"] = 1 << G._int(f.findtext("bitOffset"))
                break
        else:
            missing.append(f"{key} ({'/'.join(fields)})")
    if missing:
        return None, "no clock-enable bit found in RCC for " + ", ".join(missing)
    defs = " ".join([f"-D{k}={v:#x}u" if k.endswith(("_BIT",)) or not k.endswith("IRQ") else f"-D{k}={v}"
                     for k, v in d.items()] + [f"-D{f}" for f in flags])
    return defs, {"timer": base[tim], "usart": base["USART1"], "gpioa": base["GPIOA"], "gpiob": base["GPIOB"]}


def block_at(repl: pathlib.Path, addr: int):
    for m in re.finditer(r"^(\w+): \S+ @ sysbus <?(0x[0-9A-Fa-f]+)", parts.whole(repl), re.M):
        if int(m.group(2), 16) == addr:
            return m.group(1)
    return None


def main(spec, models, out):
    rows = []
    made = pathlib.Path(models) / "newchip.json"
    loads = {k: v.get("verdict") for k, v in json.loads(made.read_text()).items()} if made.exists() else {}
    for c in json.loads(pathlib.Path(spec).read_text())["chips"]:
        chip, repl = c["chip"], pathlib.Path(models) / f"{c['chip']}.repl"
        if loads and loads.get(chip) != "LOADS":
            rows.append((chip, "not checked", f"the generated model does not load ({loads.get(chip) or 'not generated'})", {}))
            continue
        svd = HERE.parent / c["svd"]
        defs, at = facts(svd)
        if defs is None:
            rows.append((chip, "not checked", at, {}))
            continue
        tim, usart = block_at(repl, at["timer"]), block_at(repl, at["usart"])
        pa, pb = block_at(repl, at["gpioa"]), block_at(repl, at["gpiob"])
        if not repl.exists():
            rows.append((chip, "not checked", "no generated model", {}))
            continue
        if not (tim and usart and pa and pb):     # the SVD has them, so the model must: a generator fault
            gone = [x for x, b in (("timer", tim), ("USART1", usart), ("GPIOA", pa), ("GPIOB", pb)) if not b]
            rows.append((chip, "checked", "", {f"the model has the {', '.join(gone)} block": "FAILED"}))
            continue
        mem = {m["name"]: (int(m["base"], 0), int(m["size"], 0)) for m in c["memory"]}
        (fb, fs), (rb, rs) = mem["flash"], mem["sram"]
        irq_run.CHIPS[chip] = (GCC_CPU.get(c["core"], c["core"]), fb, fs, rb, rs, tim, usart, defs)
        try:
            got, verdict, errs = irq_run.run(chip, repl, out, (pa, pb))
        except subprocess.CalledProcessError as e:   # our firmware, not the model: say so
            rows.append((chip, "not checked", f"the test firmware did not build for it ({e.cmd[0]} failed)", {}))
            continue
        except RuntimeError as e:                 # the Renode script, not the model: say so
            rows.append((chip, "not checked", str(e), {}))
            continue
        rows.append((chip, "checked", errs, {k: "n/a" if v is None else "passed" if v else "FAILED" for k, v in verdict.items()}))
    return rows


if __name__ == "__main__":
    for chip, how, why, v in main(*sys.argv[1:4]):
        print(chip, how, why if how != "checked" else "", json.dumps(v))
