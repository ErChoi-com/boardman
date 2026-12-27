"""design_from_netlist: a whole design from a compact netlist - the token-cheap way for an agent to
describe a board. Parts + nets (+ no-connects, + numeric intent) in, hierarchical schematic (auto
laid out), ERC and the synced board out. Everything is validated before a file is written: every
pin name / number exists, no pin is on two nets, every pin is on a net or marked NC, symbols and
footprints resolve. All errors come back at once, one short line each.

Text form (one statement per line, '#' starts a comment, quotes for values with spaces):
    @power                              parts below go on sheet "power" (no @ line: one flat sheet)
    U2 LM2596S-5 LM2596S-5 TO263-5      ref symbol value footprint (aliases below, or Lib:Name)
    U1 STM32F103C8Tx STM32F103C8T6 LQFP48 LCSC=C8734   then any fields as NAME=value (part numbers, MPN)
    R1-R4 R 10k 0603                    a range of refs, same part
    C1 C "100n 50V" 0603
    +12V: J1.1 U2.VIN C1.1              net: pins as REF.number or REF.pinname (all pins of that name)
    +3V3~GND: C10 C11 C12               two-pin parts: pin 1 to the first net, pin 2 to the second
    NC: U1.PA0 U1.PA1
    intent {"rails": {"+5V": {"nom": 5, "max_a": 3}}}       one line of JSON, saved as intent.json
Dict form: {"parts": {ref: [symbol, value, footprint, sheet?]}, "nets": {name: [pins]}, "nc": [pins],
            "intent": {...}, "fields": {ref: {name: value}}}
"""
from __future__ import annotations

import json
import re
import shlex
from collections import defaultdict
from pathlib import Path

from .app import mcp, resolve_fp_lib

SYM = {  # symbol aliases
    "R": "Device:R", "C": "Device:C", "CP": "Device:C_Polarized", "L": "Device:L", "FB": "Device:FerriteBead",
    "D": "Device:D", "DS": "Device:D_Schottky", "DZ": "Device:D_Zener", "TVS": "Device:D_TVS", "LED": "Device:LED",
    "Y": "Device:Crystal", "Y4": "Device:Crystal_GND24", "F": "Device:Polyfuse", "SW": "Switch:SW_Push",
    "TP": "Connector:TestPoint", "NMOS": "Device:Q_NMOS", "PMOS": "Device:Q_PMOS", "NPN": "Device:Q_NPN_BEC",
    "PNP": "Device:Q_PNP_BEC", "MH": "Mechanical:MountingHole", "MHP": "Mechanical:MountingHole_Pad",
}
FP = {  # footprint aliases
    "SOT23": "Package_TO_SOT_SMD:SOT-23", "SOT23-5": "Package_TO_SOT_SMD:SOT-23-5",
    "SOT23-6": "Package_TO_SOT_SMD:SOT-23-6", "SOT223": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
    "TO263-5": "Package_TO_SOT_SMD:TO-263-5_TabPin3", "SOIC8": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "SMA": "Diode_SMD:D_SMA", "SMB": "Diode_SMD:D_SMB", "SMC": "Diode_SMD:D_SMC", "SOD123": "Diode_SMD:D_SOD-123",
    "SOD323": "Diode_SMD:D_SOD-323", "X3225": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
    "MH3": "MountingHole:MountingHole_3.2mm_M3", "TP1": "TestPoint:TestPoint_Pad_D1.0mm",
}
# size aliases depend on the part's kind: R0603 / C0603 / L0603 / LED0603 / D... ; "0603" alone = by symbol
SIZE = {"Device:R": ("Resistor_SMD", "R"), "Device:C": ("Capacitor_SMD", "C"), "Device:L": ("Inductor_SMD", "L"),
        "Device:FerriteBead": ("Inductor_SMD", "L"), "Device:LED": ("LED_SMD", "LED"),
        "Device:Polyfuse": ("Fuse", "Fuse")}
