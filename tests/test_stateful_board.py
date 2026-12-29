"""Random sequences of board edits agree, after every step, with a plain-Python model of the board.

The model is what a user expects the .kicad_pcb to hold: each footprint's library id, value,
position, rotation, side, lock and pad nets, plus the tracks, vias, zones, keep-outs and board
cut-outs. After every step the board is reloaded from disk in this process (app.forget + a fresh
pcbnew.LoadBoard) and compared with the model; the read tools (board_info, list_footprints,
list_nets, list_zones, list_net_classes) must agree with it too; a step that fails must leave the
.kicad_pcb and .kicad_pro byte-identical; and every so often DRC runs and kicad-cli (a fresh
process) loads the file. The steps call the tools exactly as the MCP server does (the registered,
cache-dropping wrappers), pcb_apply batches included, half of them made to fail part-way.

Why: each tool has its own test, but bugs live between tools: a cached board that outlives a failed
batch, an edit that quietly drops a footprint's lock, a flip that turns a part the wrong way.

The minimal tests at the end (test_bug_*) each hold one bug found this way.
"""
from __future__ import annotations

import copy
import math
import os
import subprocess
import sys
from pathlib import Path

import pcbnew

from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import app

LIBS = {
    "R": "Resistor_SMD:R_0805_2012Metric",
    "C": "Capacitor_SMD:C_0603_1608Metric",
    "Q": "Package_TO_SOT_SMD:SOT-23",
    "J": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical",
    "D": "LED_SMD:LED_0805_2012Metric",
    "R6": "Resistor_SMD:R_0603_1608Metric",
}
REFS = ["R1", "R2", "C1", "Q1", "J1", "D1", "D2", "U9"]
NETS = ["GND", "VCC", "SIG", "/bus/a", "N$1"]
_PADS: dict = {}


def tool(name):
    """The tool as the server registered it (drops the board cache when it raises)."""
    return app.mcp._tool_manager.get_tool(name).fn


def pads_of(lib: str) -> list[str]:
    if lib not in _PADS:
        fp = app.load_footprint(lib)
        _PADS[lib] = ([p.GetNumber() for p in fp.Pads()], fp.GetValue())
    return _PADS[lib][0]


def lib_value(lib: str) -> str:
    pads_of(lib)
    return _PADS[lib][1]


def norm(a: float) -> float:
    """Angle in degrees -> [0, 360), 3 decimals, so 180 == -180 and 360 == 0."""
    a = round(float(a) % 360.0, 3)
    return 0.0 if a >= 360.0 else a


def flipped(rot: float) -> float:
    """KiCad's left-right flip turns a footprint at r to 180 - r."""
    return norm(180.0 - rot)


# ============================================================================= real system
class Real:
    def __init__(self, work: Path, n: int):
        from kicad_mcp.design.project import create_project
        d = work / f"b{n}"
        p = create_project(str(d), "t")
        self.path = p["board"]
        self.pro = str(Path(self.path).with_suffix(".kicad_pro"))
        self.last = None      # what the last real call returned (the model reads counts from it)
        self.steps = 0
        self.model = None
        tool("set_board_shape")(self.path, "rect", x_mm=100, y_mm=100, width_mm=50, height_mm=40)

    def snapshot(self) -> tuple[bytes, bytes]:
        return Path(self.path).read_bytes(), Path(self.pro).read_bytes()

    def call(self, name, *a, **kw):
        """Run a tool; if it raises, the files on disk must be exactly what they were."""
        before = self.snapshot()
        try:
            self.last = tool(name)(self.path, *a, **kw)
            return "ok"
        except AssertionError:
            raise
        except Exception:
            after = self.snapshot()
            if after != before:
                raise AssertionError(f"{name}{a}{kw} failed but changed the board/project on disk")
            raise


CURRENT: list = [None]


# ============================================================================= model
class Model:
    def __init__(self, real: Real):
        self.real = real
        real.model = self
        self.fps: dict[str, dict] = {}
        self.tracks: list[dict] = []   # {"net", "layer", "width", "ends"}  (width None: net-class default)
        self.vias: list[dict] = []     # {"net", "at"}
        self.zones: list[dict] = []    # {"net", "layer", "keepout", "name"}
        self.outline = "rect"
        self.cutouts: set = set()
        self.classes: dict[str, float] = {}
        self.net_class: dict[str, str] = {}

    def fp(self, ref):
        if ref not in self.fps:
            raise KeyError(ref)
        return self.fps[ref]

    def pad(self, pad_ref):
        if "." not in pad_ref:
            raise ValueError(pad_ref)
        ref, num = pad_ref.rsplit(".", 1)
        f = self.fp(ref)
        if num not in f["nets"]:
            raise KeyError(pad_ref)
        return f, num


def new_fp(lib, value, x, y, rot, side, locked=False):
    return {"lib": lib, "value": value, "x": round(x, 4), "y": round(y, 4),
            "rot": norm(rot) if side == "top" else flipped(rot), "side": side, "locked": locked,
            "nets": {p: "" for p in pads_of(lib)}}


