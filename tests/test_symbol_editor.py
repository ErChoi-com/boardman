"""Editing a library symbol in place leaves a library KiCad reads back exactly as the tools describe
it, and an edit followed by its inverse gives back the file byte for byte.

The Symbol Editor tools splice text into .kicad_sym files: a pin written into the wrong unit, a
token KiCad silently ignores, a delete that eats the neighbour's whitespace or a renumber that
loses a pin would all leave a library that still opens but holds the wrong part. Each test below
names the mistake it can catch; KiCad's own reader (kicad-cli sym upgrade / export svg) is the
reference for what the file means.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.lib import custom_parts as CP
from kicad_mcp.lib import symbol_editor as M
from kicad_mcp.app import SYMBOL_DIR, cli

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError, PermissionError)
TYPES = sorted(M.PIN_TYPES)
SHAPES = sorted(M.PIN_SHAPES)
G = 1.27


def _lib(project, name="PART"):
    """A project library 't_lib' holding one two-pin box symbol."""
    CP.create_symbol(project["project"], name, [{"number": "1", "name": "A", "side": "left"},
                                               {"number": "2", "name": "B", "side": "right"}])
    lib = Path(project["project"]).parent / "t_lib.kicad_sym"
    assert lib.exists()
    return lib


def _gen_pin(rng, taken=()):
    num = rng.choice([str(rng.randint(3, 99)), f"A{rng.randint(1, 9)}", "EP", "~"])
    while num in taken:
        num = str(rng.randint(100, 999))
    p = {"number": num, "name": rng.choice(["~", "VCC", "~{RST}", "D+", 'Q"x', "N\\M", "IO_7"]),
         "x_mm": rng.randint(-20, 20) * G, "y_mm": rng.randint(-20, 20) * G,
         "orientation": rng.choice(["right", "left", "up", "down", 0, 90, 180, 270]),
         "type": rng.choice(TYPES), "shape": rng.choice(SHAPES), "length_mm": rng.choice([1.27, 2.54, 3.81, 5.08]),
         "hidden": rng.random() < 0.2}
    if rng.random() < 0.3:
        p["alternates"] = [{"name": f"ALT{i}", "type": rng.choice(TYPES), "shape": rng.choice(SHAPES)}
                           for i in range(rng.randint(1, 3))]
    return p


def _resave(lib: Path) -> Path:
    """KiCad's own reading of the library: kicad-cli loads it and writes it back out."""
    out = Path(tempfile.mkdtemp(prefix="kicad_resave_")) / lib.name
    cli("sym", "upgrade", "--force", "-o", str(out), str(lib))
    assert out.exists(), "kicad-cli wrote nothing: it could not read the library"
    return out


def _norm(desc: dict) -> dict:
    """What KiCad keeps of a symbol, independent of item order."""
    pins = sorted((p["unit"], p["style"], p["number"], p["name"], p["type"], p["shape"], tuple(p["at"]),
                   p["length"], p.get("hidden", False), tuple(tuple(sorted(a.items())) for a in p.get("alternates", ())))
                  for p in desc["pins"])
    gr = sorted(repr(sorted((k, v) for k, v in g.items() if k != "index")) for g in desc["graphics"])
    keep = {k: v for k, v in desc.items() if k not in ("pins", "graphics", "file")}
    return {**keep, "pins": pins, "graphics": gr}


# ----------------------------------------------------------------------------- pins
def test_add_then_delete_pin_restores_file(project):
    """Mistake caught: sym_delete_pin removing more or less than sym_add_pin wrote (a neighbour's
    newline, the unit block's closing paren), or sym_add_pin rewriting text it did not own."""
    lib = _lib(project)
    proj = project["project"]

    def gen(rng):
        return lib, (_gen_pin(rng, taken={"1", "2"}), rng.choice([0, 1]))

    def do(path, arg):
        pin, unit = arg
        M.sym_add_pin("t_lib", "PART", unit=unit, project=proj, **pin)
        return pin["number"], unit

    def undo(path, receipt):
        M.sym_delete_pin("t_lib", "PART", receipt[0], unit=receipt[1], project=proj)

    P.undoes(do, undo, gen, snapshot=lambda p: p.read_bytes(), seeds=range(30))