METRIC = {"0402": "1005", "0603": "1608", "0805": "2012", "1206": "3216", "1210": "3225", "1812": "4532",
          "2512": "6332"}
FLAG_PREFER = ("Device:C", "Device:C_Polarized")  # where PWR_FLAGs go first
GROUND = re.compile(r"^(GND\w*|\w*GND|VSS\w*|0V|EARTH)$", re.I)
FIXED_FIELDS = {"reference", "value", "footprint"}   # set by the part line itself, not NAME=value
POWER = re.compile(r"^(\+.*|-\d.*|VCC\w*|VDD\w*|VBUS|VBAT|VIN|VSYS|VM|VMOT)$", re.I)


def _power_symbol(net: str, project_dir: Path) -> bool:
    """True when the net is drawn as a power symbol: its name looks like a rail AND KiCad's power
    library (or the project's) has a power symbol of that name. A rail-like name with no symbol
    (VIN, VBAT, VSYS, +5V_USB) is drawn as an ordinary net label instead."""
    if not (GROUND.match(net) or POWER.match(net)):
        return False
    from . import schematic as SC
    from . import sexpr as S
    try:
        blk = S.parse(SC._resolve_symbol(f"power:{net}", project_dir))
    except Exception:
        return False
    return S.first(blk, "power") is not None


def _name_nets(path: str, nets: dict) -> int:
    """Write each netlist net's own name onto the sheet. Auto layout draws the wires but names only
    nets it had to label, so VSENSE or LED_A would come out as Net-(R1-Pad2), and intent, checks and
    the board that name them would not find them. A local label goes on a plain mid-run cell of one
    of the net's wires (no junction or crossing there), the one whose text runs over the least."""
    from . import schematic as SC
    from . import sch_router as R
    from .sch_labels import refuse_label_on_label
    sch = SC.Sch(path)
    m = R._Model(sch, by_name=False)
    named = {t for _, t, _ in m._labels}
    from .sch_drawing_check import label_claimer
    claim = label_claimer(sch)
    added = 0
    for name, pins in nets.items():
        here = [q for q in pins if q in m.pins]
        if name in named or not here:
            continue
        comp = m.comp(m.pins[here[0]]["node"])
        cands = []
        for cell, items in m.occ.items():
            if len(items) != 1 or items[0][0] != "wint" or m.comp(items[0][1]) != comp:
                continue
            orient = items[0][2]
            dx, dy = (1, 0) if orient == "H" else (0, -1)
            span = [(cell[0] + dx * k, cell[1] + dy * k) for k in range(1, len(name) + 3)]
            clash = sum(1 for c in span if c in m.geo or any(m.comp(n) != comp for _, n, _ in m.occ.get(c, [])))
            cands.append(((clash, orient != "H", cell[1], cell[0]), cell, orient))
        cands.sort(key=lambda c: c[0])
        if not cands:  # pins joined end to end with no wire: a stub off the first pin
            SC.label_pin(path, here[0], name)
        else:
            # the first cell where the text, as KiCad draws it, clears every body, text, foreign wire and
            # pin (the drawing check's own measure, either way round); else the least covered cell
            pick = next(((cell, ang) for _, cell, orient in cands
                         for ang in ((0, 180) if orient == "H" else (90, 270))
                         if claim("label", name, (R._mm(cell[0]), R._mm(cell[1])), ang)), None)
            if pick is None:
                pick = (cands[0][1], 0 if cands[0][2] == "H" else 90)
            cell, ang = pick
            sch = SC.Sch(path)
            refuse_label_on_label(sch.text, name, R._mm(cell[0]), R._mm(cell[1]))
            sch.insert(SC._label_block("local", name, R._mm(cell[0]), R._mm(cell[1]), ang))
            sch.save()
        added += 1
    return added


