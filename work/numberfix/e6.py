from ed import *
edit('kicad_mcp/check_voltages.py',[
('''_CLAMP = re.compile(r"Device:D(_|$)|Diode:|Power_Protection:")
PLUGGED_MAX = 4                                    # connector nets given a range that are solved at every end
''','''_DIODE = re.compile(r"Device:D(_|$)|Diode:")
_TWO_WAY = re.compile(r"zener|tvs", re.I)          # a diode that also conducts backwards, past its voltage
'''),
('''def _not_its_dc(parts''','''def _fed_by_board(parts, knets, names, elems, absent, sp, live: set, sensed: set, plug: set):
    """fed(net): can something on the board feed this connector net: a rail, an output, a chip's pin that may drive? Followed
    along what conducts: a resistor, coil, fuse or switch both ways, a diode from anode to cathode only (so one to ground or
    up to a rail feeds nothing, and one from a rail or another plug does), a transistor between its two power pins.
    sensed: nets the intent says are read (adc), where a microcontroller's pin drives nothing."""
    feeds, strong = {}, set()
    def link(x, y, both=True):
        if x != y:
            feeds.setdefault(x, set()).add(y)
            if both:
                feeds.setdefault(y, set()).add(x)
    for name, k, ns, _ in elems:
        if k == "D":
            link(ns[1], ns[0], bool(_TWO_WAY.search(parts.get(_ref(name, parts), {}).get("lib", ""))))
        elif k != "C":
            ns = [n for i, n in enumerate(ns) if k not in "MJ" or i != 1]        # not a gate
            for x, y in itertools.combinations(ns, 2):
                link(x, y)
    for ref in absent:
        info = parts[ref]
        lib, pins = info["lib"], [(str(d["name"]).upper(), d["type"], sp(names[d["net"]])) for d in info.get("pins", {}).values() if d["net"] in names]
        if CONNECTOR_REF.match(ref) or lib.startswith("Connector") or _NO_PART.search(lib):
            continue
        if _DIODE.match(lib):
            for (a, _, x), (b, _, y) in itertools.permutations(pins, 2):
                if _TWO_WAY.search(lib) or b.startswith("A") and not a.startswith("A") or a.startswith("K") and not b.startswith("K"):
                    link(x, y, False)
        elif re.match(r"Transistor_|Device:Q_", lib):
            for (_, _, x), (_, _, y) in itertools.combinations([p for p in pins if p[0] not in ("G", "B")], 2):
                link(x, y)
        elif all(typ == "passive" for _, typ, _ in pins) and not lib.startswith("Power_Protection:"):
            for (_, _, x), (_, _, y) in itertools.combinations(pins, 2):
                link(x, y)
        else:
            strong |= {x for _, typ, x in pins if typ not in _NO_EFFECT and not (typ == "bidirectional" and x in sensed)
                       and not (lib.startswith("Power_Protection:") and typ not in _DRIVES - {"bidirectional"})}

    def fed(net):
        start = sp(names[net])
        seen, todo = set(), [(start, False)]
        while todo:
            x, one_way = todo.pop()
            if x == "0" or (x, one_way) in seen:
                continue
            seen.add((x, one_way))
            if x in live or x in strong or one_way and x in plug and x != start:
                return True
            todo += [(y, one_way or x not in feeds.get(y, ())) for y in feeds.get(x, ())]
        return False
    return fed


def _not_its_dc(parts'''),
('''_fed_by_board(parts, knets, names, elems, absent, sp, kn, {sp(n) for n, v in rail_v.items() if v} | driven, set(sensed), want)
        plug = {n for n in want if names[n] not in rail_v and sp(names[n]) not in driven | {"0"} and any(
            CONNECTOR_REF.match(ref) or parts[ref]["lib"].startswith("Connector") for ref, *_ in knets[names[n]])}
''','''_fed_by_board(
            parts, knets, names, elems, absent, sp, {sp(names[n]) for n in rails_unknown if n not in plug} | {sp(n) for n, v in rail_v.items() if v} | driven,
            {sp(names[n]) for n in sensed if n in names}, {sp(names[n]) for n in plug})
'''),
('''        # a net that only a plug feeds is a source''','''        plug = {n for n in want if names[n] not in rail_v and sp(names[n]) not in driven | {"0"} and any(
            CONNECTOR_REF.match(ref) or parts[ref]["lib"].startswith("Connector") for ref, *_ in knets[names[n]])}
        # a net that only a plug feeds is a source'''),
('''then=None, closed: bool = False) -> dict:''','''then=None, closed: bool = False, sensed=()) -> dict:'''),
('''closed: fuses and ferrites are closed for then too."""''','''closed: fuses and ferrites are closed for then too.
    sensed: nets that a microcontroller's pin only reads (the intent's adc)."""'''),
('"given": sorted(given_in)','"given": sorted(inputs)'),
('''        top, bot = max(sup), min(sup)
        judged''','''        top, bot = max(sup), min(sup)
        alike = [row for row in at_corner if all(abs(row.get(n, 0.0) - volts[n]) < 0.01 * max(top - bot, 0.01) for _, n, t in pins if t == "power_in")]
        judged'''),
('''            v = volts[net]
            if v > top + margin:''','''            now = [row[net] for row in alike if net in row]      # at every corner that leaves the chip its supply
            v = max(now) if max(now) > top + margin else min(now)
            if v > top + margin:'''),
])
edit('kicad_mcp/design_check.py',[
('''                net = t[1].lstrip("/")
                if net in it["rails"]:
                    nom, lo, hi = it["rails"][net]
                    rails_used[net] = [lo, hi]
''','''                net = names.get(t[1], t[1].lstrip("/"))
                if net in it["rails"] or net in ctx["inputs"]:
                    nom, lo, hi = it["rails"].get(net) or (ctx["inputs"][net][1], *ctx["inputs"][net])
                    rails_used[net] = [lo, hi]
'''),
('''        full = {n.lstrip("/"): n for n in ctx["knets"]}
        vars_ = []''','''        full = {n.lstrip("/"): n for n in ctx["knets"]}
        names = {sp(f): n for n, f in full.items()}
        vars_ = []'''),
('''        for n in ctx["given"]:
            out_nets[n] = {"given": True, "min": it["nets"][n][0], "max": it["nets"][n][1], "ok": None}
        live = [n for n in targets if n not in unknown and n not in ctx["given"] and n in full''','''        for n, (lo, hi) in ctx["inputs"].items():
            out_nets[n] = {"given": True, "min": lo, "max": hi, "ok": None}
        live = [n for n in targets if n not in unknown and n not in ctx["inputs"] and n in full'''),
('n in unknown and n not in ctx["given"]:','n in unknown:'),
('''rails={n: v[0] for n, v in it["rails"].items()}, then=then, timeout_s=timeout)
    for n, e''','''rails={n: v[0] for n, v in it["rails"].items()}, then=then, timeout_s=timeout, closed=True, sensed=it["adc"])
    for n, e'''),
('''        res = CV.check_voltages(str(sch), expect={n: list(w) for n, w in it["nets"].items()},
                                rails={n: v[0] for n, v in it["rails"].items()})
''','''        res = CV._check_voltages(str(sch), expect={n: list(w) for n, w in it["nets"].items()},
                                 rails={n: v[0] for n, v in it["rails"].items()}, sensed=it["adc"])
'''),
('''        warns += [_fmt(v) if "check" in v else str(v) for v in res["warnings"] if mine(v)]
''','''        warns += [f"{v['net']}: {v['why']}" if v["check"] == "given" else _fmt(v) for v in res["warnings"] if mine(v)]
'''),
])
edit('kicad_mcp/stress.py',[
('''    # a range given for a net on a connector is what can be plugged in: solved at its ends, as a rail is
    plugged = {n: r for n, r in it["nets"].items() if b.rail(n) is None
               and any(CV.CONNECTOR_REF.match(r_) or str(b.parts[r_].get("lib", "")).startswith("Connector") for r_, _ in b.nets.get(n, ()) if r_ in b.parts)}
    vary = [(n, lo, hi) for n, (nom, lo, hi) in sorted(it["rails"].items()) if hi > lo] + \\
        [(n, lo, hi) for n, (lo, hi) in sorted(plugged.items())]
    corners = _corners(vary)
    rows_out''','''    rows_out'''),
('''        moved.update(ctx["moved"])
''','''        moved.update(ctx["moved"])
        # a range given for a net on a connector is what can be plugged in: solved at its ends, as a rail is
        plugged = {**ctx["inputs"], **ctx["plugged"]}
        corners = _corners([(n, lo, hi) for n, (nom, lo, hi) in sorted(it["rails"].items()) if hi > lo] + [(n, *r) for n, r in sorted(plugged.items())])
'''),
('_split(ctx["netlist"])\n        rail_elem','_split(ctx["netlist"][:-1] + ctx["plug_lines"] + [".end"])\n        rail_elem'),
('''        CV._check_voltages(b.path, rails={**{n: v[1] for n, v in plugged.items()}, **{n: v[0] for n, v in it["rails"].items()}}, then=then,
                           closed=True)
''','''        CV._check_voltages(b.path, expect={n: list(r) for n, r in it["nets"].items()}, rails={n: v[0] for n, v in it["rails"].items()},
                           then=then, closed=True, sensed=it["adc"])
'''),
])
