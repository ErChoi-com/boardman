p='tests/outside/check_package.py'; s=open(p).read()
def r(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a); s=s.replace(a,b)
def between(a,b,new):
    global s
    assert s.count(a)==1,a
    i=s.index(a); j=s.index(b,i); s=s[:i]+new+s[j:]
# ---- board reader
r('''    ref: str
    pin: str
    x: float           # Gerber coordinates (y up)
    y: float
    kind: str          # smd, thru_hole, np_thru_hole, connect
    layers: tuple
    fp: int
''','''    ref: str
    pin: str
    x: float           # Gerber coordinates (y up); of a pad with a hole, the hole
    y: float
    kind: str          # smd, thru_hole, np_thru_hole, connect
    layers: tuple
    fp: int
    cx: float          # the middle of its copper, which can lie beside the hole
    cy: float
    net: str
''')
r('''    value: str
    dnp: bool


class Board:''','''    fields: dict
    x: float           # Gerber coordinates
    y: float
    rot: float         # degrees


class Board:''')
r('''                                             attrs, ties, drawn, props.get("Value", ""), "dnp" in attrs))
''','''                                             attrs, ties, drawn, props, fx, -fy, math.degrees(rot)))
''')
r('''                px, py = float(a[1]), float(a[2])
''','''                px, py = float(a[1]), float(a[2])
                hx, hy = fx + px * math.cos(rot) + py * math.sin(rot), fy - px * math.sin(rot) + py * math.cos(rot)
                off = _kid(_kid(p, "drill") or [], "offset")   # turned by the pad's own angle, which holds the part's
                ox, oy = (float(off[1]), float(off[2])) if off else (0.0, 0.0)
                pa = math.radians(float(a[3])) if len(a) > 3 and re.match(r"^-?[\\d.]+$", str(a[3])) else 0.0
''')
r('''                                          fx + px * math.cos(rot) + py * math.sin(rot),
                                          -(fy - px * math.sin(rot) + py * math.cos(rot)),
                                          p[2], tuple((_kid(p, "layers") or [])[1:]), i))
''','''                                          hx, -hy, p[2], tuple((_kid(p, "layers") or [])[1:]), i,
                                          hx + ox * math.cos(pa) + oy * math.sin(pa),
                                          -(hy - ox * math.sin(pa) + oy * math.cos(pa)), self._net(p)))
        self.vias = [(float(v[1]), -float(v[2]), self._net(n)) for n in _kids(root, "via") for v in (_kid(n, "at"),)]

    @staticmethod
    def _net(node):
        net = _kid(node, "net") or [""]
        return net[-1] if len(net) > 1 else ""
''')
# ---- schematic part
r('''    no_bom: bool
    no_board: bool
''','''    no_bom: bool
    no_board: bool
    no_pos: bool
''')
r('''"exclude_from_bom" in flags, "exclude_from_board" in flags)''','''"exclude_from_bom" in flags, "exclude_from_board" in flags,
                    "exclude_from_pos_files" in flags)''')
r('''            for p in self.board.pads:
                spots.add(p.x, p.y, (p.ref[:6].strip().upper(), p.pin[:4].strip().upper()), p)
            for q in pts:
                pad = None if q.ref == "VIA" else spots.get(q.x, q.y, (q.ref.upper(), q.pin.upper()))
                if pad:
                    q.ref, q.pin = pad.ref, pad.pin
            self._full_names(pts)
            return pts
''','''            for p in self.board.pads:
                spots.add(p.x, p.y, (p.ref[:6].strip().upper(), p.pin[:4].strip().upper()), p)
            for x, y, net in self.board.vias:
                spots.add(x, y, "VIA", net)
            full = {}
            for i, q in enumerate(pts):
                if q.ref == "VIA":
                    full[i] = spots.get(q.x, q.y, "VIA")
                    continue
                pad = spots.get(q.x, q.y, (q.ref.upper(), q.pin.upper()))
                if pad:
                    q.ref, q.pin, full[i] = pad.ref, pad.pin, pad.net
            self._full_names(pts, full)
            return pts
''')
between('    def _full_names(self, pts):','    @property\n    def stats','''    def _full_names(self, pts, full):
        """IPC-D-356 writes net names in capitals, so two nets may share a name there. The board file has the full
        name of every pad and via, found by place (full: {number of the point: name}). One it does not have takes the
        full name its capitals stand for; when they stand for two nets the point is left out, and that is said."""
        means = defaultdict(set)
        for i, q in enumerate(pts):
            if q.net != "N/C" and full.get(i):
                means[q.net].add(full[i])
        self.unclear = set()
        for i, q in enumerate(pts):
            if q.net == "N/C":
                continue
            names = {full[i]} if full.get(i) else means.get(q.net, set())
            if len(names) == 1:
                q.net = next(iter(names))
            elif names:
                self.unclear.add(q.net)

''')
r('''            c.skip(f"vias of nets whose names differ only in capitals: {some(self.ref.unclear)}")''',
  '''            c.skip(f"pads or vias of nets whose names differ only in capitals: {some(self.ref.unclear)}")''')