def _expand_refs(tok: str) -> list[str]:
    m = re.fullmatch(r"([A-Za-z_#]+)(\d+)-(?:\1)?(\d+)", tok)
    if m and int(m.group(3)) >= int(m.group(2)):
        return [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    return [tok]


def _fp(alias: str, sym: str) -> str:
    if ":" in alias:
        return alias
    if alias in METRIC and sym in SIZE:
        lib, pre = SIZE[sym]
        return f"{lib}:{pre}_{alias}_{METRIC[alias]}Metric"
    if alias in FP:
        return FP[alias]
    raise KeyError(alias)


def parse(netlist) -> dict:
    """Text or dict -> {'parts': {ref: (symbol, value, footprint_alias, sheet)}, 'nets': {name: [pins]},
    'nc': [pins], 'intent': dict}; syntax errors collected, raised together."""
    errs = []
    if isinstance(netlist, dict):
        bad = set(netlist) - {"parts", "nets", "nc", "intent", "fields"}
        if bad:
            raise ValueError(f"unknown keys {sorted(bad)}")
        parts = {}
        for ref, v in (netlist.get("parts") or {}).items():
            if not isinstance(v, (list, tuple)) or len(v) not in (3, 4) or not all(isinstance(x, str) for x in v):
                errs.append(f"{ref}: want [symbol, value, footprint, sheet?]")
                continue
            parts[ref] = (v[0], v[1], v[2], v[3] if len(v) == 4 else "main")
        nets = {}
        for k, v in (netlist.get("nets") or {}).items():
            if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) for x in v):
                errs.append(f"net {k}: want a list of 'REF.pin'")
                continue
            nets[k] = list(v)
        nc = list(netlist.get("nc") or [])
        intent = netlist.get("intent") or {}
        fields = {}
        for ref, fs in (netlist.get("fields") or {}).items():
            if not isinstance(fs, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in fs.items()):
                errs.append(f"fields {ref}: want {{name: value}} of strings")
                continue
            fields[ref] = dict(fs)
    elif isinstance(netlist, str):
        parts, nets, nc, intent, sheet, fields = {}, defaultdict(list), [], {}, "main", {}
        for i, raw in enumerate(netlist.splitlines(), 1):
            line = raw.split("#", 1)[0].strip() if not raw.strip().startswith("intent") else raw.strip()
            if not line:
                continue
            try:
                if line.startswith("@"):
                    sheet = line[1:].strip() or "main"
                    if not re.fullmatch(r"[A-Za-z][\w-]*", sheet):
                        errs.append(f"L{i}: bad sheet name {sheet!r}")
                elif line.startswith("intent"):
                    intent = json.loads(line[len("intent"):])
                elif re.match(r"^NC\s*:", line):
                    nc += line.split(":", 1)[1].split()
                elif re.match(r"^[^\s:]+\s*:", line):
                    name, pins = line.split(":", 1)
                    name = name.strip()
                    if "~" in name and not name.startswith("~"):
                        a, b = name.split("~", 1)
                        for t in pins.split():
                            for r in _expand_refs(t):
                                nets[a].append(f"{r}.1")
                                nets[b].append(f"{r}.2")
                    else:
                        nets[name] += [p for t in pins.split() for p in _expand_pin(t)]
                else:
                    tok = shlex.split(line)
                    extra = [t for t in tok[4:] if "=" in t]
                    if len(tok) < 4 or len(extra) != len(tok) - 4:
                        errs.append(f"L{i}: part line wants 'REF symbol value footprint [NAME=value ...]', "
                                    f"got {len(tok)} fields")
                        continue
                    fs = dict(t.split("=", 1) for t in extra)
                    for r in _expand_refs(tok[0]):
                        if r in parts:
                            errs.append(f"L{i}: {r} defined twice")
                        parts[r] = (tok[1], tok[2], tok[3], sheet)
                        if fs:
                            fields[r] = fs
            except ValueError as e:
                errs.append(f"L{i}: {e}")
        nets = dict(nets)
    else:
        raise ValueError("netlist must be text or a dict")
    for ref, fs in fields.items():
        if ref not in parts:
            errs.append(f"fields for {ref}: no such part")
        for k in fs:
            if not k.strip() or k.strip().lower() in FIXED_FIELDS:
                errs.append(f"{ref}: field name {k!r} is empty or set by the part line itself")
    from .design_check import _KEYS   # intent.json is what check_board reads: refuse what it would refuse
    if not isinstance(intent, dict):
        errs.append(f"intent must be a JSON object, got {type(intent).__name__}")
    elif set(intent) - set(_KEYS):
        errs.append(f"intent: unknown key(s) {sorted(set(intent) - set(_KEYS))}; allowed: {list(_KEYS)} "
                    "(check.board's help says what each holds)")
    if errs:
        raise ValueError("; ".join(errs))
    return {"parts": parts, "nets": nets, "nc": nc, "intent": intent, "fields": fields}