def test_pins_read_back_through_kicad(project, work):
    """Mistake caught: a pin token KiCad reads differently from what get_library_symbol reports
    (orientation, hidden flag, alternates, escaped names), or a file kicad-cli cannot load."""
    lib = _lib(project)
    proj = project["project"]
    n = [0]

    def f(rng_pins):
        n[0] += 1
        name = f"S{n[0]}"
        shutil.copy(lib, work / "orig.kicad_sym")
        CP.create_symbol(proj, name, [{"number": "1", "name": "A"}])
        for pin in rng_pins:
            M.sym_add_pin("t_lib", name, project=proj, **pin)
        return name

    def gen(rng):
        taken, pins = {"1"}, []
        for _ in range(rng.randint(1, 6)):
            p = _gen_pin(rng, taken)
            taken.add(p["number"])
            pins.append(p)
        return pins

    def holds(pins, name):
        ours = M.get_library_symbol(str(lib), name)
        theirs = M.get_library_symbol(str(_resave(lib)), name)
        assert _norm(ours) == _norm(theirs), f"KiCad reads it differently:\nours   {_norm(ours)}\nkicad  {_norm(theirs)}"
        got = {p["number"]: p for p in ours["pins"]}
        for pin in pins:
            g = got[M._tilde(pin["number"])]
            assert g["name"] == M._tilde(pin["name"]), f"pin {pin['number']} name {g['name']!r}, wanted {pin['name']!r}"
            assert g["at"][:2] == [round(pin["x_mm"], 4), round(pin["y_mm"], 4)], f"pin {pin['number']} at {g['at']}"
            assert g["at"][2] == M.ORIENT.get(pin["orientation"], pin["orientation"]), f"pin {pin['number']} angle"
            assert g.get("hidden", False) == pin["hidden"]
            assert len(g.get("alternates", [])) == len(pin.get("alternates", []))

    P.postcondition(f, gen, holds, seeds=range(6))


def test_edit_pin_changes_only_what_was_asked(project):
    """Mistake caught: sym_edit_pin dropping fields it was not asked to change (alternates,
    hidden, the name font), changing another pin, or ignoring a requested change."""
    lib = _lib(project)
    proj = project["project"]
    M.sym_add_pin("t_lib", "PART", "7", name="X", x_mm=-7.62, y_mm=-5.08, alternates=[{"name": "PWM", "type": "output",
                                                                                         "shape": "line"}], project=proj)
    fields = {"name": ["Y", "~{CS}"], "x_mm": [2.54, -10.16], "y_mm": [0.0, 7.62], "orientation": ["up", 180],
              "type": TYPES, "shape": SHAPES, "length_mm": [1.27, 5.08], "hidden": [True, False]}

    def gen(rng):
        return dict(rng.sample([(k, rng.choice(v)) for k, v in fields.items()], rng.randint(1, 4)))

    def f(change):
        before = M.get_library_symbol("t_lib", "PART", project=proj)
        M.sym_edit_pin("t_lib", "PART", "7", project=proj, **change)
        return before, M.get_library_symbol("t_lib", "PART", project=proj)

    def holds(change, out):
        before, after = out
        b = {p["number"]: p for p in before["pins"]}
        a = {p["number"]: p for p in after["pins"]}
        assert set(a) == set(b), f"pins {set(b)} became {set(a)}"
        for k in b:
            if k != "7":
                assert a[k] == b[k], f"pin {k} changed: {b[k]} -> {a[k]}"
        want = dict(b["7"])
        if "name" in change:
            want["name"] = change["name"]
        x, y, ang = want["at"]
        want["at"] = [change.get("x_mm", x), change.get("y_mm", y),
                      M.ORIENT.get(change.get("orientation"), change.get("orientation", ang))]
        for k, key in (("type", "type"), ("shape", "shape"), ("length_mm", "length")):
            if k in change:
                want[key] = change[k]
        if change.get("hidden") is True:
            want["hidden"] = True
        elif change.get("hidden") is False:
            want.pop("hidden", None)
        assert a["7"] == want, f"pin 7 is {a['7']}, wanted {want}"
        assert a["7"]["alternates"], "alternates were lost"

    P.postcondition(f, gen, holds, seeds=range(25))


