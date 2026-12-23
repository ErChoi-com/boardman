"""Renode's peripheral classes, read from its assemblies: usage python -I catalogue.py <renode dir> [--extend]
-> gen/classes.json, gen/enums.json (--extend: add missing fields to the existing classes.json only)
Each entry: "UART.NRF52840_UART" (namespace under Antmicro.Renode.Peripherals + type), as a .repl names it."""
import functools, json, sys
from pathlib import Path

PREFIX = "Antmicro.Renode.Peripherals."
ASSEMBLIES = ("Infrastructure.dll", "Renode.dll")
# A class takes a plain '@ sysbus <address>' registration only through one of these (SystemBus
# FillAccessMethodsWithDefaultMethods); IBusPeripheral alone needs per-region methods, IPeripheral '@ sysbus'.
ACCESS_INTERFACES = {"IBytePeripheral", "IWordPeripheral", "IDoubleWordPeripheral", "IQuadWordPeripheral"}


@functools.lru_cache(maxsize=None)
def assemblies(R: Path):
    """Metadata tables of Renode's assemblies, in the Renode folder (portable) or its bin/ (package)."""
    import dnfile                        # only reading assemblies needs it
    out = []
    for dll in ASSEMBLIES:
        f = next((d / dll for d in (R, R / "bin") if (d / dll).is_file()), None)
        if f is None:
            raise FileNotFoundError(f"{dll} not in {R} or {R / 'bin'}")
        out.append(dnfile.dnPE(str(f)).net.mdtables)
    return out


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
    for T in assemblies(R):
        for pm in T.PropertyMap or []:
            names = [str(ix.row.Name) for ix in (pm.PropertyList or [])
                     if _prop_type(T, ix.row.Type.value) == "GPIO"]
            if names:
                out.setdefault(_name(pm.Parent), []).extend(names)
    return out


def classes(R: Path):
    """Concrete peripheral classes (an I...Peripheral interface, themselves or through a base class) ->
    whether they take a plain bus registration (an ACCESS_INTERFACES interface, or one derived from it)."""
    types, base, impl = {}, {}, {}
    for T in assemblies(R):
        for t in T.TypeDef or []:
            name = str(t.TypeName)
            types[name] = t
            base[name] = _name(t.Extends)
        for ii in T.InterfaceImpl or []:
            impl.setdefault(_name(ii.Class), set()).add(_name(ii.Interface))

    def ancestry(n):                     # the type, its base classes and every interface they implement
        seen, todo = set(), [n]
        while todo:
            x = todo.pop()
            if x and x not in seen and len(seen) < 200:
                seen.add(x)
                todo += [base.get(x)] + sorted(impl.get(x, ()))
        return seen
    out = {}
    for name, t in types.items():
        ns = str(t.TypeNamespace)
        if ((ns.startswith(PREFIX) or ns == PREFIX[:-1]) and not name.startswith("<") and "`" not in name
                and not t.Flags.tdInterface and not t.Flags.tdAbstract):
            up = ancestry(name)
            if any(i.endswith("Peripheral") for x in up for i in impl.get(x, ())):
                out[(ns[len(PREFIX):] + "." + name) if ns != PREFIX[:-1] else name] = \
                    (bool(up & ACCESS_INTERFACES), NUMBERED in up)
    classes.core_types = ancestry(CORE_CONTROLLER)   # the NVIC and what it implements (IHasDivisibleFrequency, ...)
    return dict(sorted(out.items()))


CORE_CONTROLLER = "NVIC"          # a constructor argument of its type, or of one it implements, can take the core's
CORE_NAMES = ("nvic", "systick")  # NVIC; one so named does (STM32L0_RCC systick, STM32WBA_RCC nvic: Renode's NVIC
                                  # holds the SysTick, whose frequency these RCCs set as the firmware changes clocks)
NUMBERED = "INumberedGPIOOutput"   # outputs a .repl writes by number (0 -> nvic@6), not by name
INJECTED = ("machine",)          # constructor arguments Renode supplies itself


def _sig_type(T, b, i):
    """One type in a signature blob at b[i] -> (class name or None, next index); raises on a form not read."""
    e = b[i]
    if e <= 0x0E or e in (0x16, 0x18, 0x19, 0x1C):            # void, primitives, string, typedref, I, U, object
        return None, i + 1
    if e in (0x0F, 0x10, 0x1D, 0x45):                         # pointer, byref, array, pinned: the element
        return _sig_type(T, b, i + 1)
    if e in (0x11, 0x12):                                     # value type, class: its token
        tok, j = _cint(b, i + 1)
        table = {0: T.TypeDef, 1: T.TypeRef}.get(tok & 3)
        row = tok >> 2
        return (str(table[row - 1].TypeName) if table is not None and 0 < row <= len(table) else None), j
    if e in (0x13, 0x1E):                                     # generic parameter
        return None, _cint(b, i + 1)[1]
    if e in (0x1F, 0x20):                                     # custom modifier, then the type
        return _sig_type(T, b, _cint(b, i + 1)[1])
    if e == 0x15:                                             # generic instance: its type, then its arguments
        name, j = _sig_type(T, b, i + 1)
        n, j = _cint(b, j)
        for _ in range(n):
            _, j = _sig_type(T, b, j)
        return name, j
    raise ValueError(f"signature element 0x{e:02X}")