# ----------------------------------------------------------------------------- argument drawing
def a_ref(rng):
    return rng.choice(REFS)


def a_xy(rng):
    return round(rng.uniform(102, 148), 2), round(rng.uniform(102, 138), 2)


def a_rot(rng):
    return rng.choice([0, 90, 180, 270, 45, -30, 359.5, 720])


def a_pad(rng):
    return f"{rng.choice(REFS)}.{rng.choice(['1', '1', '2', '3'])}"


def a_lib(rng, ref):
    key = ref[0] if ref[0] in LIBS and rng.random() < 0.8 else rng.choice(list(LIBS))
    return LIBS[key]


# ----------------------------------------------------------------------------- footprint steps
def g_place(rng):
    ref = a_ref(rng)
    return (ref, a_lib(rng, ref), *a_xy(rng), a_rot(rng), rng.choice(["top", "top", "bottom"]))


def r_place(s, ref, lib, x, y, rot, side):
    return s.call("place_footprint", lib, ref, "v" + ref, x, y, rot, side)


def m_place(m, ref, lib, x, y, rot, side):
    if ref in m.fps:
        raise ValueError(ref)
    m.fps[ref] = new_fp(lib, "v" + ref, x, y, rot, side)
    return "ok"


def g_move(rng):
    rel = rng.random() < 0.3
    x, y = (round(rng.uniform(-5, 5), 2), round(rng.uniform(-5, 5), 2)) if rel else a_xy(rng)
    return a_ref(rng), x, y, rel, rng.choice([None, None, 90, 0, 135])


def r_move(s, ref, x, y, rel, rot):
    return s.call("move_footprint", ref, x, y, rel, rot)


def m_move(m, ref, x, y, rel, rot):
    f = m.fp(ref)
    if f["locked"]:
        raise PermissionError(ref)
    f["x"], f["y"] = (round(f["x"] + x, 4), round(f["y"] + y, 4)) if rel else (x, y)
    if rot is not None:
        f["rot"] = norm(rot)
    return "ok"


def g_rotate(rng):
    return a_ref(rng), rng.choice([90, -90, 45, 180, 30.5]), rng.random() < 0.3


def r_rotate(s, ref, deg, absolute):
    return s.call("rotate_footprint", ref, deg, absolute)


def m_rotate(m, ref, deg, absolute):
    f = m.fp(ref)
    if f["locked"]:
        raise PermissionError(ref)
    f["rot"] = norm(deg if absolute else f["rot"] + deg)
    return "ok"


def g_side(rng):
    return a_ref(rng), rng.choice(["top", "bottom"])


def r_side(s, ref, side):
    return s.call("set_footprint_side", ref, side)


def m_side(m, ref, side):
    f = m.fp(ref)
    if f["side"] != side:
        f["side"], f["rot"] = side, flipped(f["rot"])
    return "ok"


def g_lock(rng):
    return a_ref(rng), rng.random() < 0.5


def r_lock(s, ref, locked):
    return s.call("set_footprint_locked", ref, locked)


def m_lock(m, ref, locked):
    m.fp(ref)["locked"] = locked
    return "ok"


def g_value(rng):
    return a_ref(rng), rng.choice([None, "10k", "é µF", ""]), rng.choice([None, None, None] + REFS)


def r_value(s, ref, value, new_ref):
    return s.call("set_footprint_value", ref, value, new_ref)


def m_value(m, ref, value, new_ref):
    f = m.fp(ref)
    if new_ref is not None and new_ref != ref and new_ref in m.fps:
        raise ValueError(new_ref)
    if value is not None:
        f["value"] = value
    if new_ref is not None and new_ref != ref:
        m.fps[new_ref] = m.fps.pop(ref)
    return "ok"


def g_delete(rng):
    return (a_ref(rng),)


def r_delete(s, ref):
    return s.call("delete_footprint", ref)


def m_delete(m, ref):
    m.fp(ref)
    del m.fps[ref]
    return "ok"


def g_duplicate(rng):
    return a_ref(rng), a_ref(rng), round(rng.uniform(-6, 6), 2), round(rng.uniform(-6, 6), 2)


def r_duplicate(s, ref, new_ref, dx, dy):
    return s.call("duplicate_footprint", ref, new_ref, dx, dy)


def m_duplicate(m, ref, new_ref, dx, dy):
    if new_ref in m.fps:
        raise ValueError(new_ref)
    src = m.fp(ref)
    f = copy.deepcopy(src)
    f["x"], f["y"] = round(src["x"] + dx, 4), round(src["y"] + dy, 4)
    f["nets"] = {k: "" for k in f["nets"]}
    f["locked"] = False     # the copy is meant to be moved to its place
    m.fps[new_ref] = f
    return "ok"


def g_array(rng):
    return (rng.choice(["D", "R", "TP"]), rng.choice([1, 2, 5]), rng.choice([1, 2]), rng.choice([1, 2, 3]),
            *a_xy(rng), rng.choice([LIBS["D"], LIBS["R6"]]), rng.choice([0, 90]))


def r_array(s, prefix, start, rows, cols, x, y, lib, rot):
    return s.call("place_footprint_array", lib, prefix, start, rows, cols, x, y, 2.0, 2.5, "", rot)