def test_pin_ops_agree_with_a_model(project):
    """Mistake caught: add / edit / delete / renumber disagreeing with a plain dict of pins
    (a renumber that swaps wrongly, a delete that leaves a twin, a duplicate number accepted)."""
    lib = _lib(project)
    proj = project["project"]
    base = M.get_library_symbol("t_lib", "PART", project=proj)
    nums = ["1", "2", "3", "4", "5", "A1", "B2"]

    def make_real():
        CP.create_symbol(proj, "PART", [{"number": "1", "name": "A", "side": "left"},
                                        {"number": "2", "name": "B", "side": "right"}], overwrite=True)
        return lib

    def make_model():
        return {p["number"]: (p["name"], tuple(p["at"])) for p in base["pins"]}

    def real_add(_l, num, x, y):
        M.sym_add_pin("t_lib", "PART", num, name=f"N{num}", x_mm=x, y_mm=y, project=proj)

    def model_add(m, num, x, y):
        if num in m:
            raise ValueError
        m[num] = (f"N{num}", (x, y, 0.0))

    def real_del(_l, num):
        M.sym_delete_pin("t_lib", "PART", num, project=proj)

    def model_del(m, num):
        del m[num]

    def real_move(_l, num, x, y):
        M.sym_edit_pin("t_lib", "PART", num, x_mm=x, y_mm=y, project=proj)

    def model_move(m, num, x, y):
        name, at = m[num]
        m[num] = (name, (x, y, at[2]))

    def real_ren(_l, a, b):
        have = {p["number"] for p in M.get_library_symbol("t_lib", "PART", project=proj)["pins"]}
        M.sym_renumber_pins("t_lib", "PART", {a: b, b: a} if b in have else {a: b}, project=proj)

    def model_ren(m, a, b):
        if a not in m:
            raise KeyError
        if a == b:
            return
        va, vb = m.pop(a), m.pop(b, None)
        m[b] = va
        if vb is not None:
            m[a] = vb

    def agree(_l, m):
        got = {p["number"]: (p["name"], tuple(p["at"])) for p in M.get_library_symbol("t_lib", "PART", project=proj)["pins"]}
        assert got == m, f"library {got} != model {m}"

    xy = lambda r: (r.randint(-8, 8) * G, r.randint(-8, 8) * G)
    steps = [P.Step("add", lambda r: (r.choice(nums), *xy(r)), real_add, model_add),
             P.Step("delete", lambda r: (r.choice(nums),), real_del, model_del),
             P.Step("move", lambda r: (r.choice(nums), *xy(r)), real_move, model_move),
             P.Step("swap", lambda r: (r.choice(nums), r.choice(nums)), real_ren, model_ren)]
    P.stateful(make_real, make_model, steps, agree=agree, length=(1, 12), seeds=range(12))


# ----------------------------------------------------------------------------- graphics
def _gen_graphic(rng):
    kind = rng.choice(["rectangle", "polyline", "circle", "arc", "text"])
    g = {"kind": kind, "width_mm": rng.choice([0, 0.1524, 0.254]),
         "fill": rng.choice(["none", "outline", "background", "#ff8000"])}
    c = lambda: rng.randint(-10, 10) * G
    if kind == "rectangle":
        g.update(start=[c(), c()], end=[c(), c()])
    elif kind == "polyline":
        g["points"] = [[c(), c()] for _ in range(rng.randint(2, 7))]
    elif kind == "circle":
        g.update(center=[c(), c()], radius=rng.choice([1.27, 2.54, 0.635]))
    elif kind == "arc":
        a0 = rng.choice([0, 45, 90, 180, 270])
        g.update(center=[c(), c()], radius=rng.choice([1.27, 2.54, 5.08]), start_angle=a0,
                 end_angle=a0 + rng.choice([45, 90, 180, 270]))
    else:
        g = {"kind": "text", "text": rng.choice(["A", "+", "Vout", 'say "hi"', "a\\b"]), "at": [c(), c()],
             "size_mm": rng.choice([1.27, 2.54]), "rotation": rng.choice([0, 90])}
    return g


def test_add_then_delete_graphic_restores_file(project):
    """Mistake caught: sym_delete_graphic deleting by a different index than sym_add_graphic
    reported (graphics counted including pins, or per kind), or leaving stray whitespace."""
    lib = _lib(project)
    proj = project["project"]

    def do(path, g):
        return M.sym_add_graphic("t_lib", "PART", unit=0, project=proj, **g)

    def undo(path, r):
        M.sym_delete_graphic("t_lib", "PART", r["unit"], r["style"], r["index"], project=proj)

    P.undoes(do, undo, lambda rng: (lib, _gen_graphic(rng)), snapshot=lambda p: p.read_bytes(), seeds=range(30))


