from ed import *
edit('kicad_mcp/design_check.py',[
('''_IADJ = [(re.compile(p, re.I), i) for p, i in ((r"LM317", 50e-6), (r"LM1117|AMS1117|LD1117|TLV1117", 60e-6))]
_VREF = [(re.compile(p, re.I), v) for p, v in (
    (r"LM317", 1.25), (r"LM1117|AMS1117|LD1117|TLV1117", 1.25), (r"LM2596|LM2576", 1.23),
    (r"LM5017|LM5018", 1.225), (r"LMR16006|LMR16010|LMR16020", 0.8), (r"TPS6213[0-3]", 0.8),
    (r"MP1584", 0.8), (r"TPS5430|TPS5450", 1.221), (r"LMR14020|LMR14030", 0.75),
    (r"TPS563200|TPS562200", 0.768), (r"TPS54302|TPS54202", 0.596), (r"XL4015|XL4016", 1.25))]
''','''# A whole part number each, with the order codes of its adjustable version: one of a fixed version (LM2596S-5.0,
# LMR16006YQ5, TPS62133) or of a part that isn't here gives no Vref, never a neighbour's
_VREF = [(re.compile(rf"(?:{p})(?:/NOPB)?(?:-?Q1)?", re.I), v, i, doc) for p, v, i, doc in (
    (r"LM317(?:[AMLTKD]|HV|EMP|DCY|KCS|KTT|BT|BD2T|LZ|LD|MDT|D2T)?R?", 1.25, 50e-6, "TI SLVS044"),
    (r"LM1117(?:(?:DTX?|MPX?|LDX?|SX?|T|IDTX?|IMPX?|ILDX?)?-ADJ)?", 1.25, 60e-6, "TI SNOS412"),
    (r"AMS1117(?:C[DS])?(?:-ADJ)?", 1.25, 55e-6, "AMS1117"), (r"LD1117(?:V|S(?:TR)?|DT(?:TR)?)?", 1.25, 60e-6, "ST LD1117"),
    (r"TLV1117(?:-ADJ|C(?:DCY|DRJ|KCS|KTT|KVU)R?|I(?:DCY|DRJ|KCS|KTT|KVU)R?)?", 1.25, 80e-6, "TI SLVS561"),
    (r"LM2596(?:(?:[ST]X?)?-ADJ|D?SADJR?4?G?|TV?ADJG)?", 1.23, 0, "TI SNVS124"),
    (r"LM2576(?:HV)?(?:(?:[ST]X?)?-ADJ|D2T-ADJR?4?G?)?", 1.23, 0, "TI SNVS107"),
    (r"LM5017(?:MRX?E?|SDX?E?)?", 1.225, 0, "TI SNVS783"), (r"LM5018(?:MRX?E?|SDX?E?)?", 1.225, 0, "TI SNVS787"),
    (r"LMR16006(?:[XY]Q?(?:DDC[RT]?)?)?", 0.765, 0, "TI SNVSA24"), (r"LMR16010(?:P?DDAR?)?", 0.75, 0, "TI SNVSAH7"),
    (r"LMR16030(?:[SP]?DDAR?|[SP])?", 0.75, 0, "TI SNVSAH9"), (r"LMR14020(?:S(?:DDAR?|DPR[RT]?)?)?", 0.75, 0, "TI SNVSAA5"),
    (r"LMR14030(?:S(?:DDAR?|DPR[RT]?)?)?", 0.75, 0, "TI SNVSA81"), (r"TPS62130A?(?:RGT[RT]?)?", 0.8, 0, "TI SLVSAG7"),
    (r"MP1584(?:EN)?(?:-LF)?(?:-Z)?", 0.8, 0, "MPS MP1584"), (r"TPS543[01](?:DDAR?)?", 1.221, 0, "TI SLVS632"),
    (r"TPS5450(?:DDAR?)?", 1.221, 0, "TI SLVS757"), (r"TPS56[23]200(?:DDC[RT]?)?", 0.765, 0, "TI SLVSCB0"),
    (r"TPS54302(?:DDC[RT]?)?", 0.596, 0, "TI SLVSDG6"), (r"TPS54202(?:DDC[RT]?)?", 0.596, 0, "TI SLVSD26"),
    (r"XL4015(?:E1)?", 1.25, 0, "XLSEMI XL4015"), (r"XL4016(?:E1)?", 1.25, 0, "XLSEMI XL4016"))]
_PACKAGE = re.compile(r"[\\s_,(]+(?:\\w+[-_])?(?:SOT|TO|SO|SOIC|HSOP|WSON|VQFN|QFN|[DT]?D2?PAK)[-_]?\\d*[\\w.-]*\\)?$", re.I)
_FIXED = re.compile(r"[-A-Z]\\d{1,2}(\\.\\d+)?(TR)?$", re.I)      # AMS1117-3.3, LD1117S33TR, LMR16006YQ5
'''),
('''def _regulators(b: _Board''','''def _table_vref(info: dict) -> tuple | None:
    """(Vref, ADJ pin current, datasheet) of the adjustable regulator the Value names, as a whole part number and maybe
    its package. None for any other, and for a bare 'LM2596' drawn with the symbol of a fixed version."""
    value = _PACKAGE.sub("", str(info.get("value", "")).strip())
    for p, v, i, doc in _VREF:
        if p.fullmatch(value):
            own = re.sub(r"_.*", "", str(info.get("lib", "")).split(":")[-1])
            stem = re.match(r"[A-Z]+\\d+", value, re.I)[0].upper()
            return None if own.upper().startswith(stem) and _FIXED.search(own[len(stem):]) else (v, i, doc)
    return None


def _regulators(b: _Board'''),
('''            vref = next((v for p, v in _VREF if p.search(str(info.get("value", "")))), None)
            src = "table"
''','''            if known := _table_vref(info):
                vref, src = known[0], f"table, {known[2]}"
'''),
('''                          "why": f"no Vref known for {info.get('value')}: give''','''                          "why": f"no Vref known for {info.get('value')} (a fixed version, or not in the table): give'''),
('''            iadj = next((i for p, i in _IADJ if p.search(str(info.get("value", "")))), 0.0)
''','''            iadj = (_table_vref(info) or (0, 0.0))[1]
'''),
('''    "supply, enable and boot pins left open or held the wrong way",
    "I2C or SWD lines swapped, an I2C bus''','''    "enable and boot pins left open or held the wrong way, a chip's supply unit not placed, and optional supply pins "
    "(VBAT, VREF) marked no-connect",
    "SWD lines swapped, I2C lines swapped at pins whose names don't say SCL or SDA, an I2C bus'''),
('    for step in (bus_checks.i2c, bus_checks.usb):','    for step in (bus_checks.i2c, bus_checks.i2c_order, bus_checks.usb):'),
])
edit('kicad_mcp/bus_checks.py',[
('''  usb_cc_rd            the resistor from a Type-C CC''','''  i2c_order            a chip's SCL pin on the clock line, its SDA on the data line (1 = yes)     want: 1
      A line is clock or data by its name, else by the pins on it that can only be one (SCL, SDA2). Pins that also
      have an SPI name (SDA/SDI) count on such a line; SDI and SCK alone only when the chip has both crossed. A pin
      with other uses (a microcontroller's RC3/SCK/SCL) on the wrong line is in needs. Series resistors are followed.
  usb_cc_rd            the resistor from a Type-C CC'''),
('''def usb_side(name)''','''_I2C_NAME = re.compile(r"(?:\\w*I2C\\d*_?|IIC\\d*_?)?(SCL|SDA)(?:\\d+|[AB]|IN\\d*|OUT\\d*)?|SMB_?(CLK|DAT|DATA)")
_SERIAL = re.compile(r"SC[LK]\\d*|SCLK\\d*|SPC|SD[AIO]\\d*|SDIO|SPI|CLK|SMBUS|SM(CLK|DAT|DATA)|I2C\\d*|CCLK|MOSI|MISO")    # no other use
_CLOCK, _DATA = re.compile(r"SCK|SCLK|SPC"), re.compile(r"SDI|SDIO|SDATA|DIN|MOSI")


def _i2c_names(name) -> set:
    return {"SCL" if (m[1] or "SCL") == "SCL" and m[2] in (None, "CLK") else "SDA"
            for t in re.split(r"[^A-Z0-9]+", str(name).upper()) if (m := _I2C_NAME.fullmatch(t))}


def _i2c_role(name) -> tuple:
    """('SCL', 'SDA' or None, sure) of a chip's pin: 'pure' (nothing but I2C), 'serial' (SPI too), 'many' (other uses),
    'spi' (SCK or SDI alone, a clock or data pin of an I2C chip only if it is one)."""
    words = {t for t in re.split(r"[^A-Z0-9]+", str(name).upper()) if t}
    own = _i2c_names(name)
    if len(own) == 1:
        rest = {t for t in words if not _I2C_NAME.fullmatch(t) and not re.fullmatch(r"I2C\\d*|IIC\\d*|SMB\\w*", t)}
        return own.pop(), "pure" if not rest else "serial" if all(_SERIAL.fullmatch(t) for t in rest) else "many"
    if not own and len(words) == 1:
        w = next(iter(words))
        return ("SCL", "spi") if _CLOCK.fullmatch(w) else ("SDA", "spi") if _DATA.fullmatch(w) else (None, "")
    return None, ""


def i2c_order(b, findings, needs, corners, finding):
    """Is each chip's SCL on the clock line and its SDA on the data line?"""
    def open_(net):
        return _unwired(net) or b.ground(net) or b.rail(net) is not None or _supply(b, net)

    def pins(net):
        return [(r, p, *role) for r, p in b.nets.get(net, []) if _fitted(b, r)
                and (role := _i2c_role(b.parts.get(r, {}).get("pins", {}).get(p, {}).get("name", "")))[0]]
    lines, named = {}, {}
    for net in sorted(b.nets):
        if not open_(net) and len(own := _i2c_names(net)) == 1:
            named[net] = next(iter(own))
    for net in sorted(b.nets):
        if open_(net) or _i2c_names(net):
            continue
        by = {}
        for r, p, role, sure in pins(net):
            if sure == "pure":
                by.setdefault(role, []).append(f"{r}.{p}")
        if len(by) == 1:
            lines[net] = next(iter(by))
        elif by:
            findings.append(finding("i2c_order", net, sorted({x.split(".")[0] for v in by.values() for x in v}),
                                    f"{net} joins {', '.join(by['SCL'])} (SCL) to {', '.join(by['SDA'])} (SDA)", 0, "", (0, 0), (1, 1)))
    lines.update(named)
    on: dict = {}          # chip -> [(line, its role, pin, pin's role, sure)]
    for net, role in lines.items():
        far = []           # behind a series resistor, where the net has no name of its own
        for r, o in b.on(net, "R"):
            try:
                if o not in lines and not open_(o) and _fitted(b, r) and b.value(r) <= I2C_SERIES:
                    far.append(o)
            except ValueError:
                pass
        for n in [net, *far]:
            for r, p, its, sure in pins(n):
                on.setdefault(r, set()).add((net, role, p, its, sure))
    for r, seen in sorted(on.items()):
        crossed = {its for _, role, _, its, sure in seen if sure == "spi" and its != role}
        for net, role, p, its, sure in sorted(seen):
            pin = f"{r}.{p} {b.parts[r]['pins'][p]['name']}"
            if sure == "spi" and (len(crossed) < 2 or its == role):
                continue
            if sure == "many" and its != role:
                needs.append({"check": "i2c_order", "part": net, "why": f"{pin} is on {net}, the bus's {role}: swapped, unless "
                                                                        f"the pin is used as something else there (not checked)"})
                continue
            ok = int(its == role)
            if ok and net not in named:
                continue          # the line got its role from such pins
            findings.append(finding("i2c_order", net, [r], f"{pin}, its {'clock' if its == 'SCL' else 'data'}, is on {net}, the bus's {role}",
                                    ok, "", (ok, ok), (1, 1)))


def usb_side(name)'''),
('CC_PINS = (','I2C_SERIES = 1000.0         # a resistor up to this in an I2C line is in series with it, not a pull-up\nCC_PINS = ('),
])
edit('kicad_mcp/check_voltages.py',[
('''  'no_supply' (a chip whose supply pin sits at 0 V), ''','''  'no_supply' (a chip whose supply pin sits at 0 V), 'open_supply' (a fitted chip's supply or ground pin wired to
  nothing; one marked no-connect fails too when it is a VDD, VCC, VSS or GND, else it is a warning), '''),
('''def _is_coil(''','''_MAIN_SUPPLY = re.compile(r"[ADP]?V(DD|CC|SS|EE)(IO|A|D)?\\d*|[ADP]?GND[AD]?\\d*")


def _joined_inside(schematic_path: str) -> dict:
    """{lib id: [sets of pin numbers]} that a symbol says are joined inside the part (KiCad's jumper pin groups)."""
    from .hierarchy import project_root
    out: dict = {}
    for f in Path(project_root(schematic_path)).parent.glob("*.kicad_sch"):
        text = f.read_text(encoding="utf-8", errors="replace")
        if "(jumper_pin_groups" not in text:
            continue
        for sym in S.find(S.first(S.parse(text), "lib_symbols") or [], "symbol"):
            if groups := S.first(sym, "jumper_pin_groups"):
                out[str(sym[1])] = [{str(p) for p in g} for g in groups[1:] if isinstance(g, list)]
    return out


def open_supplies(schematic_path: str, parts: dict, knets: dict) -> tuple[list, list]:
    """(violations, warnings): supply and ground pins of fitted chips that are wired to nothing. A net with no other pin
    than supply pins of the same chip is nothing too, unless it is a power net or the pin's own name (a hidden pin)."""
    power, where, inside = _power_names(schematic_path), {}, _joined_inside(schematic_path)
    for full, pins in knets.items():
        for ref, pin, typ in pins:
            where.setdefault(ref, {}).setdefault(str(pin), []).append((full, typ))
    bad, marked = [], []
    for ref, pins in sorted(where.items()):
        info = parts.get(ref)
        if not info or ref.startswith("#") or info.get("dnp") or CONNECTOR_REF.match(ref) or info["lib"].startswith("Connector"):
            continue

        def loose(pin):
            for full, typ in pins[pin]:
                short, name = full.lstrip("/"), str(info["pins"].get(pin, {}).get("name", ""))
                alone = all(r == ref and t.split("+")[0] == "power_in" for r, _, t in knets[full])
                if not short.startswith("unconnected-") and (not alone or full in power or short in power or short == name
                                                             or _rail_volts(full) is not None):
                    return False
            return True
        for pin in sorted(pins):
            if pins[pin][0][1].split("+")[0] != "power_in" or not loose(pin):
                continue
            if any(pin in g and any(q in pins and not loose(q) for q in g - {pin}) for g in inside.get(info["lib"], ())):
                continue
            name = str(info["pins"].get(pin, {}).get("name", "")).strip("~{}")
            said = any("no_connect" in t for _, t in pins[pin])
            twin = any(q != pin and d.get("name", "").strip("~{}") == name and q in pins and not loose(q) for q, d in info["pins"].items())
            item = {"check": "open_supply", "part": ref, "pin": f"{ref}.{pin}", "why": f"{ref}'s supply pin {pin} ({name}) is wired to nothing"
                    + (", and marked no-connect" if said else "")}
            # a module's spare ground pins, and supplies a chip may do without, are left open on purpose
            if said and (not _MAIN_SUPPLY.fullmatch(re.split(r"[^A-Z0-9]", name.upper())[0]) or twin and "Module" in info["lib"].split(":")[0]):
                marked.append(item)
            else:
                bad.append(item)
    return bad, marked


def _is_coil('''),
('''    # IC pins against the chip's own supply and ground
''','''    opened, marked = open_supplies(schematic_path, parts, knets)
    violations += opened
    warnings += marked

    # IC pins against the chip's own supply and ground
'''),
])