def m_array(m, prefix, start, rows, cols, x, y, lib, rot):
    refs = [f"{prefix}{start + i}" for i in range(rows * cols)]
    if any(r in m.fps for r in refs):
        raise ValueError(refs)
    for i, r in enumerate(refs):
        m.fps[r] = new_fp(lib, lib_value(lib), x + (i % cols) * 2.0, y + (i // cols) * 2.5, rot, "top")
    return "ok"


def g_replace(rng):
    return a_ref(rng), rng.choice(list(LIBS.values()))


def r_replace(s, ref, lib):
    return s.call("replace_footprint", ref, lib)


def m_replace(m, ref, lib):
    f = m.fp(ref)
    old = f["nets"]
    f["lib"] = lib
    f["nets"] = {p: old.get(p, "") for p in pads_of(lib)}
    return "ok"


# ----------------------------------------------------------------------------- copper steps
def g_assign(rng):
    return rng.choice(NETS), [a_pad(rng) for _ in range(rng.randint(1, 3))]


def r_assign(s, net, pads):
    return s.call("assign_net", net, pads)


def m_assign(m, net, pads):
    found = [m.pad(p) for p in pads]  # all or nothing: a missing pad refuses the whole call
    for f, num in found:
        f["nets"][num] = net
    return "ok"


def g_track(rng):
    n = rng.randint(2, 4)
    pts = [list(a_xy(rng)) for _ in range(n)]
    return pts, rng.choice([None, 0.2, 0.25, 0.5]), rng.choice(["F.Cu", "B.Cu"]), rng.choice([None] + NETS)


def r_track(s, pts, width, layer, net):
    return s.call("add_track", pts, width, layer, net)


def _ends(a, b) -> tuple:
    return tuple(sorted((round(x, 3), round(y, 3)) for x, y in (a, b)))


def m_track(m, pts, width, layer, net):
    for a, b in zip(pts, pts[1:]):
        m.tracks.append({"net": net or "", "layer": layer, "width": width, "ends": _ends(a, b)})
    return "ok"


def g_route(rng):
    return a_pad(rng), a_pad(rng), rng.choice(["F.Cu", "B.Cu"]), rng.choice(["straight", "l_horizontal_first",
                                                                            "l_vertical_first"])


def r_route(s, a, b, layer, style):
    return s.call("route_pads", a, b, None, layer, style)


def m_route(m, a, b, layer, style):
    fa, na = m.pad(a)
    fb, nb = m.pad(b)
    name = fa["nets"][na] or fb["nets"][nb] or f"Net-({a.replace('.', '-Pad')})"
    fa["nets"][na] = fb["nets"][nb] = name
    for t in m.real.last:  # one or two segments, depending on where the pads are
        m.tracks.append({"net": name, "layer": layer, "width": None, "ends": _ends(t["start"], t["end"])})
    return "ok"


def g_via(rng):
    return (*a_xy(rng), rng.choice([None] + NETS))


def r_via(s, x, y, net):
    return s.call("add_via", x, y, net)


def m_via(m, x, y, net):
    m.vias.append({"net": net or "", "at": (round(x, 3), round(y, 3)), "free": bool(net)})
    return "ok"


def g_zone(rng):
    x, y = a_xy(rng)
    return rng.choice(NETS), rng.choice(["F.Cu", "B.Cu"]), [[x - 3, y - 3], [x + 3, y - 3], [x + 3, y + 3]], \
        rng.random() < 0.08


def r_zone(s, net, layer, poly, fill):
    return s.call("add_zone", net, layer, poly, 0.3, 0.25, 0, fill)


def m_zone(m, net, layer, poly, fill):
    m.zones.append({"net": net, "layer": layer, "keepout": False, "name": ""})
    return "ok"


def g_keepout(rng):
    x, y = a_xy(rng)
    return [x, y, x + 4, y + 3], rng.choice(["", "ant", "hole"])


def r_keepout(s, rect, name):
    return s.call("add_keepout", None, rect, None, True, True, False, True, False, name)


def m_keepout(m, rect, name):
    m.zones.append({"net": "", "layer": "F.Cu", "keepout": True, "name": name})
    return "ok"


def known(m, net):
    """A net nothing on the board carries is refused, not answered with 'none changed'."""
    if net is not None and net not in {n for f in m.fps.values() for n in f["nets"].values()} | {
            i["net"] for i in (*m.tracks, *m.vias, *m.zones)}:
        raise ValueError(f"no net {net}")


def g_del_zones(rng):
    return rng.choice([None] + NETS), rng.random() < 0.4, rng.choice([None, None, "ant"])


def r_del_zones(s, net, keepouts, name):
    return s.call("delete_zones", net, None, keepouts, name)


def m_del_zones(m, net, keepouts, name):
    known(m, net)
    m.zones = [z for z in m.zones if not (z["keepout"] == keepouts and (net is None or z["net"] == net)
                                          and (name is None or z["name"] == name))]
    return "ok"


def g_del_tracks(rng):
    return rng.choice([None] + NETS), rng.choice([None, "F.Cu", "B.Cu"]), rng.random() < 0.6


def r_del_tracks(s, net, layer, vias):
    return s.call("delete_tracks", net, layer, vias)


def m_del_tracks(m, net, layer, vias):
    known(m, net)
    m.tracks = [t for t in m.tracks if not ((net is None or t["net"] == net) and (layer is None or t["layer"] == layer))]
    if vias:
        m.vias = [v for v in m.vias if not (net is None or v["net"] == net)]
    return "ok"


def g_modify(rng):
    return rng.choice([None] + NETS), rng.choice([0.3, 0.6]), rng.choice([None, None, "B.Cu", "F.Cu"])


def r_modify(s, net, width, new_layer):
    return s.call("modify_tracks", net, None, width, new_layer)


def m_modify(m, net, width, new_layer):
    known(m, net)
    for t in m.tracks:
        if net is None or t["net"] == net:
            t["width"] = width
            if new_layer:
                t["layer"] = new_layer
    return "ok"


def g_fill(rng):
    return ()


def r_fill(s):
    return s.call("fill_zones")


def m_fill(m):
    return "ok"


def g_netclass(rng):
    return rng.choice(["Power", "Sig"]), rng.choice([0.3, 0.4, 0.8]), rng.sample(NETS, rng.randint(0, 2))


def r_netclass(s, name, width, nets):
    return s.call("set_net_class", name, width, None, None, None, None, None, nets)


def m_netclass(m, name, width, nets):
    m.classes[name] = width
    for n in nets:
        m.net_class[n] = name
    return "ok"


# ----------------------------------------------------------------------------- outline steps
CUT_SLOTS = {"a": (110, 110), "b": (120, 110), "c": (130, 110), "d": (113, 125), "e": (130, 128),
             "edge": (148, 118)}


def g_shape(rng):
    return (rng.choice(["rect", "circle"]),)


def r_shape(s, shape):
    if shape == "rect":
        return s.call("set_board_shape", "rect", x_mm=100, y_mm=100, width_mm=50, height_mm=40)
    return s.call("set_board_shape", "circle", x_mm=125, y_mm=120, radius_mm=25)


def m_shape(m, shape):
    m.outline, m.cutouts = shape, set()
    return "ok"


def g_cutout(rng):
    return (rng.choice(list(CUT_SLOTS)),)


def r_cutout(s, slot):
    x, y = CUT_SLOTS[slot]
    return s.call("add_board_cutout", "rect", x_mm=x, y_mm=y, width_mm=3, height_mm=3)


def m_cutout(m, slot):
    if slot == "edge" or slot in m.cutouts:
        raise ValueError(slot)
    m.cutouts.add(slot)
    return "ok"


# ----------------------------------------------------------------------------- pcb_apply
_BATCHABLE = [("move", g_move, m_move, lambda a: {"ref": a[0], "x_mm": a[1], "y_mm": a[2], "relative": a[3],
                                                     "rotation_deg": a[4]}),
              ("place", g_place, m_place, lambda a: {"ref": a[0], "footprint": a[1], "value": "v" + a[0], "x_mm": a[2],
                                                      "y_mm": a[3], "rotation_deg": a[4], "side": a[5]}),
              ("delete", g_delete, m_delete, lambda a: {"ref": a[0]}),
              ("via", g_via, m_via, lambda a: {"x_mm": a[0], "y_mm": a[1], "net": a[2]}),
              ("track", g_track, m_track, lambda a: {"points_mm": a[0], "width_mm": a[1], "layer": a[2], "net": a[3]}),
              ("assign_net", g_assign, m_assign, lambda a: {"net": a[0], "pads": a[1]}),
              ("set_footprint_side", g_side, m_side, lambda a: {"ref": a[0], "side": a[1]}),
              ("set_footprint_locked", g_lock, m_lock, lambda a: {"ref": a[0], "locked": a[1]}),
              ("keepout", g_keepout, m_keepout, lambda a: {"rect_mm": a[0], "name": a[1]}),
              ("delete_zones", g_del_zones, m_del_zones, lambda a: {"net": a[0], "keepouts": a[1], "name": a[2]})]


def g_batch(rng):
    ops = []
    for _ in range(rng.randint(1, 5)):
        name, gen, _, _ = rng.choice(_BATCHABLE)
        ops.append((name, gen(rng)))
    if rng.random() < 0.5:  # a batch that must fail part-way and roll back
        ops.insert(rng.randint(0, len(ops)), ("move", ("ZZ9", 110, 110, False, None)))
    return (ops,)


def r_batch(s, ops):
    spec = {n: to for n, _, _, to in _BATCHABLE}
    return s.call("pcb_apply", [{"op": n, **spec[n](a)} for n, a in ops])


def m_batch(m, ops):
    spec = {n: mf for n, _, mf, _ in _BATCHABLE}
    trial = copy.deepcopy({k: v for k, v in vars(m).items() if k != "real"})
    try:
        for n, a in ops:
            spec[n](m, *a)
    except Exception:
        for k, v in trial.items():
            setattr(m, k, v)
        raise RuntimeError("batch refused") from None
    return "ok"


STEPS = [
    P.Step("place", g_place, r_place, m_place),
    P.Step("place", g_place, r_place, m_place),
    P.Step("move", g_move, r_move, m_move),
    P.Step("move", g_move, r_move, m_move),
    P.Step("rotate", g_rotate, r_rotate, m_rotate),
    P.Step("side", g_side, r_side, m_side),
    P.Step("lock", g_lock, r_lock, m_lock),
    P.Step("value", g_value, r_value, m_value),
    P.Step("delete", g_delete, r_delete, m_delete),
    P.Step("duplicate", g_duplicate, r_duplicate, m_duplicate),
    P.Step("array", g_array, r_array, m_array),
    P.Step("replace", g_replace, r_replace, m_replace),
    P.Step("assign_net", g_assign, r_assign, m_assign),
    P.Step("assign_net", g_assign, r_assign, m_assign),
    P.Step("add_track", g_track, r_track, m_track),
    P.Step("route_pads", g_route, r_route, m_route),
    P.Step("route_pads", g_route, r_route, m_route),
    P.Step("add_via", g_via, r_via, m_via),
    P.Step("add_zone", g_zone, r_zone, m_zone),
    P.Step("add_keepout", g_keepout, r_keepout, m_keepout),
    P.Step("delete_zones", g_del_zones, r_del_zones, m_del_zones),
    P.Step("delete_tracks", g_del_tracks, r_del_tracks, m_del_tracks),
    P.Step("modify_tracks", g_modify, r_modify, m_modify),
    P.Step("fill_zones", g_fill, r_fill, m_fill),
    P.Step("set_net_class", g_netclass, r_netclass, m_netclass),
    P.Step("set_board_shape", g_shape, r_shape, m_shape),
    P.Step("add_board_cutout", g_cutout, r_cutout, m_cutout),
    P.Step("add_board_cutout", g_cutout, r_cutout, m_cutout),
    P.Step("pcb_apply", g_batch, r_batch, m_batch),
    P.Step("pcb_apply", g_batch, r_batch, m_batch),
    P.Step("pcb_apply", g_batch, r_batch, m_batch),
]


# ============================================================================= the oracle
def disk_state(path: str) -> dict:
    """The board as a fresh load from disk sees it."""
    app.forget()
    b = pcbnew.LoadBoard(path)
    assert b is not None, "the saved board no longer loads"
    fps = {}
    for f in b.GetFootprints():
        ref = f.GetReference()
        assert ref not in fps, f"two footprints named {ref} on disk"
        pos = f.GetPosition()
        fps[ref] = {"lib": f.GetFPIDAsString(), "value": f.GetValue(), "x": app.mm(pos.x), "y": app.mm(pos.y),
                    "rot": norm(f.GetOrientationDegrees()), "side": "bottom" if f.IsFlipped() else "top",
                    "locked": f.IsLocked(), "nets": {p.GetNumber(): p.GetNetname() for p in f.Pads()}}
    tracks = [t for t in b.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)]
    vias = [t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA)]
    ps = pcbnew.SHAPE_POLY_SET()
    closed = b.GetBoardPolygonOutlines(ps, False) and ps.OutlineCount() > 0
    holes = sum(ps.HoleCount(i) for i in range(ps.OutlineCount())) if closed else None
    return {"fps": fps,
            "tracks": [((b.GetLayerName(t.GetLayer()), _ends(_mm(t.GetStart()), _mm(t.GetEnd()))), t.GetNetname(),
                        round(app.mm(t.GetWidth()), 4), t) for t in tracks],
            "vias": [(_mm(v.GetPosition()), v.GetNetname(), None, v) for v in vias],
            "board": b,
            "zones": sorted((z.GetNetname(), z.GetIsRuleArea(), z.GetZoneName()) for z in b.Zones()),
            "closed": bool(closed), "holes": holes}