def test_graphics_read_back_through_kicad(project):
    """Mistake caught: a fill / stroke / arc / text written in a form KiCad reads as something else
    (an arc that comes back mirrored, a colour fill dropped), or get_library_symbol misreporting it."""
    lib = _lib(project)
    proj = project["project"]

    def f(gs):
        CP.create_symbol(proj, "PART", [{"number": "1", "name": "A"}], overwrite=True)
        for g in gs:
            M.sym_add_graphic("t_lib", "PART", unit=1, project=proj, **g)
        return M.get_library_symbol("t_lib", "PART", project=proj)

    def holds(gs, ours):
        theirs = M.get_library_symbol(str(_resave(lib)), "PART")
        assert _norm(ours) == _norm(theirs), f"KiCad reads it differently:\nours  {_norm(ours)['graphics']}\nkicad " \
                                             f"{_norm(theirs)['graphics']}"
        kinds = sorted(g["kind"] for g in ours["graphics"] if g["unit"] == 1)
        assert kinds == sorted(g["kind"] for g in gs), f"graphics {kinds} for {[g['kind'] for g in gs]}"

    P.postcondition(f, lambda rng: [_gen_graphic(rng) for _ in range(rng.randint(1, 5))], holds, seeds=range(6))


def test_edit_graphic_moves_it(project):
    """Mistake caught: sym_edit_graphic changing the wrong item, or losing the stroke/fill it
    was not asked to change."""
    _lib(project)
    proj = project["project"]
    r = M.sym_add_graphic("t_lib", "PART", "rectangle", unit=0, start=[-1.27, -1.27], end=[1.27, 1.27], fill="background",
                          project=proj)
    M.sym_edit_graphic("t_lib", "PART", r["unit"], r["style"], r["index"], start=[-2.54, -2.54], project=proj)
    g = [x for x in M.get_library_symbol("t_lib", "PART", project=proj)["graphics"]
         if x["unit"] == 0 and x["index"] == r["index"]][0]
    assert g["start"] == [-2.54, -2.54] and g["end"] == [1.27, 1.27] and g["fill"] == "background", g


# ----------------------------------------------------------------------------- units, options, derive
def test_units_and_demorgan(project):
    """Mistake caught: De Morgan on without copying the pins into body style 2 (KiCad then shows a
    pinless alternate), unit names written where KiCad does not read them, or turning a feature
    off leaving its blocks behind."""
    lib = _lib(project)
    proj = project["project"]
    r = M.sym_set_units("t_lib", "PART", count=3, names={"1": "Logic", "3": "Power"}, interchangeable=False,
                        demorgan=True, project=proj)
    assert r["units"] == 3 and r["empty_units"] == [2, 3], r  # unit 3 holds only its name so far
    assert M.get_library_symbol("t_lib", "PART", project=proj)["units"] == 3
    M.sym_add_pin("t_lib", "PART", "8", name="V", unit=3, project=proj)  # KiCad keeps units that hold items
    d = M.get_library_symbol(str(_resave(lib)), "PART")
    assert d["units"] == 3 and d["demorgan"] and d["interchangeable"] is False, d
    assert d["unit_names"] == {"1": "Logic", "3": "Power"}, d["unit_names"]
    s1 = sorted(p["number"] for p in d["pins"] if p["style"] == 1)
    s2 = sorted(p["number"] for p in d["pins"] if p["style"] == 2)
    assert s1 == s2 == ["1", "2", "8"], f"style1 {s1} style2 {s2}"
    M.sym_add_pin("t_lib", "PART", "9", name="Z", unit=2, project=proj)
    d = M.get_library_symbol("t_lib", "PART", project=proj)
    assert sorted(p["style"] for p in d["pins"] if p["number"] == "9") == [1, 2], "new pin not on both body styles"
    M.sym_set_units("t_lib", "PART", count=1, demorgan=False, interchangeable=True, project=proj)
    d = M.get_library_symbol(str(_resave(lib)), "PART")
    assert d["units"] == 1 and not d["demorgan"] and d["interchangeable"], d
    assert sorted(p["number"] for p in d["pins"]) == ["1", "2"], d["pins"]
    out = Path(tempfile.mkdtemp())
    cli("sym", "export", "svg", "-s", "PART", "-o", str(out), str(lib))
    assert list(out.glob("*.svg")), "kicad-cli exported no svg"


def test_options_read_back_through_kicad(project):
    """Mistake caught: a flag (power, in_bom, pin-name offset, hidden numbers) written in a form
    KiCad ignores, so the symbol editor shows the old setting."""
    lib = _lib(project)
    proj = project["project"]
    opts = {"pin_name_offset_mm": [0, 0.508, 1.016], "show_pin_names": [True, False], "show_pin_numbers": [True, False],
            "power": ["global", "local", "none"], "in_bom": [True, False], "on_board": [True, False],
            "exclude_from_sim": [True, False], "in_pos_files": [True, False]}

    def gen(rng):
        return dict(rng.sample([(k, rng.choice(v)) for k, v in opts.items()], rng.randint(1, len(opts))))

    def f(o):
        M.sym_set_options("t_lib", "PART", project=proj, **o)
        return M.get_library_symbol(str(_resave(lib)), "PART")

    def holds(o, d):
        for k, v in o.items():
            assert d["options"][k] == v, f"{k}: KiCad reads {d['options'][k]!r}, set {v!r}"

    P.postcondition(f, gen, holds, seeds=range(6))