r('''            self._pidx = Spots()
            for side in "FB":
                for r, pin, _, x, y, s in self.ref.pad_shapes(side):
                    self._pidx.add(x, y, (r, pin, side), s)
''','''            # the net list and the board place a pad by its hole, a Gerber by the middle of its copper
            self._pidx, at = Spots(), Spots()
            for p in self.ref.board.pads:
                at.add(p.cx, p.cy, (p.ref, p.pin), p)
            for side in "FB":
                for r, pin, _, x, y, s in self.ref.pad_shapes(side):
                    p = at.get(x, y, (r, pin))
                    self._pidx.add(p.x if p else x, p.y if p else y, (r, pin, side), s)
''')
# ---- schematic against board
r('''("schematic", "Board nets are the schematic's", self.board_nets)''','''("schematic", "Board nets and parts are the schematic's", self.board_nets)''')
r('''        for side in "FB":
            for r, pin, net, *_ in self.ref.pad_shapes(side):
                have.setdefault((r, pin), net)
        for p in self.ref.points:   # pads KiCad draws as areas carry no name in the Gerber
            if p.ref != "VIA":
                have.setdefault((p.ref, p.pin), "" if p.net == "N/C" else p.net)
        parts, _ = self.ref.schematic
''','''        for p in self.ref.board.pads:
            if p.kind != "np_thru_hole":
                have.setdefault((p.ref, p.pin), p.net)
        parts, _ = self.ref.schematic
''')
r('''        c.fail_many(bad)
        c.notes.append(f"{len(want)} pins compared")
''','''        c.fail_many(bad)
        c.fail_many(self._parts_differ(c, parts), "more parts that differ")
        c.notes.append(f"{len(want)} pins compared")

    def _parts_differ(self, c, parts):
        """What the schematic and the board say differently about a part. The parts list follows one and the soldering
        the other, so a package can agree with either and still be wrong."""
        bad, libs = [], []
        if self.ref.variant:
            c.skip(f"values and do-not-populate marks: the board file is not read for the variant {self.ref.variant}")
        for f in self.ref.board.footprints:
            p = parts.get(f.ref)
            if p is None or p.no_board:
                continue
            a, b = p.footprint, f.name
            if a and a.split(":")[-1] != b.split(":")[-1]:
                bad.append(f"{p.ref}: the schematic wants footprint {a}, the board has {b}")
            elif a and a != b:
                libs.append(p.ref)
            if self.ref.variant:
                continue
            value = f.fields.get("Value", "")
            if value != p.value and "${" not in value + p.value:
                bad.append(f"{p.ref}: value {p.value!r} in the schematic, {value!r} on the board")
            if p.dnp != ("dnp" in f.attrs):
                bad.append(f"{p.ref}: the schematic {'marks it do-not-populate, the board fits it' if p.dnp else 'fits it, the board marks it do-not-populate'}")
            mine = {_plain(k): v.strip() for k, v in f.fields.items()}
            for k, v in p.fields.items():
                got = mine.get(_plain(k), "")
                if order_kind(k) and v and got and v != got and "${" not in v + got:
                    bad.append(f"{p.ref}: {k} {v} in the schematic, {got} on the board")
        if libs:
            c.notes.append(f"the same footprint name from another library: {some(libs)}")
        return bad

    def _numbers(self, ref):
        """Order numbers of a part, in the schematic or on the board: {field: number}."""
        try:
            p = self.ref.schematic[0].get(ref)
        except Unreadable:
            p = None
        f = next((f for f in self.ref.board.footprints if f.ref == ref), None)
        both = {**(f.fields if f else {}), **(p.fields if p else {})}
        return {k: v.strip() for k, v in both.items() if v.strip() and order_kind(k)}

    def _only_copper(self, ref):
        """Nothing to solder on: at most one pin (mounting hole, test point), or no pad with a plated hole or paste
        (solder jumper, net tie, fiducial). One with an order number is a part all the same."""
        pads = [p for p in self.ref.board.pads if p.ref == ref]
        if not pads or self._numbers(ref):
            return False
        return len({p.pin for p in pads} - {""}) < 2 or not any(
            p.kind == "thru_hole" or p.on("F.Paste") or p.on("B.Paste") for p in pads)
''')
# ---- package: position files
r('''        self.bom = self.positions = None
''','''        self.bom, self.positions = None, []
''')
between('        for want, given in (("bom", bom)','    @staticmethod\n    def _names(z)','''        if bom:
            self.bom = (Path(bom).name, table(Path(bom).read_bytes()))
        given = [positions] if isinstance(positions, (str, Path)) else list(positions or ())
        for f in given:
            self._add_positions(Path(f).name, table(Path(f).read_bytes()))
        for name, data in tables:
            rows = table(data)
            cols = columns(rows)
            if {"ref", "x", "y"} <= cols.keys():
                if not given:
                    self._add_positions(name, rows)
            elif "ref" in cols and not bom:
                if self.bom is None:
                    self.bom = (name, rows)
                elif self.bom[1] != rows:
                    self.problems.append(f"two different parts lists: {self.bom[0]} and {name}")

    def _add_positions(self, name, rows):
        """Several files are one list when each covers another side of the board, as KiCad writes them on request."""
        for old, had in self.positions:
            if had == rows:
                return
            both = self._sides(had) & self._sides(rows)
            if both:
                self.problems.append(f"two different position files for the {' and '.join(sorted(both))}: {old} and {name}")
                return
        self.positions.append((name, rows))

    @staticmethod
    def _sides(rows):
        """The sides a position file covers; a file that does not say may cover both."""
        i = columns(rows).get("side", (None,))[0]
        if i is None:
            return {"top", "bottom"}
        return {side_of(r[i]) if i < len(r) else "" for r in rows[1:]}

''')
r('''def columns(rows):
    """{kind: (column number, header)} of a table's first line."""
    out = {}
    for i, h in enumerate(rows[0] if rows else ()):
        for kind, rx in COLUMNS.items():
            if kind not in out and re.fullmatch(rx, h.strip().lower().replace("_", " ")):
                out[kind] = (i, h)
                break
    return out
''','''def _plain(name):
    return re.sub(r"\\s+", " ", name.strip().lower().replace("_", " "))


def all_columns(rows):
    """{kind: [(column number, header)]}: every column of each kind, since a second one can say something else."""
    out = defaultdict(list)
    for i, h in enumerate(rows[0] if rows else ()):
        for kind, rx in COLUMNS.items():
            if re.fullmatch(rx, _plain(h)):
                out[kind].append((i, h))
                break
    return out


def columns(rows):
    """{kind: (column number, header)}: the first column of each kind."""
    return {k: v[0] for k, v in all_columns(rows).items()}


def order_kind(name):
    """Whose number a column or field of this name holds: 'fab' (LCSC, JLC), 'maker', 'other', or None for no number."""
    n = _plain(name)
    if not re.fullmatch(COLUMNS["part"], n):
        return None
    return "fab" if re.match(r"lcsc|jlc", n) else "maker" if re.match(r"mpn|manufacturer|mfr", n) else "other"


# a header that may hold order numbers in words this checker does not know
MAYBE_NUMBER = re.compile(r"\\b(p/?n|sku|part|order|stock|mpn|mfr|mfg|lcsc|jlc\\w*|mouser|digi-?key|farnell|newark|arrow|tme|rs)\\b")


def side_of(cell):
    return {"t": "top", "f": "top", "b": "bottom"}.get(cell.strip().lower()[:1], cell.strip())
''')
# ---- BOM
r('''        cell = lambda r, k: r[cols[k][0]] if k in cols and cols[k][0] < len(r) else ""  # noqa: E731
        seen, bad, other = Counter(), [], []
''','''        every = all_columns(rows)
        at = lambda r, i: r[i] if i < len(r) else ""  # noqa: E731
        cells = lambda r, k: [at(r, i) for i, _ in every.get(k, ())]  # noqa: E731
        cell = lambda r, k: next(iter(cells(r, k)), "")  # noqa: E731
        numbers = every.get("part", []) + self._more_numbers(c, name, rows, parts)
        on_board = {f.ref: f for f in self.ref.board.footprints}
        seen, bad, other = Counter(), [], []
''')
r('''            if cell(r, "dnp") and cell(r, "dnp").lower() not in ("0", "no", "false"):
''','''            if any(set(self._refs(x)) != set(refs) for x in cells(r, "ref")):
                bad.append(f"{some(refs)}: another column of references names other parts: {', '.join(cells(r, 'ref')[1:])}")
            if any(x and x.lower() not in ("0", "no", "false") for x in cells(r, "dnp")):
''')
r('''            if "qty" in cols and cell(r, "qty") != str(len(refs)):
                bad.append(f"{some(refs)}: quantity {cell(r, 'qty')!r}, {len(refs)} parts named")
''','''            bad += [f"{some(refs)}: quantity {q!r}, {len(refs)} parts named" for q in cells(r, "qty") if q != str(len(refs))]
''')
between('''                if "value" in cols and cell(r, "value") != p.value:''','''        fitted = [p for p in parts''','''                bad += [f"{ref}: value {v!r}, the schematic says {p.value!r}" for v in cells(r, "value") if v != p.value]
                for fp in cells(r, "footprint"):
                    if fp not in (p.footprint, p.footprint.split(":")[-1]):
                        bad.append(f"{ref}: footprint {fp!r}, the schematic says {p.footprint!r}")
                    if ref in on_board and fp.split(":")[-1] != on_board[ref].name.split(":")[-1]:
                        bad.append(f"{ref}: footprint {fp!r}, the board has {on_board[ref].name!r}")
                told = [self._number_wrong(c, p, h, at(r, i)) for i, h in numbers]
                bad += [t for t in told if t]
                have = self._order_numbers(p)
                if numbers and have and not any(told) and not any(at(r, i) for i, _ in numbers):
                    k, v = next(iter(have.items()))
                    other.append(f"{ref} ({k} {v})")
''')
r('''        gone, bare_copper, board_off = [], [], []
        on_board = {f.ref: f for f in self.ref.board.footprints}
        pins = defaultdict(set)
        for q in self.ref.board.pads:
            pins[q.ref].add(q.pin)
''','''        gone, bare_copper, board_off = [], [], []
''')
r('''            if p.ref in on_board and len(pins[p.ref] - {""}) < 2:   # a mounting hole or test point
''','''            if self._only_copper(p.ref):
''')
r('''f"not listed, with one pin or none (mounting holes, test points): {some(bare_copper)}"''','''f"not listed, only copper or a hole and no order number (mounting holes, test points, solder jumpers): "
                           f"{some(bare_copper, 12)}"''')