def _close(a, b, tol=2e-3):
    return abs(a - b) <= tol


def _mm(p) -> tuple:
    return round(app.mm(p.x), 3), round(app.mm(p.y), 3)


def _touching(item, board) -> list:
    """The tracks, vias and pads whose copper is one piece with this item's, by their shapes on each layer."""
    rest = [*board.GetTracks(), *(p for f in board.GetFootprints() for p in f.Pads())]
    layers = [pcbnew.F_Cu, pcbnew.B_Cu]
    todo, seen = [item], []
    while todo:
        x = todo.pop()
        seen.append(x)
        near = [r for r in rest if any(x.IsOnLayer(l) and r.IsOnLayer(l) and x.GetEffectiveShape(l).Collide(
            r.GetEffectiveShape(l), 0) for l in layers)]
        rest = [r for r in rest if not any(r is n for n in near)]
        todo += near
    return seen


def _agree_copper(d, m: Model):
    """Saving, KiCad gives a track, or a via that was given no net, the net of copper it touches (random copper often
    does, and is then one piece). The model takes that net over, but only from an item it touches: from then on it is
    that net's copper, also once the item it had it from is gone."""
    for kind, have in (("track", m.tracks), ("via", m.vias)):
        disk = sorted(d[kind + "s"], key=lambda t: t[:2])
        model = sorted(have, key=lambda t: ((t["layer"], t["ends"]) if kind == "track" else t["at"], t["net"]))
        where = [(t["layer"], t["ends"]) if kind == "track" else t["at"] for t in model]
        assert [t[0] for t in disk] == where, f"{kind}s on disk {[t[0] for t in disk]}, model {where}"
        taken = []
        for (at, net, width, item), want in zip(disk, model):
            if want.get("width") is not None:
                assert _close(width, want["width"], 1e-4), f"{kind} {at} is {width} mm wide, model {want['width']}"
            if net == want["net"]:
                continue
            assert not want.get("free"), f"{kind} {at} given net {want['net']!r} is on {net!r}"
            taken.append((want, net))
            mates = _touching(item, d["board"])
            spots = {_ends(_mm(t.GetStart()), _mm(t.GetEnd())) if t.Type() == pcbnew.PCB_TRACE_T else _mm(t.GetPosition())
                     for t in mates if t.Type() != pcbnew.PCB_PAD_T}
            nets = {p.GetNetname() for p in mates if p.Type() == pcbnew.PCB_PAD_T} | \
                   {t["net"] for t in m.tracks if t["ends"] in spots} | \
                   {v["net"] for v in m.vias if v["at"] in spots}
            assert net and net in nets, f"{kind} {at} is on {net!r}, model {want['net']!r}; the copper it touches: {nets}"
        for want, net in taken:
            want["net"] = net