def test_derive_symbol(project):
    """Mistake caught: a derived symbol KiCad cannot resolve (extends a missing parent, written
    before its parent, or carrying pins of its own), or one that loses the new value."""
    lib = _lib(project)
    proj = project["project"]
    M.sym_derive("t_lib", "PART", "PART_V2", fields={"Value": "PART_V2", "Description": "variant"}, project=proj)
    d = M.get_library_symbol(str(_resave(lib)), "PART_V2")
    assert d["extends"] == "PART" and d["properties"]["Description"] == "variant", d
    assert sorted(p["number"] for p in d["pins"]) == ["1", "2"], "derived symbol should show the parent's pins"
    try:
        M.sym_add_pin("t_lib", "PART_V2", "3", project=proj)
        raise AssertionError("adding a pin to a derived symbol must be refused")
    except ValueError:
        pass
    out = Path(tempfile.mkdtemp())
    cli("sym", "export", "svg", "-s", "PART_V2", "-o", str(out), str(lib))
    assert list(out.glob("*.svg"))


# ----------------------------------------------------------------------------- refusals
def test_stock_library_is_never_written(project):
    """Mistake caught: an edit tool writing into KiCad's installed libraries."""
    dev = SYMBOL_DIR / "Device.kicad_sym"
    before = dev.stat().st_mtime_ns
    for call in (lambda: M.sym_add_pin(str(dev), "R", "3"),
                 lambda: M.sym_set_options("Device", "R", in_bom=False, project=project["project"]),
                 lambda: M.sym_delete_pin(str(dev), "R", "1")):
        try:
            call()
            raise AssertionError("an edit of a stock library went through")
        except (PermissionError, KeyError):
            pass
    assert dev.stat().st_mtime_ns == before
    assert M.get_library_symbol("Device", "R")["pins"], "reading a stock symbol must still work"


def test_hostile_arguments(project):
    """Mistake caught: a bad argument escaping as an unexpected exception, or (checked after)
    leaving a file KiCad cannot read."""
    lib = _lib(project)
    proj = project["project"]
    bad = [lambda: M.sym_add_pin("t_lib", "PART", "", project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "5", type="bogus", project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "5", x_mm=float("nan"), project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "5", orientation=45, project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "1", project=proj),
           lambda: M.sym_add_pin("t_lib", "NOPE", "5", project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "5", unit=-1, project=proj),
           lambda: M.sym_add_pin("t_lib", "PART", "5", alternates=[{"name": "X", "type": "zz"}], project=proj),
           lambda: M.sym_edit_pin("t_lib", "PART", "99", name="x", project=proj),
           lambda: M.sym_renumber_pins("t_lib", "PART", {"1": "2"}, project=proj),
           lambda: M.sym_add_graphic("t_lib", "PART", "blob", project=proj),
           lambda: M.sym_add_graphic("t_lib", "PART", "polyline", points=[[0, 0]], project=proj),
           lambda: M.sym_add_graphic("t_lib", "PART", "circle", center=[0, 0], radius=-1, project=proj),
           lambda: M.sym_add_graphic("t_lib", "PART", "rectangle", start=[0, 0], end=[1, 1], fill="pink", project=proj),
           lambda: M.sym_delete_graphic("t_lib", "PART", 0, 1, 99, project=proj),
           lambda: M.sym_set_units("t_lib", "PART", count=0, project=proj),
           lambda: M.sym_set_units("t_lib", "PART", names={"7": "x"}, project=proj),
           lambda: M.sym_set_options("t_lib", "PART", power="maybe", project=proj),
           lambda: M.sym_derive("t_lib", "PART", "PART", project=proj),
           lambda: M.sym_derive("t_lib", "MISSING", "X2", project=proj),
           lambda: M.get_library_symbol("t_lib", "x:y", project=proj),
           lambda: M.sym_add_pin("nolib", "PART", "5", project=proj)]
    P.never_crashes(lambda rng: rng.choice(bad)(), lambda rng: rng, allowed=ALLOWED, seeds=range(60))
    _resave(lib)  # still loads
