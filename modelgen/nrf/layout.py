"""Read a Nordic chip's register blocks out of its SVD, as the data that the BoardmanNrf*.cs models run on.

    python3 -I layout.py <chip.svd> [BLOCK ...]            # prints the JSON
    python3 -I layout.py check <chip.svd> <mdk chip folder> <common mdk folder>     # against Nordic's own C header

Everything about a block that Nordic's file states is taken from it: each register's offset and reset value, each field's place, which
registers are tasks, events, shortcuts, interrupt enables and (nRF53, nRF54) channel links. Arrays are written out: TASKS_CAPTURE[%s]
becomes the tasks CAPTURE0, CAPTURE1 and so on, PSEL.SCK stays PSEL.SCK, CH[%s].PSELP is CH0.PSELP. Nothing about behaviour is in the SVD, and nothing is
added here; what has to be said by hand is in the chips' configs.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET


def num(text):
    text = text.strip().lower()
    return int(text[2:] if text.startswith("#b") else text, 2 if text.startswith(("#", "0b")) else 16 if text.startswith("0x") else 10)


def get(el, tag, default=None):
    found = el.find(tag)
    return found.text.strip() if found is not None and found.text else default


def copies(el):
    """(suffix, offset) of every copy of an array element; [("", 0)] for a single one."""
    n = get(el, "dim")
    if n is None:
        return [(None, 0)]
    n, step, index = num(n), num(get(el, "dimIncrement")), get(el, "dimIndex")
    if index is None:
        names = [str(i) for i in range(n)]
    elif "-" in index and "," not in index:
        a, b = index.split("-")
        names = [str(i) for i in range(int(a), int(b) + 1)]
    else:
        names = [x.strip() for x in index.split(",")]
    return [(names[i], i * step) for i in range(n)]


def named(name, suffix):
    if suffix is None:
        return name
    return name.replace("[%s]", suffix).replace("%s", suffix)


def bits(field):
    lsb, msb = get(field, "lsb"), get(field, "msb")
    if lsb is not None:
        return num(lsb), num(msb) - num(lsb) + 1
    rng = get(field, "bitRange")
    if rng:
        msb, lsb = (int(x) for x in rng.strip("[]").split(":"))
        return lsb, msb - lsb + 1
    return num(get(field, "bitOffset")), num(get(field, "bitWidth", "1"))


def registers(el, base=0, prefix="", reset=0, access="read-write"):
    """Every register under a <registers> or <cluster> element: name, offset, reset, access, {field: (bit, width)}."""
    reset = num(get(el, "resetValue", hex(reset)))
    for r in el:
        if r.tag == "cluster":
            for suffix, at in copies(r):
                yield from registers(r, base + num(get(r, "addressOffset", "0")) + at, prefix + named(get(r, "name"), suffix) + ".", reset)
        elif r.tag == "register":
            for suffix, at in copies(r):
                fields = {}
                for f in r.findall("fields/field"):
                    for fs, fat in copies(f):
                        bit, width = bits(f)
                        fields[named(get(f, "name"), fs)] = (bit + fat, width)
                yield {"name": prefix + named(get(r, "name"), suffix), "offset": base + num(get(r, "addressOffset")) + at,
                       "reset": num(get(r, "resetValue", hex(reset))), "access": get(r, "access", access), "fields": fields,
                       "size": num(get(r, "size", "0x20"))}


def peripherals(svd):
    root = ET.parse(svd).getroot()
    reset = num(get(root, "resetValue", "0"))
    every = {get(p, "name"): p for p in root.iter("peripheral")}
    for name, p in every.items():
        source, regs = p, p.find("registers")
        while regs is None and source.get("derivedFrom"):
            source = every[source.get("derivedFrom")]
            regs = source.find("registers")
        irqs = [num(get(i, "value")) for i in p.findall("interrupt")]
        yield name, num(get(p, "baseAddress")), irqs, list(registers(regs, reset=reset)) if regs is not None else []


INT = re.compile(r"^INT(EN|ENSET|ENCLR|PEND)(\d*)$")


def plain(name):
    """CHG[0].EN, CH0.PSELP and the like as they appear inside a shortcut's or interrupt's name."""
    return re.sub(r"[\[\]. ]", "", name)


def block(name, base, irqs, regs):
    """One block as data. Names of tasks and events lose their TASKS_ / EVENTS_ in front."""
    out = {"base": base, "irq": irqs[0] if irqs else None, "tasks": {}, "events": {}, "shorts": {}, "regs": {}}
    links, ints, unresolved = {}, {}, []
    for r in regs:
        n = r["name"]
        if n.startswith("TASKS_"):
            out["tasks"][n[6:]] = r["offset"]
        elif n.startswith("EVENTS_"):
            out["events"][n[7:]] = r["offset"]
    tasks = {k: t for t in out["tasks"] for k in (plain(t), plain(t.replace(".", "_")))}
    events = {k: e for e in out["events"] for k in (plain(e), plain(e.replace(".", "_")))}
    for r in regs:
        n = r["name"]
        m = INT.match(n)
        if n.startswith(("TASKS_", "EVENTS_")):
            continue
        if n.startswith(("SUBSCRIBE_", "PUBLISH_")):
            links[n] = r["offset"]
        elif m:
            g = ints.setdefault(m[2], {"bits": {}})
            if m[2]:                                              # INTENSET1: interrupt 1. INTENSET10: interrupt 1, first word of events
                g["line"] = int(m[2][0])
            g[{"ENSET": "set", "ENCLR": "clr", "EN": "inten", "PEND": "pend"}[m[1]]] = r["offset"]
            for f, (bit, _) in r["fields"].items():
                if plain(f) in events:
                    g["bits"][events[plain(f)]] = bit
                else:
                    unresolved.append(f"{n}.{f}")
        elif n == "SHORTS":
            out["shorts_at"] = r["offset"]
            for f, (bit, _) in r["fields"].items():
                f = plain(f)
                cut = [i for i, c in enumerate(f) if c == "_" and f[:i] in events and f[i + 1:] in tasks]
                if len(cut) == 1:
                    out["shorts"][str(bit)] = [events[f[:cut[0]]], tasks[f[cut[0] + 1:]]]
                else:
                    unresolved.append(f"SHORTS.{f}")
        else:
            mode = {"read-only": "r", "write-only": "w"}.get(r["access"], "rw")
            out["regs"][n] = [r["offset"], r["reset"], mode, {f: list(b) for f, b in r["fields"].items()}]
    out["ints"] = [ints[k] for k in sorted(ints, key=lambda k: int(k or 0))]
    if len(irqs) > 1:
        out["irqs"] = irqs
    if links:
        out["links"] = links
    if unresolved:
        out["unresolved"] = sorted(set(unresolved))
    return out


def renamed(b, names):
    """The block with the names of an older chip for what is the same thing: {"DMA.RX.PTR": "RXD.PTR"}."""
    def new(n):
        front = next((f for f in ("SUBSCRIBE_", "PUBLISH_") if n.startswith(f)), "")
        return front + names.get(n[len(front):], n[len(front):])
    for k in ("tasks", "events", "regs", "links"):
        if k in b:
            b[k] = {new(n): v for n, v in b[k].items()}
    b["shorts"] = {bit: [new(e), new(t)] for bit, (e, t) in b["shorts"].items()}
    for g in b["ints"]:
        g["bits"] = {new(e): bit for e, bit in g["bits"].items()}
    return b


def chip(svd, only=None):
    return {n: block(n, b, i, regs) for n, b, i, regs in peripherals(svd) if only is None or n in only}


def check(svd, folder, common, cc="arm-none-eabi-gcc"):
    """Compile every offset and field of the SVD as an assertion on Nordic's header. Returns (number checked, list of differences)."""
    import os
    import subprocess
    import tempfile
    from pathlib import Path
    part = Path(folder).name
    header = next(p for p in (Path(folder) / f"{part}.h", Path(folder) / f"{part}_application.h") if p.is_file())
    text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in [header, *Path(folder).glob("*_global.h"), *Path(folder).glob("*_types.h")])
    types = dict(re.findall(r"#define\s+NRF_(\w+?)(?:_[NS]+)?\s+\(\(NRF_(\w+)_Type\s*\*\)", text))
    masks = text + "".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(folder).glob("*_bitfields.h"))
    asked, seen, n = [], set(), 0
    for name, _, _, regs in peripherals(svd):
        kind = types.get(re.sub(r"^GLOBAL_|_N?S$", "", name))
        if kind is None or kind in seen:
            continue
        seen.add(kind)
        for r in regs:
            c = re.sub(r"(?<=[A-Za-z_])(\d+)(?=\.|$)", lambda m: m[0], r["name"])
            asked.append((kind, name, r, c))
    lines = ["#include <stddef.h>", f'#include "{header.name}"', f'#include "{header.stem}_bitfields.h"' if (Path(folder) / f"{header.stem}_bitfields.h").is_file() else ""]
    notes = {}
    members = set(re.findall(r"\b([A-Z][A-Za-z0-9_]*)\b(?:\[\d+\])?;", text))
    for kind, name, r, c in asked:
        path = []
        for piece in r["name"].split("."):
            m = re.match(r"^(.*?)(\d+)$", piece)
            path.append(piece if piece in members or not m or m[1] not in members else f"{m[1]}[{m[2]}]")
        ref = ".".join(path)
        n += 1
        notes[len(lines) + 1] = f"{name}.{r['name']} at {r['offset']:#x}"
        lines.append(f"_Static_assert(offsetof(NRF_{kind}_Type, {ref}) == {r['offset']:#x}, \"offset\");")
        flat = re.sub(r"\d+$", "", r["name"].replace(".", "_")) if "[" in path[-1] else re.sub(r"(\D)\d+_", r"\1_", r["name"].replace(".", "_"))
        for f, (bit, width) in r["fields"].items():
            macro = f"{kind}_{flat}_{f}_Msk"
            if f"define {macro} " in masks:
                n += 1
                notes[len(lines) + 1] = f"{name}.{r['name']}.{f} at bit {bit}, {width} wide"
                lines.append(f"_Static_assert({macro} == {((1 << width) - 1) << bit:#x}UL, \"field\");")
    with tempfile.TemporaryDirectory() as t:
        src = os.path.join(t, "check.c")
        Path(src).write_text("\n".join(lines), encoding="utf-8")
        cmsis = [a for d in common.split(os.pathsep) for a in ("-I", d)]
        run = subprocess.run([cc, "-mcpu=" + ("cortex-m33" if "core_cm33.h" in text else "cortex-m4"), "-mthumb", "-fsyntax-only", "-w", "-fmax-errors=0", "-I", str(folder), *cmsis, src],
                             capture_output=True, text=True)
    wrong = {int(m[1]): m[2] for m in re.finditer(r"check\.c:(\d+):\d+: error: ([^\n]*)", run.stderr)}
    if run.returncode and not wrong:
        raise SystemExit(run.stderr[:2000])
    return n, [f"{notes.get(k, k)}: {v}" for k, v in sorted(wrong.items())]


def main(argv):
    if argv[1] == "check":
        n, wrong = check(argv[2], argv[3], argv[4])
        print(f"{n} offsets and fields compared, {len(wrong)} differ")
        print("\n".join(wrong))
        return bool(wrong)
    print(json.dumps(chip(argv[1], argv[2:] or None), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