def _expand_pin(t: str) -> list[str]:
    """'R1-R4.2' -> R1.2 .. R4.2; 'U1.5' unchanged."""
    if "." not in t:
        raise ValueError(f"pin {t!r} is not REF.pin")
    ref, pin = t.split(".", 1)
    return [f"{r}.{pin}" for r in _expand_refs(ref)]


def _symbol_pins(lib_id: str, project_dir: Path | None):
    """name / number -> [numbers], units, types, and stack: number -> the numbers stacked with it (same
    unit, position and name, like USB-C's hidden VBUS/GND pins), which KiCad joins as one pin."""
    from . import schematic as SC
    from . import sexpr as S
    t = S.parse(SC._resolve_symbol(lib_id, project_dir))
    t = t[0] if isinstance(t[0], list) else t
    units = {int(m.group(1)) for s in S.find(t, "symbol") if isinstance(s[1], str)
             for m in [re.search(r"_(\d+)_(\d+)$", s[1])] if m} - {0} or {1}
    out, types, at = defaultdict(list), {}, defaultdict(list)
    for u in sorted(units):
        for p in SC._lib_pins(t, u):
            types.setdefault(p["number"], p["type"])
            at[(u, p["x"], p["y"], p["name"])].append(p["number"])
            if p["number"] not in out[p["number"]]:
                out[p["number"]].append(p["number"])
            if p["name"] and p["name"] != "~" and p["number"] not in out[p["name"]]:
                out[p["name"]].append(p["number"])
    stack = {n: ns for ns in at.values() for n in ns}
    return out, sorted(units), types, stack


