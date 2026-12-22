#!/usr/bin/env python3
"""Faults planted in copies of a good package, to prove that check_package.py catches them.

    python faults.py PACKAGE PROJECT        # PACKAGE: the folder with the zip, gerbers/ and the CSV files

Works on any package check_package passes: each fault picks its own part, track or hole from the board, breaks
a copy, and says which check must fail and what its message must name. Exit code 0: every fault was caught.
Shares nothing with the tools that write packages.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import check_package as cp  # noqa: E402


class NoRoom(Exception):
    """The board has nothing this fault could break."""


class Case:
    """A copy of a good package and of its project, to break."""

    def __init__(self, package: Path, project: Path, tmp: Path, cli: str):
        self.dir, self.project, self.cli = tmp / "package", tmp / "project", cli
        shutil.copytree(package, self.dir)
        self.source = project
        self.gerbers = next(d for d in (self.dir / "gerbers", self.dir) if any(d.glob("*.g*")))
        self.board_changed = False

    # -- the package

    def file(self, *endings):
        for e in endings:
            for f in sorted(self.gerbers.iterdir()):
                if f.name.lower().endswith(e):
                    return f
        raise NoRoom(f"no file ending in {endings}")

    def sub(self, f: Path, fn):
        old = f.read_text(encoding="utf-8")
        new = fn(old)
        assert new != old, f"nothing was planted in {f.name}"
        f.write_text(new, encoding="utf-8", newline="")

    def table(self, kind):
        """(path, rows, columns) of the parts list or the position file."""
        for f in sorted(self.dir.glob("*.csv")):
            rows = cp.table(f.read_bytes())
            cols = {k: i for k, (i, _) in cp.columns(rows).items()}
            if ("x" in cols) == (kind == "positions") and "ref" in cols:
                return f, rows, cols
        raise NoRoom(f"no {kind} file")

    def write(self, f, rows):
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        f.write_text(out.getvalue(), encoding="utf-8", newline="")

    def zip(self):
        for z in self.dir.glob("*.zip"):
            z.unlink()
            with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as out:
                for f in sorted(self.gerbers.iterdir()):
                    if f.is_file() and f.suffix != ".csv" and f.suffix != ".zip":
                        out.write(f, f.name)

    # -- the project

    def edit_board(self, fn, ending=".kicad_pcb"):
        """Change a copy of the project: the package is then of an older board."""
        if not self.project.exists():
            shutil.copytree(self.source, self.project, ignore=shutil.ignore_patterns(".*", "fab", "outputs", "*.zip"))
        f = next(iter(sorted(self.project.glob("*" + ending))))
        self.sub(f, fn)
        self.board_changed = True
        return f


# ---------------------------------------------------------------- what there is to break

class Facts:
    def __init__(self, ref: cp.Reference):
        self.ref, self.board = ref, ref.board
        self.text = ref.pcb.read_text(encoding="utf-8")
        self.parts, self.nets = ref.schematic
        self.n = len(self.board.copper)
        self.by_net = defaultdict(list)
        for p in ref.points:
            self.by_net[p.net].append(p)

    def lonely_track(self):
        """(net, width, middle, pads) of a track between two pads that nothing else joins."""
        segs = defaultdict(list)
        for m in re.finditer(r"\(segment\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)\s*\(width ([\d.]+)\)"
                             r"\s*\(layer \"(\w+)\.Cu\"\)\s*(?:\(locked yes\)\s*)?\(net (?:\d+|\"([^\"]*)\")\)", self.text):
            if m[7]:
                segs[m[7]].append((*map(float, m.groups()[:5]), m[6]))
        for net, ss in sorted(segs.items()):
            pads = self.by_net.get(net, [])
            if len(pads) != 2 or any(p.ref == "VIA" or p.drill for p in pads) or {s[5] for s in ss} != {"F"}:
                continue
            for x1, y1, x2, y2, w, _ in ss:
                mx, my = (x1 + x2) / 2, -(y1 + y2) / 2
                clear = min(((p.x - mx) ** 2 + (p.y - my) ** 2) ** 0.5 for p in self.ref.points)
                if abs(x1 - x2) + abs(y1 - y2) > 4 * w and clear > 1.2:
                    return net, w, (mx, my), pads
        raise NoRoom("no net of two pads with one track")

    def neighbours(self):
        """Two neighbouring pads of one part on the top, on different nets."""
        by_ref = defaultdict(list)
        for p in self.ref.points:
            if p.access == 1 and p.ref != "VIA" and p.net != "N/C" and not p.net.startswith("unconnected"):
                by_ref[p.ref].append(p)
        for ps in sorted(by_ref.values(), key=lambda v: -len(v)):
            for a in ps:
                for b in ps:
                    d = ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5
                    if a.net != b.net and 0.3 < d < 1.0:
                        return a, b
        raise NoRoom("no two pads close together")


def fmt(v):
    return str(round(v * 1e6))


def draw(text, commands):
    """Add commands at the end of a Gerber, before its end mark."""
    assert "%FSLAX46Y46*%" in text and "%MOMM*%" in text
    i = text.rindex("M02*")
    return text[:i] + commands + text[i:]


def shift_drill(text, dx, only=None):
    n = 0

    def move(m):
        nonlocal n
        n += 1
        return f"X{float(m[1]) + dx:.4f}Y" if only is None or n == only else m[0]
    return re.sub(r"X(-?[\d.]+)Y", move, text)


# ---------------------------------------------------------------- the faults: each returns [(check, words)]

FAULTS = {}


def fault(title, plan=False):
    def add(fn):
        FAULTS[fn.__name__] = (fn, title, plan)
        return fn
    return add


@fault("a missing layer", plan=True)
def missing_layer(c, f):
    c.file(".gts").unlink()
    return [("files", "missing: top solder mask")]


@fault("all holes moved 1 mm", plan=True)
def shifted_holes(c, f):
    c.sub(c.file("-pth.drl"), lambda t: shift_drill(t, 1.0))
    return [("holes", r"shifted by \(\+1\.00, .?0\.00\) mm"), ("nets", "")]


@fault("the ground areas not filled", plan=True)
def unfilled_ground(c, f):
    """The package as KiCad exports it from a board whose ground areas were never filled."""
    tmp = Path(tempfile.mkdtemp(dir=c.dir.parent))
    pcb = tmp / f.ref.pcb.name
    out, i, gone = [], 0, 0
    for m in re.finditer(r"^\t\(zone$.*?^\t\)$", f.text, re.M | re.S):
        if re.search(r'\(net(_name)? "(GND|/GND)"\)', m[0]):
            new = re.sub(r"^\t\t\(filled_polygon$.*?^\t\t\)\n", "", m[0], flags=re.M | re.S)
            gone += new != m[0]
            out += [f.text[i:m.start()], new]
            i = m.end()
    if not gone:
        raise NoRoom("no filled ground area")
    pcb.write_text("".join(out) + f.text[i:], encoding="utf-8")
    layers = f.board.copper
    subprocess.run([c.cli, "pcb", "export", "gerbers", "-l", ",".join(layers), "-o", f"{tmp}/g/", str(pcb)], check=True,
                   capture_output=True)
    for g in (tmp / "g").glob("*.g*"):
        if g.suffix != ".gbrjob":
            shutil.copy(g, c.gerbers / g.name)
    # KiCad's own DRC says whether that cuts pads off; where tracks join them all, only the copper is missing
    subprocess.run([c.cli, "pcb", "drc", "--format", "json", "-o", str(tmp / "drc.json"), str(pcb)], check=True,
                   capture_output=True)
    cut = bool(json.loads((tmp / "drc.json").read_text(encoding="utf-8"))["unconnected_items"])
    return [("fresh", r"copper layer \d: differs .* missing\)")] + cut * [("nets", r"net /?GND is open: .* cut off")]


@fault("a missing line in the parts list", plan=True)
def missing_bom_line(c, f):
    p, rows, cols = c.table("bom")
    line = next(i for i, r in enumerate(rows) if i and re.match(r"R\d", r[cols["ref"]]))
    first = re.split(r"[,\s-]", rows[line][cols["ref"]])[0]
    c.write(p, rows[:line] + rows[line + 1:])
    return [("bom", rf"\b{first} \(.*is not in the parts list")]


@fault("two positions swapped", plan=True)
def swapped_positions(c, f):
    p, rows, cols = c.table("positions")
    a, b = [r for r in rows if re.fullmatch(r"R\d+", r[cols["ref"]])][:2]
    for k in ("x", "y"):
        a[cols[k]], b[cols[k]] = b[cols[k]], a[cols[k]]
    c.write(p, rows)
    return [("positions", rf"({a[cols['ref']]} and {b[cols['ref']]}|{b[cols['ref']]} and {a[cols['ref']]}) are swapped")]


def _turn(c, ref):
    p, rows, cols = c.table("positions")
    row = next(r for r in rows if r[cols["ref"]] == ref)
    row[cols["rot"]] = f"{(float(row[cols['rot']]) + 180) % 360:g}"
    c.write(p, rows)


@fault("a diode turned round (turns accepted before)", plan=True)
def turned_diode(c, f):
    ref = next((r for r in sorted(f.ref.positions) if re.fullmatch(r"D\d+", r)), None)
    if not ref:
        raise NoRoom("no diode")
    _turn(c, ref)
    return [("turns", rf"\b{ref} \(.*changed by -?[\d.]+ degrees; the list of accepted turns says")]


@fault("one of two alike parts turned round (no list)")
def turned_twin(c, f):
    alike = defaultdict(list)
    for fp in f.board.footprints:
        p = f.parts.get(fp.ref)
        if p and fp.ref in f.ref.positions:
            alike[fp.name, fp.side, p.value, p.fields.get("LCSC", "")].append(fp.ref)
    # a diode or a chip if there are two alike, else any part
    twins = sorted((v for v in alike.values() if len(v) > 1), key=lambda v: (v[0][0] not in "DUQ", v))
    if not twins:
        raise NoRoom("no two parts alike")
    ref = twins[0][0]
    _turn(c, ref)
    c.no_list = True
    return [("turns", rf"\b{ref}\b.*the same part.*one of them is turned round")]


@fault("one track cut")
def cut_track(c, f):
    net, w, (x, y), pads = f.lonely_track()
    c.sub(c.file(".gtl"), lambda t: draw(
        t, f"%ADD990C,{w * 1.6:.3f}*%\n%LPC*%\nD990*\nX{fmt(x)}Y{fmt(y)}D03*\n%LPD*%\n"))
    a = "|".join(re.escape(p.name) for p in pads)
    return [("nets", rf"net {re.escape(net)} is open: ({a}) is cut off .* gap is 0\.\d+ mm")]


@fault("one track left hanging by a hair")
def hanging_track(c, f):
    net, w, (x, y), _ = f.lonely_track()
    c.sub(c.file(".gtl"), lambda t: draw(
        t, f"%ADD990C,{w * 1.6:.3f}*%\n%LPC*%\nD990*\nX{fmt(x)}Y{fmt(y)}D03*\n%LPD*%\n%ADD991C,0.020000*%\nD991*\nG01*\n"
           + "".join(f"X{fmt(x - dx * w)}Y{fmt(y - dy * w)}D02*\nX{fmt(x + dx * w)}Y{fmt(y + dy * w)}D01*\n"
                     for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)))))
    return [("nets", rf"net {re.escape(net)}: .*by copper thinner than 0\.04 mm")]


@fault("a short between neighbouring pads")
def short(c, f):
    a, b = f.neighbours()
    c.sub(c.file(".gtl"), lambda t: draw(
        t, f"%ADD991C,0.100000*%\nD991*\nG01*\nX{fmt(a.x)}Y{fmt(a.y)}D02*\nX{fmt(b.x)}Y{fmt(b.y)}D01*\n"))
    n = [re.escape(x) for x in sorted((a.net, b.net))]
    return [("nets", rf"nets {n[0]} and {n[1]} are shorted at .*near {a.ref}-")]


@fault("a hairline short (0.02 mm)")
def hairline(c, f):
    a, b = f.neighbours()
    c.sub(c.file(".gtl"), lambda t: draw(
        t, f"%ADD991C,0.020000*%\nD991*\nG01*\nX{fmt(a.x)}Y{fmt(a.y)}D02*\nX{fmt(b.x)}Y{fmt(b.y)}D01*\n"))
    return [("nets", "are shorted at")]


@fault("the bottom copper mirrored")
def mirrored_bottom(c, f):
    x0, _, x1, _ = f.ref.layer("Edge.Cuts").shape.bounds
    twice = round((x0 + x1) * 1e6)

    def mirror(t):
        t = re.sub(r"^X(-?\d+)", lambda m: f"X{twice - int(m[1])}", t, flags=re.M)
        t = re.sub(r"I(-?\d+)J", lambda m: f"I{-int(m[1])}J", t)
        return re.sub(r"^G0([23])\*", lambda m: f"G0{5 - int(m[1])}*", t, flags=re.M)
    c.sub(c.file(".gbl"), mirror)
    return [("nets", ""), ("fresh", f"copper layer {f.n}: differs")]


@fault("drill file read in inches")
def inch_for_mm(c, f):
    c.sub(c.file("-pth.drl"), lambda t: t.replace("\nMETRIC\n", "\nINCH\n"))
    return [("holes", "inch and mm are mixed up")]


@fault("drill file read in inches, no comment to tell")
def inch_unsaid(c, f):
    c.sub(c.file("-pth.drl"), lambda t: re.sub(r"; FORMAT=.*\n", "", t).replace("\nMETRIC\n", "\nINCH\n"))
    return [("holes", "mm")]


@fault("positions in inches")
def inch_positions(c, f):
    p, rows, cols = c.table("positions")
    for r in rows[1:]:
        for k in ("x", "y"):
            r[cols[k]] = f"{float(r[cols[k]]) / 25.4:.4f}"
    c.write(p, rows)
    return [("positions", "inch and mm are mixed up")]


@fault("an old package: a part moved 1 mm since")
def old_package(c, f):
    ref = next(r for r in sorted(f.ref.positions) if re.fullmatch(r"R\d+", r))

    def move(t):
        for m in re.finditer(r"^\t\(footprint .*?^\t\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                new = re.sub(r"^\t\t\(at ([-\d.]+)", lambda k: f"\t\t(at {float(k[1]) + 1:g}", m[0], count=1, flags=re.M)
                return t[:m.start()] + new + t[m.end():]
        return t
    c.edit_board(move)
    return [("fresh", "differs from the board"), ("positions", rf"\b{ref} is at .*1\.00 mm off"),
            ("mask", rf"\b{ref}-")]


@fault("one plated hole in the plain-hole file")
def hole_not_plated(c, f):
    pth, npth = c.file("-pth.drl"), c.file("-npth.drl")
    if pth == npth:
        pth = next(p for p in c.gerbers.glob("*-PTH.drl"))
    t = pth.read_text(encoding="utf-8")
    hits = re.findall(r"^X-?[\d.]+Y-?[\d.]+$", t, re.M)
    size = re.search(r"^T1C([\d.]+)", t, re.M)[1]
    c.sub(pth, lambda s: s.replace(hits[0] + "\n", "", 1))
    c.sub(npth, lambda s: re.sub(r"^%$", f"T77C{size}\n%", s, count=1, flags=re.M).replace("M30", f"T77\n{hits[0]}\nM30"))
    return [("holes", "is not plated, on the board it is plated")]


@fault("one hole moved 0.2 mm")
def one_hole(c, f):
    c.sub(next(c.gerbers.glob("*-PTH.drl")), lambda t: shift_drill(t, 0.2, only=1))
    return [("holes", r"no 0?\.?\d.* plated hole at .*(near|a via of net) .*0\.20 mm away")]


@fault("a drill size changed")
def drill_size(c, f):
    c.sub(next(c.gerbers.glob("*-PTH.drl")), lambda t: re.sub(r"^T1C([\d.]+)", lambda m: f"T1C{float(m[1]) + 0.1:.3f}", t, flags=re.M))
    return [("holes", r"plated hole at .*the board has a")]


@fault("the outline with a gap")
def open_outline(c, f):
    c.sub(c.file(".gm1", ".gko"), lambda t: re.sub(r"^X-?\d+Y-?\d+D01\*\n", "", t, count=1, flags=re.M))
    return [("outline", "the outline is open: it ends at")]


@fault("one pad covered by solder mask")
def covered_pad(c, f):
    a, _ = f.neighbours()

    def drop(t):
        hits = [(abs(int(m[1]) / 1e6 - a.x) + abs(int(m[2]) / 1e6 - a.y), m[0]) for m in
                re.finditer(r"^X(-?\d+)Y(-?\d+)D03\*\n", t, re.M)]
        return t.replace(min(hits)[1], "", 1)
    c.sub(c.file(".gts"), drop)
    return [("mask", rf"{re.escape(a.name)} .*solder mask covers 100%")]


@fault("one mask opening over two pads")
def bridged_mask(c, f):
    a, b = f.neighbours()
    c.sub(c.file(".gts"), lambda t: draw(
        t, f"%ADD991C,0.200000*%\nD991*\nG01*\nX{fmt(a.x)}Y{fmt(a.y)}D02*\nX{fmt(b.x)}Y{fmt(b.y)}D01*\n"))
    return [("bridges", rf"one opening on the top bares nets .*near {a.ref}-")]


@fault("one pad without paste")
def no_paste(c, f):
    a, _ = f.neighbours()

    def drop(t):
        hits = [(abs(int(m[1]) / 1e6 - a.x) + abs(int(m[2]) / 1e6 - a.y), m[0]) for m in
                re.finditer(r"^X(-?\d+)Y(-?\d+)D03\*\n", t, re.M)]
        return t.replace(min(hits)[1], "", 1)
    c.sub(c.file(".gtp"), drop)
    return [("paste", rf"{re.escape(a.name)} .*solder paste on 0%")]


@fault("top and bottom copper files swapped")
def swapped_files(c, f):
    a, b = c.file(".gtl"), c.file(".gbl")   # without the marks inside that would give it away at once
    x, y = (re.sub(rb"[^\n]*TF\.FileFunction[^\n]*\n", b"", g.read_bytes()) for g in (a, b))
    a.write_bytes(y)
    b.write_bytes(x)
    return [("nets", "")]


@fault("a missing inner layer")
def missing_inner(c, f):
    c.file(".g1").unlink()
    return [("files", r"missing: copper layer 2 \(In1\.Cu\)")]


@fault("two inner layers swapped")
def swapped_inner(c, f):
    a, b = c.file(".g1"), c.file(".g2")
    x, y = (re.sub(rb"[^\n]*TF\.FileFunction[^\n]*\n", b"", g.read_bytes()) for g in (a, b))
    a.write_bytes(y)
    b.write_bytes(x)
    return [("fresh", "copper layer 2: differs"), ("fresh", "copper layer 3: differs")]


@fault("a wrong value in the parts list")
def wrong_value(c, f):
    p, rows, cols = c.table("bom")
    row = next(r for r in rows[1:] if re.match(r"R\d", r[cols["ref"]]))
    ref = re.split(r"[,\s-]", row[cols["ref"]])[0]
    row[cols["value"]] += "k"
    c.write(p, rows)
    return [("bom", rf"\b{ref}: value .*the schematic says")]


@fault("a wrong order number")
def wrong_number(c, f):
    p, rows, cols = c.table("bom")
    row = next((r for r in rows[1:] if "part" in cols and r[cols["part"]]), None)
    if not row:
        raise NoRoom("no order numbers")
    ref = re.split(r"[,\s-]", row[cols["ref"]])[0]
    row[cols["part"]] += "9"
    c.write(p, rows)
    return [("bom", rf"\b{ref}: order number")]


@fault("a wrong order number in the second column of numbers")
def wrong_second_number(c, f):
    p, rows, cols = c.table("bom")
    row = next((r for r in rows[1:] if "part" in cols and r[cols["part"]]), None)
    if not row:
        raise NoRoom("no order numbers")
    i, ref = cols["part"], re.split(r"[,\s-]", row[cols["ref"]])[0]
    row[i] += "9"
    for r in rows:   # a right column of makers' numbers before it
        part = f.parts.get(re.split(r"[,\s-]", r[cols["ref"]])[0])
        r.insert(i, "MPN" if r is rows[0] else part.fields.get("MPN", "") if part else "")
    c.write(p, rows)
    return [("bom", rf"\b{ref}: order number")]


def _first_sheet_part(f):
    text = f.ref.sch.read_text(encoding="utf-8")
    for ref in sorted(f.ref.positions):
        if re.fullmatch(r"R\d+", ref) and f'(property "Reference" "{ref}"' in text and f.parts[ref].footprint:
            return ref
    raise NoRoom("no resistor on the first sheet")


@fault("the schematic and the parts list want another footprint than the board has")
def other_footprint(c, f):
    ref = _first_sheet_part(f)
    old, new = f.parts[ref].footprint, "Resistor_SMD:R_2512_6332Metric"

    def change(t):
        for m in re.finditer(r"^\t\(symbol\n.*?^\t\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                return t[:m.start()] + m[0].replace(old, new) + t[m.end():]
        return t
    c.edit_board(change, f.ref.sch.name)
    p, rows, cols = c.table("bom")
    row = next(r for r in rows if ref in re.split(r"[,\s]+", r[cols["ref"]]))
    rest = [x for x in re.split(r"[,\s]+", row[cols["ref"]]) if x != ref]
    mine = list(row)
    mine[cols["ref"]], mine[cols["footprint"]] = ref, new.split(":")[1]
    if rest:
        row[cols["ref"]] = ",".join(rest)
        rows.append(mine)
    else:
        rows[rows.index(row)] = mine
    for r in (row, mine):
        if "qty" in cols:
            r[cols["qty"]] = str(len(r[cols["ref"]].split(",")))
    c.write(p, rows)
    return [("bom", rf"\b{ref}: footprint .*R_2512.*the board has"),
            ("schematic", rf"\b{ref}: the schematic wants footprint .*R_2512.*the board has")]


@fault("do-not-populate on the board only: in the parts list, without a position")
def dnp_on_the_board_only(c, f):
    ref = _first_sheet_part(f)

    def mark(t):
        for m in re.finditer(r"^\t\(footprint .*?^\t\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                return t[:m.start()] + re.sub(r"\(attr ([^)]*)\)", r"(attr \1 dnp)", m[0], count=1) + t[m.end():]
        return t
    c.edit_board(mark)
    p, rows, cols = c.table("positions")
    c.write(p, [r for r in rows if r[cols["ref"]] != ref])
    return [("positions", rf"\b{ref} \(.*is not in the position file: .*the board marks it do-not-populate"),
            ("schematic", rf"\b{ref}: the schematic fits it, the board marks it do-not-populate")]


@fault("a part on the wrong side")
def wrong_side(c, f):
    p, rows, cols = c.table("positions")
    row = next(r for r in rows[1:] if r[cols["side"]].lower().startswith("t"))
    row[cols["side"]] = "Bottom"
    c.write(p, rows)
    return [("positions", rf"\b{row[cols['ref']]} is on the bottom in the position file, on the top")]


@fault("a do-not-populate part still listed")
def dnp_listed(c, f):
    ref = next(r for r in sorted(f.ref.positions) if re.fullmatch(r"R\d+", r))

    def mark(t):
        for m in re.finditer(r"^\t\(symbol\n.*?^\t\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                return t[:m.start()] + re.sub(r"\(dnp no\)", "(dnp yes)", m[0], count=1) + t[m.end():]
        return t
    try:
        c.edit_board(mark, f.ref.sch.name)
    except AssertionError:
        raise NoRoom(f"{ref} is not on the first sheet") from None
    return [("bom", rf"\b{ref} is marked do-not-populate but is in the parts list"),
            ("positions", rf"\b{ref} is marked do-not-populate but is in the position file")]


@fault("a Gerber cut off half way")
def cut_off(c, f):
    c.sub(c.file(".gbl"), lambda t: t[:len(t) // 2])
    return [("files", r"cut off: it has no end mark")]


@fault("an old zip beside new files")
def stale_zip(c, f):
    c.zip = lambda: None
    c.sub(c.file(".gto"), lambda t: draw(t, "%ADD991C,0.200000*%\nD991*\nX0Y0D03*\n"))
    return [("files", "differs between the zip and the folder")]


# ---------------------------------------------------------------- running them

def plant(name, package, facts, tmp, cli, turns=None, bottom=None):
    """Break a copy, check it; returns (result, [(check, words, caught message or None)])."""
    c = Case(Path(package), facts.ref.pcb_path.parent, tmp, cli)
    c.no_list = False
    want = FAULTS[name][0](c, facts)
    c.zip()
    r = cp.check(c.dir, c.project if c.board_changed else facts.ref, cli=cli, turns=None if c.no_list else turns,
                 bottom_turns=bottom)
    by = {k["id"]: k for k in r["checks"]}
    out = []
    for check, words in want:
        k = by[check]
        said = [m for m in k["problems"] if re.search(words, m)] if k["status"] == cp.FAILED else []
        out.append((check, words, said[0] if said else None))
    return r, out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("package")
    ap.add_argument("project")
    ap.add_argument("--only", nargs="*", help="names of faults")
    ap.add_argument("--bottom-turns", choices=("kicad", "below"), help="as for check_package.py")
    ap.add_argument("--kicad-cli", dest="cli")
    a = ap.parse_args()
    cli = cp.find_cli(a.cli)
    ref = cp.Reference(Path(a.project), cli)
    missed = 0
    try:
        good = cp.check(a.package, ref, bottom_turns=a.bottom_turns)
        bad = [p for c in good["checks"] for p in c["problems"]]
        print(f"the package itself: {good['verdict']}, {good['seconds']} s" + "".join(f"\n    {p}" for p in bad))
        facts = Facts(ref)
        for name in a.only or FAULTS:
            with tempfile.TemporaryDirectory(prefix="fault_") as tmp:
                try:
                    r, got = plant(name, a.package, facts, Path(tmp), cli, good["turns"], a.bottom_turns)
                except NoRoom as e:
                    print(f"not planted  {FAULTS[name][1]}: {e}")
                    continue
            ok = all(m for *_, m in got)
            missed += not ok
            print(f"{'caught     ' if ok else 'MISSED     '}  {FAULTS[name][1]}")
            for check, words, said in got:
                print(f"               {check}: {said or f'no failure saying {words!r}'}")
    finally:
        ref.close()
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