r('''        if "part" not in cols:
''','''        if not numbers:
''')
r('''not self._order_numbers(p, cols["part"][1])]''','''not self._order_numbers(p)]''')
r('''                c.notes.append(f"no {cols['part'][1]}, only another number in the schematic: {some(other)}")''',
  '''                c.notes.append(f"no {' or '.join(h for _, h in numbers)}, only another number in the schematic: {some(other)}")''')
between('''    @staticmethod
    def _same_kind(a, b):''','''    def _placed(self):''','''    def _more_numbers(self, c, name, rows, parts):
        """Columns that may hold order numbers under names this checker does not know: compared when the schematic has a
        field of that name, else said."""
        out, fields = [], {_plain(k) for p in parts.values() for k in p.fields}
        for i, h in enumerate(rows[0]):
            if any(re.fullmatch(rx, _plain(h)) for rx in COLUMNS.values()) or not MAYBE_NUMBER.search(_plain(h)):
                continue
            if _plain(h) in fields:
                out.append((i, h))
            elif any(i < len(r) and r[i] for r in rows[1:]):
                c.skip(f"column {h!r} of {name}: it may hold order numbers, but the schematic has no field of that name")
        return out

    def _number_wrong(self, c, p, header, num):
        """What is wrong with one cell of one order-number column, or None. It is held to the schematic's field of that
        name, else to its fields of that kind, else to any number the schematic has."""
        kind, have = order_kind(header), self._order_numbers(p)
        want = {k: v for k, v in p.fields.items() if v and _plain(k) == _plain(header)} or \\
               {k: v for k, v in have.items() if order_kind(k) == kind}
        if not num:
            return f"{p.ref}: nothing under {header}, the schematic has {' '.join(next(iter(want.items())))}" if want else None
        if num not in (want or have).values():
            return f"{p.ref}: order number {num} under {header}, the schematic says {some((want or have).values()) or 'none'}"
        if len(set(want.values())) > 1:
            c.skip(f"{p.ref}: the schematic itself gives different numbers for {header}: "
                   + some(f"{k} {v}" for k, v in want.items()))
        return None

    @staticmethod
    def _order_numbers(p):
        return {k: v for k, v in p.fields.items() if v and order_kind(k)}

''')
# ---- positions
between('        name, rows = self.pkg.positions\n','    def _centres(self):','''        out, twice, broken = {}, [], []
        for name, rows in self.pkg.positions:
            cols = all_columns(rows)
            lack = [k for k in ("ref", "x", "y", "side", "rot") if k not in cols]
            if lack:
                raise Unreadable(f"{name} has no column for {some(lack)}")
            for r in rows[1:]:
                try:
                    v = {k: [r[i] for i, _ in cols[k]] for k in ("ref", "x", "y", "side", "rot")}
                    for k in ("x", "y", "rot"):
                        v[k] = [float(re.sub(r"\\s*(mm|deg)$", "", t)) for t in v[k]]
                except (IndexError, ValueError):
                    broken.append(",".join(r))
                    continue
                v["side"] = [side_of(t) for t in v["side"]]
                clash = [k for k in v if len(set(v[k])) > 1]
                if clash:
                    broken.append(f"{v['ref'][0]}: two columns disagree about its {some(clash)}: {','.join(r)}")
                ref, x, y, side, rot = (v[k][0] for k in ("ref", "x", "y", "side", "rot"))
                if not ref:
                    broken.append(f"a part with no reference at {x:g}, {y:g}")
                    continue
                if ref in out:
                    twice.append(ref)
                out[ref] = (x, y, side, rot)
        return " and ".join(n for n, _ in self.pkg.positions), out, twice, broken

''')
r('''f"{name}: a line that names no part or no place: {b}"''','''f"{name}: a line that does not give one part and one place: {b}"''')
r('''        """Each part's middle: the middle of the box round its copper pads (some fabs want that, not the origin)."""
        box_ = {}
        for side in "FB":
            for r, _, _, x, y, s in self.ref.pad_shapes(side):
                b = s.bounds
                o = box_.get(r, (1e9, 1e9, -1e9, -1e9))
                box_[r] = (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
''','''        """Each part's middle: the middle of the box round its copper pads (some fabs want that, not the origin).
        The box is drawn with the part turned straight, and also along the board for a part at an odd angle."""
        shapes, out = defaultdict(list), {}
        for side in "FB":
            for r, *_, s in self.ref.pad_shapes(side):
                shapes[r].append(s)
        placed = {f.ref: f for f in self.ref.board.footprints}
        for r, ss in shapes.items():
            f, whole = placed.get(r), unary_union(ss)
            for turn in {0.0, f.rot % 90 if f else 0.0}:
                b = affinity.rotate(whole, -turn, origin=(0, 0)).bounds
                m = affinity.rotate(Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), turn, origin=(0, 0))
                out.setdefault(r, []).append((m.x, m.y))
''')
r('''        out = {r: [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)] for r, b in box_.items()}
''','')
between('        held = [f.ref for f in','        both = [r for r in got if r in want]','''        self._unplaced(c, parts, [r for r in parts if r not in got and r not in want])
''')
r('''    def part_turns(self, c):''','''    def _unplaced(self, c, parts, refs):
        """Parts the schematic fits that neither the package nor KiCad's own position export places: each must have a
        reason the schematic and the board agree on."""
        on_board, bad, agreed, copper = {f.ref: f for f in self.ref.board.footprints}, [], [], []
        for r in refs:
            p, f = parts[r], on_board.get(r)
            if p.dnp or p.no_bom or p.no_board or r.startswith("#"):
                continue
            if self._only_copper(r):
                copper.append(r)
            elif p.no_pos and f and "dnp" not in f.attrs:
                agreed.append(r)
            else:
                why = "it is not on the board" if not f else "the board marks it do-not-populate" if "dnp" in f.attrs else \\
                    "the board leaves it out of position files" if "exclude_from_pos_files" in f.attrs else \\
                    "KiCad does not place it"
                bad.append(f"{r} ({p.value}) is not in the position file: the schematic fits it, but {why}")
        c.fail_many(bad, "more parts without a position")
        if agreed:
            c.notes.append(f"fitted, but left out of position files by the schematic too, so to be soldered by hand: {some(agreed, 12)}")
        if copper:
            c.notes.append(f"no position, only copper or a hole: {some(copper, 12)}")

    def part_turns(self, c):''')
