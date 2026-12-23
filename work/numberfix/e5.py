from ed import *
import re
p='kicad_mcp/check_voltages.py'; t=open(p).read()
def cut(a,b,new):
    global t
    i=t.index(a); j=t.index(b,i); assert t.count(a)==1,a
    t=t[:i]+new+t[j:]
# 1. seen after the inputs are known
cut('''        seen, todo = set(), ["0"] + sorted(fixed - {"0"})
''','''        unknown = {}
        drivers = {}
''','')
t=t.replace('''                  and not info.get("dnp") and not _DC_OPEN.match(info.get("lib", ""))}
''','''                  and not info.get("dnp") and not _DC_OPEN.match(info.get("lib", ""))}
        # a net that only a plug feeds is a source like a rail, at both ends of the range the intent gives it; one the
        # board feeds too keeps its value with nothing plugged in, and only ratings look at the range's ends as well
        fed = _fed_by_board(parts, knets, names, elems, absent, sp, kn, {sp(n) for n, v in rail_v.items() if v} | driven, set(sensed), want)
        plug = {n for n in want if names[n] not in rail_v and sp(names[n]) not in driven | {"0"} and any(
            CONNECTOR_REF.match(ref) or parts[ref]["lib"].startswith("Connector") for ref, *_ in knets[names[n]])}
        inputs = {n: want[n] for n in sorted(plug) if not fed(n)}
        rails_unknown = [n for n in rails_unknown if n not in inputs]
        lines_ = [f"VRAILIN{i} {sp(names[n])} 0 DC {SIM._num(hi, n)}" for i, (n, (_, hi)) in enumerate(inputs.items()) if sp(names[n]) in spice_nodes]
        rail_v.update({names[n]: hi for n, (_, hi) in inputs.items()})
        fixed |= {sp(names[n]) for n in inputs}
        netlist = netlist[:-1] + lines_ + [".end"]
        seen, todo = set(), ["0"] + sorted(fixed - {"0"})
        while todo:
            a = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            todo += [b for b in adj.get(a, ()) if b not in seen]
''',1)
t=t.replace('''                if ref not in absent or typ in _NO_EFFECT:
                    continue
''','''                if ref not in absent or typ in _NO_EFFECT or typ == "bidirectional" and full.lstrip("/") in sensed:
                    continue
''',1)
cut('''        # a net on a connector has whatever is plugged in: the range''','''        then_out = then({"given": given_in,''','''        plugged = {n: want[n] for n in sorted(plug) if n not in inputs and names[n] not in unknown}
        said = {n: r for n, r in want.items() if names[n] in unknown}
        plug_lines = [f"VRAILPL{i} {sp(names[n])} 0 DC {SIM._num(hi, n)}" for i, (n, (_, hi)) in enumerate(plugged.items()) if sp(names[n]) in spice_nodes]

        def solve(net_lines, swept):
            """[({net: V} of the swept nets, its solution)], one per corner of their ranges."""
            from .stress import _corners
            at_ = {ln.split()[1]: ln.split()[0] for ln in net_lines if ln.startswith("VRAIL")}
            out = []
            for c in _corners([(n, lo, hi) for n, (lo, hi) in swept.items()]):
                over = {at_[sp(names[n])]: v for n, v in c.items() if sp(names[n]) in at_}
                out.append((c, SIM._run_worker([" ".join([*ln.split()[:4], SIM._num(over[ln.split()[0]], "a plug")]) if ln.split()[0] in over else ln
                                                for ln in net_lines], "op", work, timeout)["vectors"]))
            return out
        # wanted ranges and chips' pins: every corner of what comes in. Ratings: also the ends of what else can be plugged in
        corners = [({}, vecs)] if then or not inputs else solve(netlist, inputs)
        rated_at = corners if then or not plugged else solve(netlist[:-1] + plug_lines + [".end"], {**inputs, **plugged})
''')
t=t.replace('''then_out = then({"given": given_in, "moved": moved, "netlist": netlist,''','''then_out = then({"inputs": inputs, "plugged": plugged, "plug_lines": plug_lines, "moved": moved, "netlist": netlist,''',1)
cut('''    low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs.items()''','''    unknown_out = {''','''    def read(corner, vecs_):
        """{net: volts} at one corner."""
        low = {SIM._pretty(k).lower(): v["re"][0] for k, v in vecs_.items() if v.get("re") and "#branch" not in k}
        out = {}
        for full in knets:
            short = full.lstrip("/")
            if full in unknown:
                continue
            if sp(full) == "0":
                out[short] = 0.0
            elif full in rail_v:  # set from its name or rails=, whatever it touches
                out[short] = corner.get(short, rail_v[full])
            elif sp(full).lstrip("/").lower() in low:
                out[short] = corner.get(short, SIM._sig(low[sp(full).lstrip("/").lower()]))
        return out
    at_corner = [read(c, v) for c, v in corners]
    volts = max(at_corner, key=lambda row: sum(row.get(n, 0.0) for n in inputs))      # what comes in at its highest
''')
cut('''    rated_rows = []           # {net''','''    ranged = {n for n, (lo, hi) in {**said, **plugged}''','''    # {net: (lowest, highest)} a rating is held against, one row per corner
    plugs = [c for c, _ in rated_at]
    rated_rows = [{**{n: (v, v) for n, v in read(c, vec).items() if n not in moved}, **said} for c, vec in rated_at]

''')
t=t.replace('''ranged = {n for n, (lo, hi) in {**said, **plugged}.items() if hi > lo}''','''ranged = {n for n, (lo, hi) in {**said, **plugged, **inputs}.items() if hi > lo}''',1)
cut('''    judged = [n for n in want if n not in unknown_out and''','''    opened, marked = open_supplies''','''    judged = [n for n in want if n not in unknown_out and n not in inputs]     # what a value was held against

    for net, (lo, hi) in sorted(want.items()):
        if net in inputs:
            warnings.append({"check": "given", "net": net, "why": "range taken as what the plug brings, not checked"})
        elif net in unknown_out:
            hint = "; if that pin only reads the net, name its net in the intent's adc" if net in plug and re.search(r"driven by \\w", unknown_out[net]) else ""
            warnings.append({"check": "expected", "net": net, "why": f"can not check: {unknown_out[net]}{hint}"})
            cant.append(f"{net}: {unknown_out[net]}{hint}")
        else:
            got = [row.get(net, float("nan")) for row in at_corner]
            off = [v for v in got if not lo - 1e-9 <= v <= hi + 1e-9]
            if off:
                violations.append({"check": "expected", "net": net, "volts": max(off, key=lambda v: max(lo - v, v - hi)), "want": [lo, hi]})

''')
open(p,'w').write(t)