def _param_types(T, blob):
    """The parameter types of a method signature, class names (None for others); [] if not read."""
    b = bytes(blob)
    try:
        i = 1
        if b[0] & 0x10:                                       # generic method: its count
            _, i = _cint(b, i)
        n, i = _cint(b, i)
        _, i = _sig_type(T, b, i)                             # return type
        out = []
        for _ in range(n):
            name, i = _sig_type(T, b, i)
            out.append(name)
        return out
    except (ValueError, IndexError):
        return []


def constructors(R: Path, types=False):
    """class -> list of constructors, each [(parameter, required)] without the injected ones; types: each
    [(parameter, required, its class name or None)], read from the constructor's signature."""
    out = {}
    for T in assemblies(R):
        for t in T.TypeDef or []:
            for ix in t.MethodList or []:
                m = ix.row
                if str(m.Name) != ".ctor":
                    continue
                params = [p for p in (m.ParamList or []) if p.row.Sequence > 0]
                sig = getattr(m, "Signature", None) if types else None   # read only when types are asked for
                kinds = _param_types(T, getattr(sig, "value", sig)) if sig is not None else []
                kinds = {p.row.Sequence: kinds[p.row.Sequence - 1] for p in params if p.row.Sequence <= len(kinds)}
                ps = [(str(p.row.Name), not (p.row.Flags.pdHasDefault or p.row.Flags.pdOptional))
                      + ((kinds.get(p.row.Sequence),) if types else ())
                      for p in params if str(p.row.Name) not in INJECTED]
                out.setdefault(str(t.TypeName), []).append(ps)
    return out


def catalogue(R: Path):
    """{class: {"outputs": [GPIO outputs, inherited included], "ctors": [[(param, required)]],
    "bus": takes '@ sysbus <address>', "numbered": has outputs by number (INumberedGPIOOutput)}}."""
    gpio, base, ctors, typed = gpio_outputs(R), {}, constructors(R), constructors(R, types=True)
    for T in assemblies(R):
        for t in T.TypeDef or []:
            base[str(t.TypeName)] = _name(t.Extends)
    out = {}
    for c, (bus, numbered) in classes(R).items():
        n, outs, depth = c.rpartition(".")[2], [], 0
        while n and depth < 12:
            outs += [g for g in gpio.get(n, []) if g not in outs]
            n, depth = base.get(n), depth + 1
        refs = sorted({p for ctor in typed.get(c.rpartition(".")[2], []) for p, _, k in ctor
                       if k in classes.core_types and p in CORE_NAMES})
        out[c] = {"outputs": outs, "ctors": ctors.get(c.rpartition(".")[2], []), "bus": bus, "numbered": numbered,
                  "nvic_params": refs}
    return out


def enums(R: Path):
    """enum name -> member names (STM32Series -> F0, F4, ...): values a .repl property may take."""
    out = {}
    for T in assemblies(R):
        for t in T.TypeDef or []:
            if _name(t.Extends) == "Enum":
                out[str(t.TypeName)] = [str(f.row.Name) for f in (t.FieldList or []) if str(f.row.Name) != "value__"]
    return out


def extend(old: dict, new: dict) -> dict:
    """old's classes, each with the fields of new's entry for it that it lacks: a catalogue read from another
    Renode version keeps every class and value it has, and gains what this Renode adds (the bus flag)."""
    for k, v in old.items():
        v.update({f: x for f, x in new.get(k, {}).items() if f not in v})
    return old


def main(R, *flags, here=Path(__file__).parent):
    """--extend: keep classes.json / enums.json and only add missing fields (extend); else write both anew."""
    R, c = Path(R), catalogue(Path(R))
    if "--extend" in flags:
        c = extend(json.loads((here / "classes.json").read_text()), c)
    else:
        (here / "enums.json").write_text(json.dumps(enums(R), indent=0))
    (here / "classes.json").write_text(json.dumps(c, indent=0))
    print(len(c), "classes,", sum("bus" not in v for v in c.values()), "without a bus flag (not in this Renode)")
    return c


if __name__ == "__main__":
    main(*sys.argv[1:])