def agree(real: Real, m: Model):
    real.steps += 1
    d = disk_state(real.path)
    # footprints
    assert set(d["fps"]) == set(m.fps), f"footprints on disk {sorted(d['fps'])}, model {sorted(m.fps)}"
    for ref, want in m.fps.items():
        got = d["fps"][ref]
        for k in ("lib", "value", "side", "locked", "nets"):
            assert got[k] == want[k], f"{ref}.{k}: disk {got[k]!r}, model {want[k]!r}"
        assert _close(got["x"], want["x"]) and _close(got["y"], want["y"]), \
            f"{ref} at ({got['x']}, {got['y']}), model ({want['x']}, {want['y']})"
        assert _close(got["rot"], want["rot"]) or _close(abs(got["rot"] - want["rot"]), 360), \
            f"{ref} rotation {got['rot']}, model {want['rot']}"
    # copper: every track and via where the model has it, as wide as asked, on its net or one it touches
    _agree_copper(d, m)
    want_z = sorted((z["net"] if not z["keepout"] else "", z["keepout"], z["name"]) for z in m.zones)
    assert d["zones"] == want_z, f"zones {d['zones']}, model {want_z}"
    # outline
    assert d["closed"], "the board outline is no longer closed"
    assert d["holes"] == len(m.cutouts), f"{d['holes']} cut-outs on disk, model {sorted(m.cutouts)}"
    # the read tools agree with the model (through the board cache, as a client sees them)
    info = tool("board_info")(real.path)
    assert (info["footprints"], info["tracks"], info["vias"], info["zones"]) == \
        (len(m.fps), len(m.tracks), len(m.vias), len(m.zones)), f"board_info {info}"
    lf = {f["ref"]: f for f in tool("list_footprints")(real.path)}
    assert set(lf) == set(m.fps), f"list_footprints {sorted(lf)}"
    for ref, f in lf.items():
        assert f["side"] == m.fps[ref]["side"] and f["locked"] == m.fps[ref]["locked"], f"list_footprints {f}"
    want_nets: dict = {}
    for ref, f in m.fps.items():
        for num, net in f["nets"].items():
            if net:
                want_nets.setdefault(net, []).append(f"{ref}.{num}")
    got_nets = {n["net"]: n["pads"] for n in tool("list_nets")(real.path)}
    assert got_nets == {k: sorted(v) for k, v in want_nets.items()}, f"list_nets {got_nets}, model {want_nets}"
    zl = tool("list_zones")(real.path)
    assert sum(z["kind"] == "keepout" for z in zl) == sum(z["keepout"] for z in m.zones), f"list_zones {zl}"
    if m.classes:
        nc = tool("list_net_classes")(real.path)
        by = {c["name"]: c for c in nc["classes"]}
        for name, w in m.classes.items():
            assert name in by and _close(by[name]["track_width_mm"], w, 1e-4), f"net class {name}: {by.get(name)}"
        board_nets = {n for t in m.tracks + m.vias for n in [t["net"]]} | set(want_nets) | \
                     {z["net"] for z in m.zones if not z["keepout"]}
        for net, cls in m.net_class.items():
            if net in board_nets:
                assert net in by[cls]["nets"], f"net {net!r} should be in class {cls}: {nc}"
    # now and then: DRC runs and a fresh kicad-cli process loads the file
    if real.steps % 15 == 0:
        from kicad_mcp.checks.cli_tools import run_drc
        run_drc(real.path, max_items=5)
        svg = Path(real.path).with_suffix(".svg")
        app.cli("pcb", "export", "svg", "--layers", "F.Cu,Edge.Cuts", "--mode-single", "-o", str(svg), real.path)
        assert svg.exists() and svg.stat().st_size > 0, "kicad-cli exported no SVG"


