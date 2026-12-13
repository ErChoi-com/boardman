"""Renode's peripheral classes, read from its assemblies: usage python -I catalogue.py <renode dir> -> gen/classes.json
Each entry: "UART.NRF52840_UART" (namespace under Antmicro.Renode.Peripherals + type), as a .repl names it."""
import json, sys
from pathlib import Path
import dnfile

PREFIX = "Antmicro.Renode.Peripherals."


def _name(ref):
    row = getattr(ref, "row", None)
    return str(getattr(row, "TypeName", "")) if row is not None else ""


def _cint(b, i):
    """ECMA-335 compressed unsigned integer at b[i] -> (value, next index)."""
    x = b[i]
    if x & 0x80 == 0:
        return x, i + 1
    if x & 0xC0 == 0x80:
        return ((x & 0x3F) << 8) | b[i + 1], i + 2
    return ((x & 0x1F) << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3], i + 4


def _prop_type(T, blob):
    """Name of the class a property returns, from its signature blob; None for other kinds."""
    b = bytes(blob)
    if not b or b[0] & 0x0F != 0x08:
        return None
    n, i = _cint(b, 1)
    while b[i] in (0x1F, 0x20):                      # custom modifiers
        _, i = _cint(b, i + 1)
    if b[i] != 0x12:                                 # ELEMENT_TYPE_CLASS
        return None
    tok, _ = _cint(b, i + 1)
    tag, row = tok & 3, tok >> 2
    table = {0: T.TypeDef, 1: T.TypeRef}.get(tag)
    if table is None or not 0 < row <= len(table):
        return None
    return str(table[row - 1].TypeName)


def gpio_outputs(R: Path):
    """class name -> names of its own GPIO-typed properties (the interrupt / signal outputs a .repl connects)."""
    out = {}
    for dll in ("Infrastructure.dll", "Renode.dll"):
        pe = dnfile.dnPE(str(R / dll))
        T = pe.net.mdtables
        for pm in T.PropertyMap or []:
            names = [str(ix.row.Name) for ix in (pm.PropertyList or [])
                     if _prop_type(T, ix.row.Type.value) == "GPIO"]
            if names:
                out.setdefault(_name(pm.Parent), []).extend(names)
    return out


def classes(R: Path):
    """Concrete classes that are bus peripherals: they implement an I...Peripheral interface themselves or
    through a base class."""
    types, base, peri = {}, {}, set()
    for dll in ("Infrastructure.dll", "Renode.dll"):
        pe = dnfile.dnPE(str(R / dll))
        T = pe.net.mdtables
        for t in T.TypeDef or []:
            name = str(t.TypeName)
            types[name] = t
            base[name] = _name(t.Extends)
        for ii in T.InterfaceImpl or []:
            if _name(ii.Interface).endswith("Peripheral"):
                peri.add(_name(ii.Class))

    def is_peri(n, depth=0):
        return n in peri or (depth < 12 and base.get(n) and is_peri(base[n], depth + 1))
    out = set()
    for name, t in types.items():
        ns = str(t.TypeNamespace)
        if ((ns.startswith(PREFIX) or ns == PREFIX[:-1]) and not name.startswith("<") and "`" not in name
                and not t.Flags.tdInterface and not t.Flags.tdAbstract and is_peri(name)):
            out.add((ns[len(PREFIX):] + "." + name) if ns != PREFIX[:-1] else name)
    return sorted(out)


INJECTED = ("machine",)          # constructor arguments Renode supplies itself


def constructors(R: Path):
    """class -> list of constructors, each [(parameter, required)] without the injected ones."""
    out = {}
    for dll in ("Infrastructure.dll", "Renode.dll"):
        for t in dnfile.dnPE(str(R / dll)).net.mdtables.TypeDef or []:
            for ix in t.MethodList or []:
                m = ix.row
                if str(m.Name) != ".ctor":
                    continue
                ps = [(str(p.row.Name), not (p.row.Flags.pdHasDefault or p.row.Flags.pdOptional))
                      for p in (m.ParamList or []) if p.row.Sequence > 0 and str(p.row.Name) not in INJECTED]
                out.setdefault(str(t.TypeName), []).append(ps)
    return out


def catalogue(R: Path):
    """{class: {"outputs": [GPIO outputs, inherited included], "ctors": [[(param, required)]]}}."""
    gpio, base, ctors = gpio_outputs(R), {}, constructors(R)
    for dll in ("Infrastructure.dll", "Renode.dll"):
        for t in dnfile.dnPE(str(R / dll)).net.mdtables.TypeDef or []:
            base[str(t.TypeName)] = _name(t.Extends)
    out = {}
    for c in classes(R):
        n, outs, depth = c.rpartition(".")[2], [], 0
        while n and depth < 12:
            outs += [g for g in gpio.get(n, []) if g not in outs]
            n, depth = base.get(n), depth + 1
        out[c] = {"outputs": outs, "ctors": ctors.get(c.rpartition(".")[2], [])}
    return out


def enums(R: Path):
    """enum name -> member names (STM32Series -> F0, F4, ...): values a .repl property may take."""
    out = {}
    for dll in ("Infrastructure.dll", "Renode.dll"):
        for t in dnfile.dnPE(str(R / dll)).net.mdtables.TypeDef or []:
            if _name(t.Extends) == "Enum":
                out[str(t.TypeName)] = [str(f.row.Name) for f in (t.FieldList or []) if str(f.row.Name) != "value__"]
    return out


if __name__ == "__main__":
    (Path(__file__).parent / "enums.json").write_text(json.dumps(enums(Path(sys.argv[1])), indent=0))
    c = catalogue(Path(sys.argv[1]))
    (Path(__file__).parent / "classes.json").write_text(json.dumps(c, indent=0))
    print({k: c[k] for k in ("CAN.STM32_FDCAN", "USB.STM32_USB") if k in c})
    print({k: c[k]["outputs"] for k in ("I2C.STM32F7_I2C", "SPI.STM32SPI", "UART.STM32F7_USART", "Timers.STM32_Timer") if k in c})
    print(len(c), [x for x in c if "NRF52840" in x or "MAX32650" in x or "SAM" in x.upper()][:40])