between('''        # fabs differ on how to give turns on the bottom''','''        c.notes.append(f"{sum(not t for t in turn.values())} parts turned''','''        # fabs differ on how to give turns on the bottom: as KiCad does, or as seen from below (180 - KiCad's). The file
        # does not say which, and a part turned round reads as right in the wrong one: so a person says it
        kicad = {r: _turn(got[r][3] - float(want[r]["Rot"])) for r in both}
        below = {r: _turn(got[r][3] - 180 + float(want[r]["Rot"])) if got[r][2] == "bottom" else kicad[r] for r in both}
        turn = below if self.bottom == "below" else kicad
        unsure = set() if self.bottom else {r for r in both if kicad[r] != below[r]}
        wrong = self._turned_wrong(turn, name_of, got)
        if unsure:   # only what is wrong in both readings is wrong
            too = {r for refs, _ in self._turned_wrong(below, name_of, got) for r in refs}
            wrong = [(refs, m) for refs, m in wrong if not refs & unsure or refs & too]
        c.fail_many([m for _, m in wrong], "more turned parts")
        failed = {r for refs, _ in wrong for r in refs}
        listed, groups = self.turns or {}, defaultdict(list)
        for r in both:
            if turn[r] and r not in failed | unsure and r not in listed and name_of.get(r) not in listed:
                groups[name_of.get(r, "?"), turn[r]].append(r)
        for (fp, t), refs in sorted(groups.items()):
            others = sorted(q for q in both if name_of.get(q) == name_of.get(refs[0]) and turn[q] != t and q not in unsure)
            c.skip(f"{some(refs)} ({fp}): changed by {t:g} degrees from the board; "
                   "compare pin 1 with the datasheet and the fab's picture of the part"
                   + (f" ({some(others, 3)}, other parts with this footprint, are changed otherwise)" if others else ""))
        if unsure:
            n = [sum(not d[r] for r in both if got[r][2] == "bottom") for d in (kicad, below)]
            c.skip(f"{some(sorted(unsure))} on the bottom: the file does not say how it gives turns there. Read as KiCad's, "
                   f"{n[0]} of {sum(got[r][2] == 'bottom' for r in both)} parts are unchanged; read as seen from below "
                   f"(180 - KiCad's), {n[1]}. Say which the fab uses with --bottom-turns kicad or below")
        elif self.bottom == "below":
            c.notes.append("turns on the bottom are read as seen from below (180 - KiCad's), as told")
        turn = {r: t for r, t in turn.items() if r not in unsure}
        same = defaultdict(set)
        for r, t in turn.items():
            same[name_of.get(r)].add(t)
        self.seen_turns = {name_of[r] if name_of.get(r) and len(same[name_of[r]]) == 1 else r: t for r, t in turn.items()}
''')
r('''        both = sorted(got.keys() & want.keys())
        # fabs''','''        both = sorted(got.keys() & want.keys())
        # fabs''')