def check(d: dict, project_dir: Path | None = None) -> tuple[dict, list[str]]:
    """Resolve aliases and pins. Returns (resolved, errors): resolved = parts with full ids, pins per
    ref, nets as REF.number lists."""
    errs, parts, pins_of, units, types, stack = [], {}, {}, {}, {}, {}
    for ref, (sym, value, fp, sheet) in d["parts"].items():
        lib = SYM.get(sym, sym)
        if ":" not in lib:
            errs.append(f"{ref}: symbol {sym!r} is not an alias or Lib:Name")
            continue
        try:
            pins_of[ref], units[ref], types[ref], stack[ref] = _symbol_pins(lib, project_dir)
        except (KeyError, FileNotFoundError) as e:
            errs.append(f"{ref}: {e.args[0] if e.args else e}")
            continue
        try:
            full = _fp(fp, lib)
        except KeyError:
            errs.append(f"{ref}: footprint {fp!r} is not an alias or Lib:Name")
            continue
        flib, fname = full.split(":", 1)
        try:
            if not (resolve_fp_lib(flib, project_dir) / f"{fname}.kicad_mod").exists():
                errs.append(f"{ref}: no footprint {full}")
        except FileNotFoundError:
            errs.append(f"{ref}: no footprint library {flib}")
        parts[ref] = (lib, value, full, sheet)
    nets, used = {}, {}

    def resolve(p, where):
        if "." not in p:
            errs.append(f"{where}: {p!r} is not REF.pin")
            return []
        ref, x = p.split(".", 1)
        if ref not in d["parts"]:
            errs.append(f"{where}: no part {ref}")
            return []
        if ref not in pins_of:
            return []
        nums = pins_of[ref].get(x)
        if not nums:
            names = sorted(k for k in pins_of[ref] if not k.isdigit())
            near = [k for k in names if k.upper().startswith(x.upper()[:2])][:4]
            errs.append(f"{where}: {ref} has no pin {x!r}" + (f" (try {', '.join(near)})" if near else ""))
            return []
        return [f"{ref}.{n}" for n in nums]

    def use(q, net):    # a pin and the pins stacked with it (wiring one wires them all)
        ref, n = q.split(".", 1)
        for m in stack[ref].get(n, [n]):
            used[f"{ref}.{m}"] = net

    for name, ps in d["nets"].items():
        out = []
        for p in ps:
            for q in resolve(p, name):
                if q in used and used[q] != name:
                    errs.append(f"{q} on {used[q]} and {name}")
                elif q not in used:
                    use(q, name)
                    out.append(q)
        if len(out) < 2:
            errs.append(f"net {name}: {len(out)} pin")
        nets[name] = out
    nc = []
    for p in d["nc"]:
        for q in resolve(p, "NC"):
            if used.get(q):
                errs.append(f"{q} NC but on {used[q]}")
            elif q not in used:
                use(q, None)
                nc.append(q)
    for ref in pins_of:
        if SYM.get(d["parts"][ref][0], d["parts"][ref][0]).startswith("Mechanical:"):
            continue
        left = sorted({n for ns in pins_of[ref].values() for n in ns} - {q.split(".", 1)[1] for q in used
                                                                          if q.split(".")[0] == ref})
        if left:
            errs.append(f"{ref}: unconnected {','.join(left[:12])}{'…' if len(left) > 12 else ''} (net or NC)")
    stacked = {f"{ref}.{n}": [f"{ref}.{m}" for m in ms] for ref, st in stack.items() for n, ms in st.items() if len(ms) > 1}
    return {"parts": parts, "nets": nets, "nc": nc, "units": units, "types": types, "stacked": stacked}, errs


@mcp.tool()
def design_from_netlist(directory: str, name: str, netlist: str | dict, pcb: bool = True,
                        check_only: bool = False, pwr_flags: bool = True) -> dict:
    """Whole design from a compact netlist (token-cheap; see the module doc for the grammar):
      @sheet / 'REF symbol value footprint [NAME=value ...]' / 'NET: REF.pin ...' / 'A~B: R1 R2' / 'NC: ...' /
      intent {json}
    or {"parts": {ref: [sym, value, fp, sheet?]}, "nets": {...}, "nc": [...], "intent": {...},
        "fields": {ref: {name: value}}}. Fields (LCSC=C8734, MPN=...) go on the symbol and travel to the board.
    Aliases: symbols R C CP L FB D DS DZ TVS LED Y Y4 F SW TP NMOS PMOS NPN PNP MH; footprints 0402..2512
    (by symbol kind), SOT23(-5/-6) SOT223 TO263-5 SOIC8 SMA SMB SMC SOD123 SOD323 X3225 MH3 TP1, or Lib:Name.
    Pins: REF.number or REF.pinname. Nets named like GND / +3V3 / VCC* become power symbols.
    Validates everything first and fails with every error (one line each) before writing a file;
    check_only=True stops there. directory: empty, new, or a project create.project made there with
    nothing placed yet (its create.symbol / create.footprint libraries are used); a failed build leaves
    it as it was. pwr_flags: a PWR_FLAG on each power net no power-output pin drives. Builds <directory>/<name>.kicad_pro with one sub-sheet per @sheet
    (flat if none), auto-laid-out sheets, intent.json, ERC, and (pcb=True) the synced board.
    Returns {ok, parts, nets, sheets, erc:{e,w}, pcb:{added, nets}} - terse by design."""
    d = parse(netlist)
    out = Path(directory)
    res, errs = check(d, out)
    why = _not_fillable(out, name)
    if errs:
        errs += [why] if why else []
        raise ValueError(f"{len(errs)} errors: " + " | ".join(errs[:60]) + (" | …" if len(errs) > 60 else ""))
    if why:
        raise FileExistsError(why)
    if check_only:
        return {"ok": 1, "parts": len(res["parts"]), "nets": len(res["nets"])}
    before = {q: q.read_bytes() if q.is_file() else None for q in out.rglob("*")} if out.exists() else None
    try:
        return _build(out, name, d, res, pcb, pwr_flags)
    except BaseException:
        _restore(out, before)
        raise