def test_board_tools_agree_with_model(work):
    """After any sequence of board edits the file on disk, and every read tool, match the model."""
    n = [0]

    def make_real():
        n[0] += 1
        CURRENT[0] = Real(work, n[0])
        return CURRENT[0]

    def make_model():
        return Model(CURRENT[0])

    P.stateful(make_real, make_model, STEPS, length=(30, 50), agree=agree, seeds=range(12))


# ============================================================================= bugs found (minimal, failing)
def _board(work, name="m"):
    from kicad_mcp.design.project import create_project
    p = create_project(str(work / name), "t")
    b = p["board"]
    tool("set_board_outline")(b, 100, 100, 50, 40)
    tool("place_footprint")(b, LIBS["R"], "R1", "1k", 110, 110)
    tool("place_footprint")(b, LIBS["R"], "R2", "1k", 120, 110)
    return b


def _loads(b) -> bool:
    app.forget()
    return pcbnew.LoadBoard(b) is not None


def _hangs(code: str, timeout: float = 20) -> bool:
    """Run code in a child process; True if it is still running after `timeout` (then kill its tree)."""
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL)
    try:
        p.wait(timeout=timeout)
        return False
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        p.wait()
        return True


def test_bug_track_on_non_copper_layer_is_refused(work):
    """add_track / route_pads must refuse a non-copper layer instead of handing BOARD.Add a track on it.
    In the server BOARD::Add then fails a wx assert ('Cannot place Track on non-copper layer') that
    opens a 'wxWidgets Debug Alert' dialog and blocks the process forever. Here BOARD.Add is wrapped
    so the test sees the call instead of hanging."""
    b = _board(work)
    orig = pcbnew.BOARD.Add
    hit = []

    def add(self, item, *a, **kw):
        if isinstance(item, pcbnew.PCB_TRACK) and not pcbnew.IsCopperLayer(item.GetLayer()):
            hit.append(item.GetLayerName())
            raise RuntimeError("BOARD::Add would assert here")
        return orig(self, item, *a, **kw)

    pcbnew.BOARD.Add = add
    try:
        for call in (lambda: tool("add_track")(b, [[105, 105], [110, 105]], 0.2, "F.SilkS"),
                     lambda: tool("route_pads")(b, "R1.1", "R2.1", None, "Edge.Cuts"),
                     lambda: tool("pcb_apply")(b, [{"op": "track", "points_mm": [[1, 1], [2, 2]], "layer": "B.Fab"}])):
            try:
                call()
            except Exception:
                pass
    finally:
        pcbnew.BOARD.Add = orig
    assert not hit, f"tracks reached BOARD.Add on non-copper layers {hit} (wx assert -> server hangs)"