r('''def _turn(d):
''','''    def _turned_wrong(self, turn, name_of, got):
        """[(parts, what is wrong)]: against the accepted list, and between copies of one part on one side. Other
        parts with the same footprint may have another zero angle at the fab, so they are not held to each other."""
        out, listed, groups = [], self.turns or {}, defaultdict(lambda: defaultdict(list))
        for r, t in turn.items():
            told = next((listed[k] for k in (r, name_of.get(r)) if k in listed), None)
            if told is not None:
                if abs((t - told + 180) % 360 - 180) > 0.05:
                    out.append(({r}, f"{r} ({name_of[r]}) is changed by {t:g} degrees; the list of accepted turns says {told:g}"))
            f = next((f for f in self.ref.board.footprints if f.ref == r), None)
            numbers = tuple(sorted(set(self._numbers(r).values())))
            groups[name_of.get(r, "?"), got[r][2], numbers or (f.fields.get("Value", "") if f else "")][t].append(r)
        for (fp, *_), by in sorted(groups.items(), key=str):
            common = max(by, key=lambda t: len(by[t]))
            for t, refs in by.items():
                if t == common or all(r in listed or fp in listed for r in refs + by[common]):
                    continue
                out.append((set(refs), f"{some(refs)} ({fp}) changed by {t:g} degrees, but {some(by[common])}, the same part, "
                                       f"by {common:g}: one of them is turned round"))
        return out


def _turn(d):
''')
# ---- options
r('''def __init__(self, package: Package, ref: Reference, fab="jlcpcb", turns=None):
        self.pkg, self.ref, self.fab, self.turns = package, ref, fab, turns
''','''def __init__(self, package: Package, ref: Reference, fab="jlcpcb", turns=None, bottom=None):
        self.pkg, self.ref, self.fab, self.turns, self.bottom = package, ref, fab, turns, bottom
''')
r('''turns=None, fab="jlcpcb", variant=None):''','''turns=None, fab="jlcpcb", variant=None,
          bottom_turns=None):''')
r('''    t = time.monotonic()
    pkg = Package(''','''    if bottom_turns not in (None, "kicad", "below"):
        raise ValueError(f"bottom_turns must be 'kicad' or 'below', not {bottom_turns!r}")
    t = time.monotonic()
    pkg = Package(''')
r('ck = Checker(pkg, ref, fab, turns)','ck = Checker(pkg, ref, fab, turns, bottom_turns)')
r('''    ap.add_argument("--positions", help="position file, when it is not beside the Gerbers")
''','''    ap.add_argument("--positions", action="append", help="position file, when it is not beside the Gerbers; twice for one "
                                                          "file per side")
''')
r('''    ap.add_argument("--fab",''','''    ap.add_argument("--bottom-turns", choices=("kicad", "below"), help="how the position file gives turns on the bottom: as "
                    "KiCad does, or as seen from below (180 - KiCad's); without it they are not checked")
    ap.add_argument("--fab",''')
r('''                  variant=a.variant)''','''                  variant=a.variant, bottom_turns=a.bottom_turns)''')
open(p,'w').write(s)