_KEEP = ("sym-lib-table", "fp-lib-table", "fp-info-cache")   # besides *.kicad_sym, *.pretty


def _not_fillable(out: Path, name: str) -> str | None:
    """Why <name> can't be built in out, or None. An empty or missing folder is fine, and so is one
    holding only what create.project / create.symbol / create.footprint made: project <name> with
    nothing placed yet, its libraries and library tables."""
    if not out.exists():
        return None
    if not out.is_dir():
        return f"{out} is a file, not a folder"
    own = {f"{name}{e}" for e in (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl")}
    other = sorted(q.name for q in out.iterdir() if q.name not in own and q.name not in _KEEP
                   and not (q.suffix == ".kicad_sym" and q.is_file()) and not (q.suffix == ".pretty" and q.is_dir()))
    hint = (f": {out} must be empty or hold only project {name!r} as create.project made it (nothing placed), "
            f"plus its libraries; use a new folder, or name={name!r} must match the project there")
    sch, pcb = out / f"{name}.kicad_sch", out / f"{name}.kicad_pcb"
    if (out / f"{name}.kicad_pro").exists():
        if not (sch.exists() and pcb.exists()):
            return f"project {name} in {out} lacks its .kicad_sch or .kicad_pcb" + hint
        if re.search(r"\((lib_id|sheet)\s", sch.read_text(encoding="utf-8")):
            return f"{sch.name} already has symbols or sheets" + hint
        if re.search(r"\(footprint\s", pcb.read_text(encoding="utf-8")):
            return f"{pcb.name} already has footprints" + hint
    elif sch.exists() or pcb.exists():
        return f"{out} has {name}.kicad_sch/.kicad_pcb but no {name}.kicad_pro" + hint
    return f"{out} already holds {', '.join(other[:6])}" + hint if other else None


def _restore(out: Path, before: dict | None):
    """Undo a failed build: remove what it added, put back the bytes of what it changed."""
    import shutil
    if before is None:
        shutil.rmtree(out, ignore_errors=True)
        return
    for q in sorted(out.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        if q not in before:
            q.rmdir() if q.is_dir() else q.unlink()
    for q, data in before.items():
        if data is not None and (not q.exists() or q.read_bytes() != data):
            q.write_bytes(data)


def _build(out: Path, name: str, d: dict, res: dict, pcb: bool, pwr_flags: bool) -> dict:
    from . import hierarchy, project, sch_autoplace, sch_nets
    from . import schematic as SC
    from .cli_tools import run_erc
    if not (out / f"{name}.kicad_pro").exists():
        project.create_project(str(out), name)
    root = out / f"{name}.kicad_sch"
    sheets = list(dict.fromkeys(s for *_, s in res["parts"].values()))
    flat = sheets == ["main"]
    files = {}
    for i, s in enumerate(sheets):
        if flat:
            files[s] = root
        else:
            hierarchy.add_sheet(str(root), s, x_mm=30 + 45 * (i % 4), y_mm=40 + 40 * (i // 4),
                                width_mm=35.56, height_mm=25.4)
            files[s] = out / f"{s}.kicad_sch"
    count = defaultdict(int)
    for ref, (lib, value, fp, sheet) in res["parts"].items():
        k = count[sheet]
        count[sheet] += 1
        x, y = 30 + (k % 8) * 30, 30 + (k // 8) * 30
        SC.add_symbol(str(files[sheet]), lib, x, y, value=value, ref=ref, footprint=fp)
        for fk, fv in d["fields"].get(ref, {}).items():
            SC.set_symbol_field(str(files[sheet]), ref, fk, fv)
        for u in res["units"][ref][1:]:
            SC.add_symbol(str(files[sheet]), lib, x + 12 * u, y, ref=ref, unit=u)
    sheet_of = {ref: v[3] for ref, v in res["parts"].items()}
    per = {s: {"nets": defaultdict(list), "power": defaultdict(list), "nc": []} for s in sheets}
    for n, ps in res["nets"].items():
        pw = _power_symbol(n, out)
        for q in ps:
            (per[sheet_of[q.split(".")[0]]]["power" if pw else "nets"])[n].append(q)
    for q in res["nc"]:
        per[sheet_of[q.split(".")[0]]]["nc"].append(q)
    spans = defaultdict(set)
    for s, v in per.items():
        for n in v["nets"]:
            spans[n].add(s)
    lay = {}
    for s in sheets:
        v = per[s]
        nets = {}
        for n, ps in v["nets"].items():
            if len(spans[n]) > 1:
                SC.label_pin(str(files[s]), ps[0], n, kind="global")
            if len(ps) > 1:
                nets[n] = ps
        r = sch_autoplace.auto_layout_schematic(str(files[s]), nets, dict(v["power"]), v["nc"])
        _name_nets(str(files[s]), dict(v["nets"]))
        lay[s] = r.get("paper")
        # a net drawn only as wires would be named after a pin (Net-(D1-A)): label it with its own name
        sch_nets.name_nets(str(files[s]), {ps[0]: n for n, ps in nets.items() if len(spans[n]) == 1})
        sch_autoplace.tidy_fields(str(files[s]))  # a name label may have landed on a Reference or Value
    flags, flagged = [], set()
    if pwr_flags:  # a power net with no power-output pin on it gets one PWR_FLAG (ERC: input power not driven)
        for n, ps in res["nets"].items():
            if (GROUND.match(n) or POWER.match(n)) and not any(
                    res["types"][q.split(".")[0]].get(q.split(".", 1)[1]) == "power_out" for q in ps):
                # a flag hangs off a lone two-pin part's end (caps first) - connector pins sit a pitch apart
                kind = lambda q: (0 if res["parts"][q.split(".")[0]][0] in FLAG_PREFER else
                                  1 if len(res["types"][q.split(".")[0]]) == 2 else 2, q)
                q = min(ps, key=kind)
                SC.add_power_flag(str(files[sheet_of[q.split(".")[0]]]), q)
                flags.append(n)
                flagged.add(str(files[sheet_of[q.split(".")[0]]]))
        for f in sorted(flagged):   # a flag's name is long: it may have landed beside a wire or another text
            sch_autoplace.tidy_fields(f)
    if d["intent"]:
        (out / "intent.json").write_text(json.dumps(d["intent"], indent=1), encoding="utf-8")
    erc = run_erc(str(root))
    rep = json.loads(Path(erc["report"]).read_text(encoding="utf-8"))
    viol = [v for sh in rep.get("sheets", []) for v in sh.get("violations", [])]
    errs_ = [v for v in viol if v.get("severity") == "error"]
    result = {"ok": 1, "parts": len(res["parts"]), "nets": len(res["nets"]), "sheets": lay,
              "erc": {"e": len(errs_), "w": len(viol) - len(errs_),
                      "types": sorted({v.get("type") for v in viol})},
              "flags": flags, "sch": str(root)}
    if pcb:
        from .sync import sync_pcb_from_schematic
        sy = sync_pcb_from_schematic(str(root))
        result["pcb"] = {"added": len(sy.get("added", [])), "nets": sy.get("nets"),
                         "no_fp": sy.get("symbols_without_footprint")}
    return result