def test_bug_modify_tracks_moves_tracks_off_copper(work):
    """modify_tracks(new_layer=...) must refuse a non-copper layer; it moves tracks onto F.SilkS."""
    b = _board(work)
    tool("add_track")(b, [[105, 105], [110, 105]], 0.2, "F.Cu", "A")
    try:
        tool("modify_tracks")(b, None, None, None, "F.SilkS")
    except Exception:
        pass
    app.forget()
    layers = [t.GetLayerName() for t in pcbnew.LoadBoard(b).GetTracks()]
    assert all(pcbnew.IsCopperLayer(pcbnew.LoadBoard(b).GetLayerID(l)) for l in layers), f"track layers {layers}"


def test_bug_huge_rotation_hangs_server(work):
    """rotate_footprint / move_footprint / place_footprint with a huge but valid-JSON angle (1e20) or
    inf never return: pcbnew's angle normalisation loops forever (360 is below the float's ulp), so
    the MCP server stops answering. They must refuse non-finite / absurd angles (or reduce them with
    math.fmod first)."""
    pre = (f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r}); import kicad_mcp; "
           "from kicad_mcp import app; from kicad_mcp.pcb import board as bd; "
           "from kicad_mcp.design import project; import tempfile; "
           "b = project.create_project(tempfile.mkdtemp(), 't')['board']; "
           "bd.place_footprint(b, 'Resistor_SMD:R_0805_2012Metric', 'R1', '1k', 110, 110); ")
    hung = [c for c in ("bd.rotate_footprint(b, 'R1', 1e20)",
                        "bd.move_footprint(b, 'R1', 110, 110, False, float('inf'))")
            if _hangs(pre + "\ntry:\n    " + c + "\nexcept Exception:\n    pass", timeout=25)]
    assert not hung, f"these calls never return: {hung}"


def test_bug_nan_rotation_corrupts_board(work):
    """rotate_footprint(degrees=nan) (also move_footprint / place_footprint rotation_deg=nan) is
    accepted and saved; afterwards pcbnew.LoadBoard returns None: the board is unreadable."""
    b = _board(work)
    try:
        tool("rotate_footprint")(b, "R1", float("nan"))
    except Exception:
        pass
    assert _loads(b), "board no longer loads after rotate_footprint(nan)"


def test_bug_relative_offsets_skip_range_check(work):
    """move_footprint(relative=True) and duplicate_footprint(dx_mm, dy_mm) only range-check the offset,
    not the resulting position, so a part lands past the +-2000 mm limit (and wraps around at
    +-2147 mm) instead of the move being refused."""
    b = _board(work)
    for call in (lambda: tool("move_footprint")(b, "R1", 1999, 0, True),
                 lambda: tool("move_footprint")(b, "R1", 1999, 0, True),
                 lambda: tool("duplicate_footprint")(b, "R2", "R9", 1999, 0)):
        try:
            call()
        except Exception:
            pass
    app.forget()
    xs = {f.GetReference(): app.mm(f.GetPosition().x) for f in pcbnew.LoadBoard(b).GetFootprints()}
    assert all(abs(x) <= app.MAX_MM for x in xs.values()), f"positions past the limit: {xs}"


def test_bug_negative_and_degenerate_copper_accepted(work):
    """add_track(width_mm=-0.3) writes a track of width -0.3 mm; add_zone with 0 or 2 corners writes
    a zone with no area (add_keepout refuses < 3 corners; add_zone should too)."""
    b = _board(work)
    bad = []
    for name, call in (("negative width", lambda: tool("add_track")(b, [[105, 105], [110, 105]], -0.3)),
                       ("modify negative width", lambda: tool("modify_tracks")(b, None, None, -0.5)),
                       ("zone 0 corners", lambda: tool("add_zone")(b, "GND", "F.Cu", [], fill=False)),
                       ("zone 2 corners", lambda: tool("add_zone")(b, "GND", "F.Cu", [[101, 101], [110, 110]],
                                                                   fill=False))):
        try:
            call()
            bad.append(name)
        except Exception:
            pass
    assert not bad, f"accepted: {bad}"


def test_bug_replace_footprint_keeps_bottom_rotation_and_lock(work):
    """replace_footprint promises to keep position, rotation and side; on a bottom-side part the
    rotation changes (150 -> 30: it sets the old, already-flipped angle and then flips again), and a
    locked part comes back unlocked."""
    b = _board(work)
    tool("place_footprint")(b, LIBS["R"], "R5", "1k", 130, 120, 30, "bottom")
    tool("set_footprint_locked")(b, "R2", True)
    before = {f["ref"]: f for f in tool("list_footprints")(b)}
    a = tool("replace_footprint")(b, "R5", LIBS["R6"])
    c = tool("replace_footprint")(b, "R2", LIBS["R6"])
    assert norm(a["rotation_deg"]) == norm(before["R5"]["rotation_deg"]), \
        f"R5 rotation {before['R5']['rotation_deg']} -> {a['rotation_deg']}"
    assert c["locked"], "R2 was locked before replace_footprint, unlocked after"


def test_bug_rename_to_existing_reference(work):
    """set_footprint_value(new_ref=...) renames onto a reference that already exists (two R2s);
    place_footprint and duplicate_footprint refuse a used reference, this must too."""
    b = _board(work)
    try:
        tool("set_footprint_value")(b, "R1", None, "R2")
    except Exception:
        pass
    refs = [f["ref"] for f in tool("list_footprints")(b)]
    assert len(refs) == len(set(refs)), f"duplicate references {refs}"


def test_bug_lock_is_honoured_by_every_move(work):
    """move_footprint refuses to move a locked part (PermissionError), but rotate_footprint,
    move_footprints, arrange_grid, align_footprints and pcb_apply 'rotate' move it anyway."""
    b = _board(work)
    tool("set_footprint_locked")(b, "R1", True)
    moved = []
    for name, call in (("rotate_footprint", lambda: tool("rotate_footprint")(b, "R1", 90)),
                       ("move_footprints", lambda: tool("move_footprints")(b, [{"ref": "R1", "x_mm": 130, "y_mm": 130}])),
                       ("arrange_grid", lambda: tool("arrange_grid")(b, ["R1"], 140, 130, 2, 2, 1)),
                       ("pcb_apply rotate", lambda: tool("pcb_apply")(b, [{"op": "rotate", "ref": "R1", "degrees": 45}]))):
        before = {f["ref"]: (f["x_mm"], f["y_mm"], f["rotation_deg"]) for f in tool("list_footprints")(b)}["R1"]
        try:
            call()
        except Exception:
            pass
        after = {f["ref"]: (f["x_mm"], f["y_mm"], f["rotation_deg"]) for f in tool("list_footprints")(b)}["R1"]
        if after != before:
            moved.append(name)
    assert not moved, f"a locked footprint was moved by {moved}"


def test_bug_place_footprint_side_validated(work):
    """place_footprint(side='Bottom') silently puts the part on top; set_footprint_side refuses
    anything but 'top'/'bottom', place_footprint should too."""
    b = _board(work)
    try:
        r = tool("place_footprint")(b, LIBS["R"], "R7", "1k", 130, 125, 0, "Bottom")
    except ValueError:
        return
    assert r["side"] == "bottom", f"side='Bottom' gave {r['side']!r} without an error"
