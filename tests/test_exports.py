"""Every kicad-cli 10 output that kicad_mcp.output.exports offers is a real, readable file that says what the
design says: 3D files parse and their geometry is the board (bounding box = outline, height = stack
thickness), fabrication files name every component, net and pad, schematic plots have one page per
sheet, netlists and BOMs hold every reference, upgraded files still load, and exporting twice gives
the same content apart from timestamps. Hostile options are refused with an error, never a crash,
and never by overwriting a design file.

Why: the old cli_tools.export only checked that kicad-cli exited 0, and kicad-cli exits 0 for a
missing jobset, an unknown footprint name or an unparsable jobset; it also wrote a position file
over the .kicad_pcb when given the board as output (see the report).

The design (two sheets, five parts, routed) is built once per run and copied into each test, since
building and routing it takes ~15 s. Exports are slow: few seeds.
"""
from __future__ import annotations

import atexit
import csv
import gzip
import itertools
import json
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.output import exports
from kicad_mcp.app import KICAD_CLI, KICAD_SHARE, forget, load, mm

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError)
_DESIGN: dict = {}


# ----------------------------------------------------------------------------- the design
def _build(d: Path) -> None:
    from kicad_mcp.pcb.board import move_footprint, set_board_outline
    from kicad_mcp.pcb.guided_route import route_board
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.schematic import add_symbol, label_pin
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = create_project(str(d), "demo")
    set_board_outline(p["board"], 100, 100, 40, 30)
    s = p["schematic"]
    r0805, c0805 = "Resistor_SMD:R_0805_2012Metric", "Capacitor_SMD:C_0805_2012Metric"
    add_symbol(s, "Device:R", 50, 50, value="10k", ref="R1", footprint=r0805)
    add_symbol(s, "Device:R", 70, 50, value="4k7", ref="R2", footprint=r0805)
    add_symbol(s, "Device:C", 90, 50, value="100n", ref="C1", footprint=c0805)
    add_symbol(s, "Device:R", 110, 50, value="10k", ref="R4", footprint=r0805)
    add_symbol(s, "Connector_Generic:Conn_01x02", 130, 50, value="PWR", ref="J1",
               footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
    for pin, net in [("R1.1", "VIN"), ("R1.2", "MID"), ("R2.1", "MID"), ("R2.2", "GND"), ("C1.1", "MID"),
                     ("C1.2", "GND"), ("R4.1", "VIN"), ("R4.2", "GND"), ("J1.1", "VIN"), ("J1.2", "GND")]:
        label_pin(s, pin, net)
    add_sheet(s, "sub")
    sub = str(d / "sub.kicad_sch")
    add_symbol(sub, "Device:R", 50, 50, value="1k", ref="R3", footprint=r0805)
    label_pin(sub, "R3.1", "A")
    label_pin(sub, "R3.2", "B")
    sync_pcb_from_schematic(s)
    for i, r in enumerate(["R1", "R2", "C1", "R4", "R3"]):
        move_footprint(p["board"], r, 106 + i * 6, 110)
    move_footprint(p["board"], "J1", 110, 122)
    route_board(p["board"])
    forget()


def _design(work: Path) -> dict:
    """A copy of the shared design in this test's scratch folder."""
    if "dir" not in _DESIGN:
        d = Path(tempfile.mkdtemp(prefix="kicad_exports_design_")) / "demo"
        atexit.register(shutil.rmtree, d.parent, True)
        _build(d)
        _DESIGN["dir"] = d
    dst = work / "demo"
    shutil.copytree(_DESIGN["dir"], dst)
    forget()
    return {"dir": dst, "board": str(dst / "demo.kicad_pcb"), "schematic": str(dst / "demo.kicad_sch"),
            "sub": str(dst / "sub.kicad_sch"), "project": str(dst / "demo.kicad_pro")}


def _facts(board_path: str) -> dict:
    forget(board_path)
    b = load(board_path)
    poly = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(poly, False)
    bb = poly.BBox()  # the outline itself, without the Edge.Cuts line width
    pads = []
    for fp in b.GetFootprints():
        for p in fp.Pads():
            pads.append((fp.GetReference(), p.GetNumber(), p.GetNetname(), p.GetAttribute()))
    stack = b.GetDesignSettings().GetStackupDescriptor()
    diel = 0.0
    try:
        for it in stack.GetList():
            if it.GetType() == pcbnew.BS_ITEM_TYPE_DIELECTRIC:
                diel += mm(it.GetThickness())
    except Exception:  # noqa: BLE001
        diel = 0.0
    return {"x0": mm(bb.GetLeft()), "y0": mm(bb.GetTop()), "w": mm(bb.GetWidth()), "h": mm(bb.GetHeight()),
            "thickness": mm(b.GetDesignSettings().GetBoardThickness()), "dielectric": diel,
            "refs": sorted(fp.GetReference() for fp in b.GetFootprints()), "pads": pads,
            "fps": {fp.GetReference(): fp for fp in b.GetFootprints()},
            "nets": sorted({n for *_, n, _a in pads if n})}


def _sources(d: dict) -> dict:
    return {f.name: f.read_bytes() for f in Path(d["dir"]).iterdir()
            if f.is_file() and f.suffix in (".kicad_pcb", ".kicad_sch", ".kicad_pro")}


# ----------------------------------------------------------------------------- format readers
def _stl(path: Path):
    data = path.read_bytes()
    pts = []
    if data[:5] == b"solid" and b"facet" in data[:400]:
        txt = data.decode("ascii", "replace")
        tri = txt.count("facet normal")
        pts = [tuple(map(float, m)) for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", txt)]
    else:
        tri = struct.unpack("<I", data[80:84])[0]
        assert len(data) == 84 + 50 * tri, "binary STL length does not match its triangle count"
        for i in range(tri):
            off = 84 + 50 * i + 12
            v = struct.unpack("<9f", data[off:off + 36])
            pts += [v[0:3], v[3:6], v[6:9]]
    return tri, pts


def _bbox(pts):
    xs, ys, zs = zip(*pts)
    return (min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs))


def _glb(path: Path):
    d = path.read_bytes()
    magic, ver, length = struct.unpack("<4sII", d[:12])
    assert magic == b"glTF" and ver == 2, f"not a glTF 2 binary: {d[:12]!r}"
    assert length == len(d), f"GLB header length {length} != file size {len(d)}"
    clen, ctype = struct.unpack("<I4s", d[12:20])
    assert ctype == b"JSON"
    return json.loads(d[20:20 + clen])


def _glb_bbox(j):
    mins, maxs = [], []
    pos = {p["attributes"]["POSITION"] for m in j.get("meshes", []) for p in m["primitives"]
           if "POSITION" in p.get("attributes", {})}
    for i in pos:
        a = j["accessors"][i]
        mins.append(a["min"])
        maxs.append(a["max"])
    lo = [min(m[k] for m in mins) for k in range(3)]
    hi = [max(m[k] for m in maxs) for k in range(3)]
    return lo, hi


def _ply(path: Path):
    data = path.read_bytes()
    head, _, body = data.partition(b"end_header\n")
    h = head.decode()
    assert h.startswith("ply"), h[:20]
    nv = int(re.search(r"element vertex (\d+)", h).group(1))
    nf = int(re.search(r"element face (\d+)", h).group(1))
    pts = []
    if "format ascii" in h:
        lines = body.decode().split("\n")
        pts = [tuple(map(float, ln.split()[:3])) for ln in lines[:nv]]
    return nv, nf, pts


def _step_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


def _pdf_pages(path: Path) -> int:
    data = path.read_bytes()
    assert data[:5] == b"%PDF-", data[:10]
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def _norm(text: str) -> str:
    """Remove what legitimately changes between two exports: timestamps and temp names."""
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?", "<ts>", text)
    text = re.sub(r"D:\d{4}[:\d]*[+\-Z']*[\d']*", "<ts>", text)
    text = re.sub(r"\d{8}\.\d{6}", "<ts>", text)
    text = re.sub(r"%%CreationDate:.*", "<ts>", text)
    text = re.sub(r"/Title \([^)]*\.tmp\)", "<tmp>", text)
    return text


def _pdf_text(data: bytes) -> str:
    """A PDF with its packed streams unpacked, so that _norm reaches what is in them and never touches packed
    bytes, and a difference can be read. A stream that doesn't unpack stays as it is."""
    def unpack(m):
        try:
            return b"stream\n" + zlib.decompress(m[1]) + b"\nendstream"
        except zlib.error:
            return m[0]
    data = re.sub(rb"stream\r?\n(.*?)\r?\nendstream", unpack, data, flags=re.S)
    return data.decode("latin-1")


def _gencad(text: str) -> str:
    """GenCAD lists each footprint once, with the value of whichever of its parts comes first in KiCad's memory
    (export_gencad_writer.cpp, createDevicesSection, says so), so a board with two values on one footprint can
    differ from run to run. Seen on Windows, and on Linux when malloc gives out addresses in random order. Any value a part of that device has is as good; another one stays, and shows."""
    text = text.replace("\r\n", "\n")
    values: dict = {}
    for dev, val in re.findall(r'^COMPONENT .*\nDEVICE "DEV_(.*)"\n(?:(?!COMPONENT |\$).*\n)*?SHEET "RefDes: .*?, Value: (.*)"$', text, re.M):
        values.setdefault(dev, set()).add(val)
    return re.sub(r'^DEVICE "DEV_(.*)"\nPART "(.*)"$',
                  lambda m: f'DEVICE "DEV_{m[1]}"\nPART <one of its parts>' if m[2] in values.get(m[1], ()) else m[0], text, flags=re.M)


def _ipc2581(text: str):
    """What an IPC-2581 file says, without the order of its elements or the numbers in the names of shapes, lines and
    padstacks (RECT_2, PADSTACK_3): KiCad sorts the pads of a net by the address of their footprint
    (pcb_io_ipc2581.cpp), and numbers follow from that. A numbered name is replaced by what it stands for; the
    points of an outline and the layers of a stackup keep their order."""
    root = ET.fromstring(text.replace("<ts>", "ts").encode())     # _norm took the times out
    named = {}
    for e in root.iter():
        name = e.get("id") if "Entry" in e.tag else e.get("name") if e.tag.endswith("}PadStackDef") else None
        if name and re.search(r"_\d+$", name):
            assert name not in named, f"{name} defined twice"
            named[name] = e
    seen: dict = {}

    def stands_for(name):
        if name not in seen:
            seen[name] = say(named[name], own=name)
        return seen[name]

    def say(e, own=None):
        attrs = [[k, "" if v == own else stands_for(v) if v in named else v] for k, v in sorted(e.attrib.items())]
        kids = [say(c) for c in e]
        if not re.search(r"\}(Poly\w*|Outline|Cutout|Stackup\w*)$", e.tag):
            kids.sort(key=json.dumps)
        return [e.tag.split("}")[-1], attrs, (e.text or "").strip(), kids]
    return json.dumps(say(root), indent=0)      # a line each, so that a difference can be read


def _odb(files: dict) -> dict:
    """What an ODB++ archive says, {file: content}, without the order of the features of a layer or their numbers:
    KiCad sorts pads by the address of their footprint (odb_entity.cpp). A feature's symbol and text are written out, and
    eda/data names features by what they are. What is drawn dark and what is cleared after it keep their order."""
    out, features = dict(files), {}
    for name, text in files.items():
        if not name.endswith("/features"):
            continue
        table = dict(re.findall(r"^([$&]\d+) (.*)$", text, re.M))
        lines = [ln for ln in text.splitlines() if ln and not re.match(r"[#$&]", ln)]
        head = [ln for ln in lines if not re.match(r"[PLATBS] |S$|O[BSCE]|SE", ln)]
        feats: list = []
        inside = False
        for ln in (ln for ln in lines if ln not in head):
            if inside:
                feats[-1] += "\n" + ln
                inside = ln.strip() != "SE"
                continue
            inside = ln.startswith("S ")
            body, _, attr = ln.partition(";")
            f = body.split()
            at = {"P": 3, "L": 5, "A": 7}.get(f[0])
            if at:
                f[at] = table[f"${f[at]}"]
            attr = re.sub(r"(?<==)\d+", lambda m: table.get("&" + m[0], m[0]), attr)
            feats.append(" ".join(f) + ";" + attr)
        features[name.split("/layers/")[1].split("/")[0]] = feats
        polarity = lambda x: re.split(r"\s", x)[{"P": 4, "L": 6, "A": 8, "S": 1}.get(x[0], 0)]  # noqa: E731
        out[name] = (head, [(k, sorted(g)) for k, g in itertools.groupby(feats, polarity)])
    for name, text in files.items():
        if not name.endswith("/eda/data"):
            continue
        layers = re.search(r"^LYR (.*)$", text, re.M)[1].split()

        def known(m):
            return f"FID {m[1]} {layers[int(m[2])]} {features[layers[int(m[2])]][int(m[3])]!r}"
        said = []
        for block in re.split(r"^(?=#(?:NET| PKG) )", text, flags=re.M):
            subnets = re.split(r"^(?=SNT )", re.sub(r"^FID (\w) (\d+) (\d+)$", known, block, flags=re.M), flags=re.M)
            said.append((subnets[0], sorted("\n".join(sorted(x.splitlines())) for x in subnets[1:])))
        out[name] = said
    return out


def _first_difference(a, b, where="") -> str | None:
    """Where two exports first differ, with the text around it; None when they are the same."""
    if a == b:
        return None
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        for i, (x, y) in enumerate(zip(a, b)):
            if d := _first_difference(x, y, f"{where}[{i}]"):
                return d
        return f"{where}: {len(a)} against {len(b)} items; the first extra one is {str((a + b[len(a):])[min(len(a), len(b))])[:200]!r}"
    a, b = str(a), str(b)
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    cut = slice(max(0, at - 80), at + 120)
    return (f"{where}: at character {at} (line {a.count(chr(10), 0, at) + 1}) of {len(a)} and {len(b)}:\n"
            f"  first:  {a[cut]!r}\n  second: {b[cut]!r}")


def _step_digest(text: str):
    """STEP entity numbers differ between two identical exports (kicad-cli); compare what is in it."""
    kinds = sorted(re.findall(r"^#\d+\s*=\s*([A-Z_0-9]+)\(", text, re.M))
    products = sorted(re.findall(r"PRODUCT\('([^']*)'", text))
    pts = sorted(re.findall(r"CARTESIAN_POINT\('[^']*',\(([^)]*)\)", text))
    return kinds, products, pts


# ----------------------------------------------------------------------------- 3D
_FORMATS_3D = ["step", "stpz", "brep", "xao", "glb", "ply", "stl", "u3d", "3dpdf", "vrml"]


def _can_write_ply(pcb: str) -> bool:
    """Whether this machine's kicad-cli writes PLY, asked of kicad-cli itself (not through exports, whose
    own answer is under test)."""
    if "ply" not in _DESIGN:
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([str(KICAD_CLI), "pcb", "export", "ply", "-f", "--board-only", "-o", str(Path(t) / "x.ply"),
                                pcb], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        said = r.stdout + r.stderr
        no = "PLY export is not supported before OCCT" in said
        assert no or r.returncode == 0, said
        _DESIGN["ply"] = not no
    return _DESIGN["ply"]


def _refuses_ply(pcb: str) -> None:
    """export_3d says exactly why it can't write PLY, and leaves nothing behind."""
    occt = re.search(r"OCC: (\S+)", exports.kicad_version("about")["text"]).group(1)
    root = Path(pcb).parent
    before = sorted(root.rglob("*"))
    try:
        exports.export_3d(pcb, format="ply")
    except ValueError as e:
        said = str(e)
    else:
        raise AssertionError("PLY exported by a KiCad that can't write it")
    assert said == (
        f"this KiCad can't export PLY: it is built with OpenCASCADE {occt}, and PLY needs 7.7 or later. Use format "
        "'stl' or 'glb' for a mesh, or a KiCad built with a newer OpenCASCADE"), said
    assert sorted(root.rglob("*")) == before


def _check_3d(fmt: str, path: Path, facts: dict, board_only: bool, project_name: str):
    """The file is the format it claims, and where we can read geometry, its geometry is the board."""
    assert path.exists() and path.stat().st_size > 0, f"{path} missing or empty"
    w, h, t = facts["w"], facts["h"], facts["dielectric"] or facts["thickness"]
    ttol = 0.02 if facts["dielectric"] else 0.15
    if fmt in ("step", "stpz"):
        text = _step_text(path)
        assert text.startswith("ISO-10303-21;"), text[:40]
        assert "END-ISO-10303-21;" in text
        assert f"PRODUCT('{project_name}_PCB'" in text, "board body product missing"
        assert "MANIFOLD_SOLID_BREP" in text or "ADVANCED_FACE" in text, "no solid body"
    elif fmt == "brep":
        assert path.read_bytes().lstrip()[:19] == b"CASCADE Topology V1"
        assert b"TShapes" in path.read_bytes()
    elif fmt == "xao":
        root = ET.parse(path).getroot()
        assert root.tag == "XAO"
        shape = root.find("./geometry/shape")
        assert shape is not None and "CASCADE Topology" in (shape.text or "")
    elif fmt == "glb":
        lo, hi = _glb_bbox(_glb(path))
        if board_only:  # metres, Y up: x = board x, z = board y, y = height
            assert abs((hi[0] - lo[0]) * 1000 - w) < 1, (lo, hi, w)
            assert abs((hi[2] - lo[2]) * 1000 - h) < 1, (lo, hi, h)
            assert abs((hi[1] - lo[1]) * 1000 - t) < ttol, (lo, hi, t)
    elif fmt == "stl":
        tri, pts = _stl(path)
        assert tri > 0
        if board_only:
            (x0, x1), (y0, y1), (z0, z1) = _bbox(pts)
            assert abs(x0 - facts["x0"]) < 1 and abs((x1 - x0) - w) < 1, ((x0, x1), facts)
            assert abs(-y1 - facts["y0"]) < 1 and abs((y1 - y0) - h) < 1, ((y0, y1), facts)
            assert abs((z1 - z0) - t) < ttol, ((z0, z1), t)
            from kicad_mcp.output.exports import inspect_3d
            told = inspect_3d(str(path), fmt)
            assert told["triangles"] == tri and all(abs(a - b) < 0.001 for a, b in zip(told["size_mm"], (x1 - x0, y1 - y0, z1 - z0))), told
    elif fmt == "ply":
        nv, nf, pts = _ply(path)
        assert nv > 0 and nf > 0
        if board_only and pts:
            (x0, x1), (y0, y1), (z0, z1) = _bbox(pts)
            assert abs((x1 - x0) - w) < 1 and abs((y1 - y0) - h) < 1 and abs((z1 - z0) - t) < ttol
    elif fmt == "u3d":
        assert path.read_bytes()[:4] == b"U3D\x00"
    elif fmt == "3dpdf":
        data = path.read_bytes()
        assert data[:5] == b"%PDF-" and b"/U3D" in data and b"/3DD" in data
    elif fmt == "vrml":
        text = path.read_text(encoding="utf-8", errors="replace")
        assert text.startswith("#VRML V2.0"), text[:30]
        assert "IndexedFaceSet" in text and "coord" in text


def _gen_outline(rng):
    return {"x": rng.choice([0, 37.5, 100, 250]), "y": rng.choice([0, 20, 100]),
            "w": rng.choice([5, 23.4, 50, 160]), "h": rng.choice([5, 17.8, 40, 99]),
            "formats": rng.sample(["stl", "glb", "ply", "step", "stpz"], 3)}


def test_3d_board_only_is_the_outline(project):
    """Board-only STL/GLB/PLY bounding box = outline (x/y within 1 mm), height = dielectric stack;
    STEP/STEPZ parse and carry the board body. A KiCad that can't write PLY refuses it, saying why."""
    from kicad_mcp.pcb.board import set_board_outline
    pcb = project["board"]

    def f(case):
        set_board_outline(pcb, case["x"], case["y"], case["w"], case["h"])
        forget()
        formats = list(case["formats"])
        if "ply" in formats and not _can_write_ply(pcb):
            _refuses_ply(pcb)
            formats.remove("ply")
        return {fmt: exports.export_3d(pcb, format=fmt, board_only=True) for fmt in formats}

    def holds(case, out):
        facts = _facts(pcb)
        assert abs(facts["w"] - case["w"]) < 0.01
        for fmt, res in out.items():
            _check_3d(fmt, Path(res["file"]), facts, True, "t")
            assert Path(res["file"]).parent.name == fmt and Path(res["file"]).parent.parent.name == "outputs"

    P.postcondition(f, _gen_outline, holds, seeds=range(3))


def test_3d_every_format_with_parts(work, kicads_models):
    """Every 3D format with components parses (PLY where this KiCad can write it; elsewhere it is refused,
    saying why); the STEP holds one model per footprint kind, component_filter keeps only the matching parts
    and no_components drops them all."""
    d = _design(work)
    facts = _facts(d["board"])
    for fmt in _FORMATS_3D:
        if fmt == "ply" and not _can_write_ply(d["board"]):
            _refuses_ply(d["board"])
            continue
        res = exports.export_3d(d["board"], format=fmt)
        _check_3d(fmt, Path(res["file"]), facts, False, "demo")
        assert res["check"]["ok"], res
    full = _step_text(Path(exports.export_3d(d["board"], format="step")["file"]))
    names = set(re.findall(r"PRODUCT\('([^']*)'", full))
    for want in ("R_0805_2012Metric", "C_0805_2012Metric", "PinHeader_1x02_P2.54mm_Vertical", "demo_PCB"):
        assert want in names, (want, names)
    only_r = _step_text(Path(exports.export_3d(d["board"], format="step", component_filter="R*",
                                               output=str(work / "r.step"))["file"]))
    got = set(re.findall(r"PRODUCT\('([^']*)'", only_r))
    assert "R_0805_2012Metric" in got and "C_0805_2012Metric" not in got, got
    bare = _step_text(Path(exports.export_3d(d["board"], format="step", components=False,
                                             output=str(work / "bare.step"))["file"]))
    assert "R_0805_2012Metric" not in bare and "demo_PCB" in bare
    tri_bo, _ = _stl(Path(exports.export_3d(d["board"], format="stl", board_only=True,
                                            output=str(work / "bo.stl"))["file"]))
    tri_cu, pts = _stl(Path(exports.export_3d(d["board"], format="stl", board_only=True, include_tracks=True,
                                              include_pads=True, include_silkscreen=True,
                                              include_soldermask=True, output=str(work / "cu.stl"))["file"]))
    assert tri_cu > tri_bo, "copper/silk/mask added no geometry"


def test_ply_is_refused_by_the_occt_kicad_was_built_with(project, monkeypatch):
    """catches: PLY tried on a KiCad built with OpenCASCADE before 7.7 (a kicad-cli error after the output
    folder is made), or refused on one from 7.7 on. Both builds are checked on any machine by standing in for
    kicad-cli's build report; 7.10 is after 7.7."""
    real = exports.cli
    for occt, ok in (("7.5.1", False), ("7.6.3", False), ("7.7.0", True), ("7.8.1", True), ("7.10.0", True),
                     ("8.0.0", True), ("7.9.0.dev", True)):
        def cli(*args, occt=occt, **kw):
            if args[0] == "version":
                return re.sub(r"OCC: \S+", f"OCC: {occt}", real(*args))
            raise RuntimeError("asked kicad-cli to export")
        monkeypatch.setattr(exports, "cli", cli)
        if ok:
            try:
                exports.export_3d(project["board"], format="ply", output=str(Path(project["board"]).parent / "x.ply"))
            except RuntimeError as e:
                assert str(e) == "asked kicad-cli to export", e
            else:
                raise AssertionError("export_3d returned without asking kicad-cli")
        else:
            _refuses_ply(project["board"])


# ----------------------------------------------------------------------------- fabrication
def test_fabrication_files_name_every_part_net_and_pad(work):
    d = _design(work)
    facts = _facts(d["board"])
    refs, nets = set(facts["refs"]), set(facts["nets"])

    # IPC-2581: XML, a Component per footprint, every net with copper, BOM MPN column from a field
    res = exports.export_fabrication(d["board"], "ipc2581", options={"bom_col_mfg_pn": "Value"})
    root = ET.parse(res["file"]).getroot()
    ns = {"i": "http://webstds.ipc.org/2581"}
    comps = {c.get("refDes") for c in root.iter("{http://webstds.ipc.org/2581}Component")}
    assert comps == refs, (comps, refs)
    ipc_nets = {s.get("net") for s in root.iter("{http://webstds.ipc.org/2581}Set") if s.get("net")}
    assert nets <= ipc_nets, nets - ipc_nets
    mpns = {m.get("name") for m in root.findall(".//i:AvlMpn", ns)}
    assert {fp.GetValue() for fp in facts["fps"].values()} <= mpns, mpns

    # IPC-D-356: every pad with a net, under its (upper-cased, 14-char) net name
    res = exports.export_fabrication(d["board"], "ipcd356")
    lines = Path(res["file"]).read_text(encoding="ascii").splitlines()
    assert lines[-1].startswith("999")
    recs = {(ln[20:26].strip(), ln[27:31].strip().lstrip("-"), ln[3:17].strip()) for ln in lines
            if ln[:3] in ("317", "327")}
    for ref, pad, net, _attr in facts["pads"]:
        if net:
            assert (ref, pad, net.upper()[:14]) in recs, ((ref, pad, net), sorted(recs))

    # ODB++: archive with matrix/matrix, a step with layers, every component, every net
    res = exports.export_fabrication(d["board"], "odb")
    with zipfile.ZipFile(res["file"]) as z:
        names = z.namelist()
        assert "matrix/matrix" in names and any(n.startswith("steps/") and "/layers/" in n for n in names)
        comp_text = "".join(z.read(n).decode() for n in names if n.endswith("/components"))
        net_text = "".join(z.read(n).decode() for n in names if n.endswith("eda/data"))
    assert refs == set(re.findall(r"^CMP \d+ \S+ \S+ \S+ \S+ (\S+)", comp_text, re.M))
    assert nets <= set(re.findall(r"^NET (\S+)", net_text, re.M))
    tgz = exports.export_fabrication(d["board"], "odb", options={"compression": "tgz"})
    assert tgz["file"].endswith(".tgz") and Path(tgz["file"]).read_bytes()[:2] == b"\x1f\x8b"

    # GenCAD: $COMPONENTS names every footprint, $SIGNALS every net
    res = exports.export_fabrication(d["board"], "gencad", options={"unique_pins": True})
    text = Path(res["file"]).read_text(encoding="utf-8", errors="replace")
    comp = text.split("$COMPONENTS")[1].split("$ENDCOMPONENTS")[0]
    assert set(re.findall(r'^COMPONENT "([^"]+)"', comp, re.M)) == refs
    assert nets <= set(re.findall(r'^SIGNAL "([^"]+)"', text, re.M))

    # Gerbers: one RS-274X file per requested layer, each closed with M02, plus the job file
    res = exports.export_fabrication(d["board"], "gerbers", options={"layers": "F.Cu,B.Cu,Edge.Cuts,F.Mask"})
    gbr = [Path(f) for f in res["files"] if not f.endswith(".gbrjob")]
    assert len(gbr) == 4, res["files"]
    for g in gbr:
        t = g.read_text(encoding="ascii")
        assert "%FSLA" in t and t.rstrip().endswith("M02*"), g
    job = json.loads(next(Path(f) for f in res["files"] if f.endswith(".gbrjob")).read_text(encoding="utf-8"))
    assert len(job["FilesAttributes"]) == 4

    # Drill: Excellon with one hit per plated hole, map and report on request
    res = exports.export_fabrication(d["board"], "drill", options={"generate_map": True, "map_format": "svg",
                                                                   "generate_report": True})
    drl = [Path(f) for f in res["files"] if f.endswith(".drl")]
    assert drl and any(f.endswith(".svg") for f in res["files"]) and any(f.endswith(".rpt") for f in res["files"])
    hits = sum(len(re.findall(r"^X[-\d.]+Y[-\d.]+$", f.read_text(), re.M)) for f in drl)
    holes = sum(1 for *_, a in facts["pads"] if a in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH))
    holes += sum(1 for t in load(d["board"]).GetTracks() if t.Type() == pcbnew.PCB_VIA_T)  # vias drill too
    assert drl[0].read_text().startswith("M48") and hits == holes, (hits, holes)

    # Placement: one row per footprint at its position (Y up)
    res = exports.export_fabrication(d["board"], "pos", options={"format": "csv", "units": "mm"})
    with open(res["file"], encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert {r["Ref"] for r in rows} == refs
    for r in rows:
        pos = facts["fps"][r["Ref"]].GetPosition()
        assert abs(float(r["PosX"]) - mm(pos.x)) < 1e-3 and abs(float(r["PosY"]) + mm(pos.y)) < 1e-3, r

    # Stats: JSON with the board size
    res = exports.export_fabrication(d["board"], "stats", options={"format": "json"})
    st = res["data"]["board"]
    assert abs(float(st["width"].split()[0]) - facts["w"]) < 0.01


# ----------------------------------------------------------------------------- 2D board plots
def test_board_plots_one_page_or_file_per_layer(work):
    d = _design(work)
    layers = ["F.Cu", "B.Cu", "F.Silkscreen", "Edge.Cuts"]
    res = exports.export_board_plot(d["board"], "pdf", layers=layers, mode="multipage")
    assert _pdf_pages(Path(res["files"][0])) == len(layers)
    res = exports.export_board_plot(d["board"], "pdf", layers=layers[:3], common_layers=["Edge.Cuts"],
                                    mode="separate", options={"mirror": True, "black_and_white": True,
                                                              "drill_marks": "small"})
    assert len(res["files"]) == 3 and all(_pdf_pages(Path(f)) == 1 for f in res["files"])
    res = exports.export_board_plot(d["board"], "svg", layers=layers, mode="separate",
                                    options={"fit_page_to_board": True, "exclude_drawing_sheet": True})
    assert len(res["files"]) == len(layers)
    for f in res["files"]:
        assert ET.parse(f).getroot().tag.endswith("svg")
    res = exports.export_board_plot(d["board"], "svg", layers=layers, mode="single", options={"negative": True})
    assert len(res["files"]) == 1 and ET.parse(res["files"][0]).getroot().tag.endswith("svg")
    res = exports.export_board_plot(d["board"], "dxf", layers=["F.Cu", "Edge.Cuts"], mode="separate",
                                    options={"output_units": "mm", "use_contours": True})
    assert len(res["files"]) == 2
    for f in res["files"]:
        t = Path(f).read_text(encoding="utf-8", errors="replace")
        assert t.lstrip().startswith("0") and "SECTION" in t and t.rstrip().endswith("EOF")
    res = exports.export_board_plot(d["board"], "ps", layers=["F.Cu"], mode="single",
                                    options={"force_a4": True})
    assert Path(res["files"][0]).read_text(errors="replace").startswith("%!PS-Adobe")
    try:
        exports.export_board_plot(d["board"], "hpgl", layers=["F.Cu"])
        raise AssertionError("hpgl should be refused")
    except ValueError as e:
        assert "HPGL" in str(e)


# ----------------------------------------------------------------------------- schematic
def test_schematic_plots_one_page_per_sheet(work):
    d = _design(work)
    sheets = 2
    for src in (d["schematic"], d["sub"]):  # either sheet exports the whole project
        res = exports.export_schematic(src, "pdf", output=str(work / f"{Path(src).stem}.pdf"))
        assert _pdf_pages(Path(res["files"][0])) == sheets
    res = exports.export_schematic(d["schematic"], "pdf", pages=[2], black_and_white=True,
                                   output=str(work / "p2.pdf"))
    assert _pdf_pages(Path(res["files"][0])) == 1
    for fmt, head in (("svg", None), ("dxf", "0"), ("ps", "%!PS")):
        res = exports.export_schematic(d["schematic"], fmt, drawing_sheet=False)
        assert len(res["files"]) == sheets, res
        for f in res["files"]:
            if fmt == "svg":
                assert ET.parse(f).getroot().tag.endswith("svg")
            else:
                assert Path(f).read_text(errors="replace").lstrip().startswith(head)
    try:
        exports.export_schematic(d["schematic"], "hpgl")
        raise AssertionError("hpgl should be refused")
    except ValueError:
        pass


def _sch_refs(d) -> set[str]:
    return {"R1", "R2", "R3", "R4", "C1", "J1"}


def test_netlist_formats_hold_every_ref(work):
    d = _design(work)
    refs = _sch_refs(d)
    for fmt in exports.NETLIST_FORMATS:
        res = exports.export_netlist(d["sub"], fmt)
        text = Path(res["file"]).read_text(encoding="utf-8", errors="replace")
        missing = {r for r in refs if not re.search(rf"(?<![A-Za-z0-9]){r}(?![0-9])", text)}
        assert not missing, (fmt, missing, text[:400])
        assert set(res["refs"]) == refs, (fmt, res["refs"])
    root = ET.parse(exports.export_netlist(d["schematic"], "kicadxml")["file"]).getroot()
    assert {c.get("ref") for c in root.iter("comp")} == refs


def _expand(cell: str, ref_delim: str, range_delim: str) -> list[str]:
    out = []
    for part in [p.strip() for p in (cell.split(ref_delim) if ref_delim else [cell]) if p.strip()]:
        m = re.fullmatch(rf"([A-Za-z#]+)(\d+){re.escape(range_delim)}([A-Za-z#]+)?(\d+)", part) if range_delim else None
        if m:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(4)) + 1)]
        else:
            out.append(part)
    return out


def _gen_bom(rng):
    return {"group_by": rng.choice(["", "Value", "Value,Footprint", "Footprint"]),
            "field_delimiter": rng.choice([",", ";", "\t"]),
            "ref_delimiter": rng.choice([",", " ", ";"]),
            "ref_range_delimiter": rng.choice(["", "-"]),
            "sort_field": rng.choice(["Reference", "Value"]),
            "sort_asc": rng.random() < 0.5,
            "extra": rng.sample(["Datasheet", "Description", "${DNP}", "${ITEM_NUMBER}"], rng.randint(0, 2))}


def test_bom_rows_match_the_schematic(work):
    """Whatever the grouping and delimiters, the BOM's references are exactly the schematic's, each
    once, and the quantities add up to the number of parts."""
    d = _design(work)
    refs = _sch_refs(d)

    def f(case):
        fields = ",".join(["Reference", "Value", "Footprint", "${QUANTITY}"] + case["extra"])
        return exports.export_bom(d["schematic"], fields=fields, group_by=case["group_by"],
                                  field_delimiter=case["field_delimiter"], ref_delimiter=case["ref_delimiter"],
                                  ref_range_delimiter=case["ref_range_delimiter"], sort_field=case["sort_field"],
                                  sort_asc=case["sort_asc"])

    def holds(case, out):
        with open(out["file"], encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh, delimiter=case["field_delimiter"]))
        head, body = rows[0], rows[1:]
        got = [r for row in body for r in _expand(row[0], case["ref_delimiter"], case["ref_range_delimiter"])]
        assert sorted(got) == sorted(refs), (got, rows)
        assert sum(int(row[3]) for row in body) == len(refs)
        if case["group_by"] == "Value":
            assert len(body) == len({"10k", "4k7", "100n", "1k", "PWR"}), body
        if case["group_by"] == "" and case["sort_field"] == "Reference":  # one ref per row: order is checkable
            assert got == sorted(refs, reverse=not case["sort_asc"]), (case["sort_asc"], got)
        assert out["refs"] and set(out["refs"]) == refs

    P.postcondition(f, _gen_bom, holds, seeds=range(4))
    xml = exports.export_bom(d["schematic"], format="xml")
    root = ET.parse(xml["file"]).getroot()
    assert {c.get("ref") for c in root.iter("comp")} == refs


# ----------------------------------------------------------------------------- libraries
def test_library_svg(work):
    lib = work / "my.pretty"
    lib.mkdir()
    src = KICAD_SHARE / "footprints" / "Resistor_SMD.pretty"
    for n in ("R_0805_2012Metric", "R_0603_1608Metric"):
        shutil.copy(src / f"{n}.kicad_mod", lib)
    res = exports.export_library_svg(str(lib))
    assert sorted(Path(f).stem for f in res["files"]) == ["R_0603_1608Metric", "R_0805_2012Metric"]
    for f in res["files"]:
        assert ET.parse(f).getroot().tag.endswith("svg")
    res = exports.export_library_svg(str(lib), item="R_0603_1608Metric", options={"layers": "F.Cu,F.Fab"},
                                     output=str(work / "one"))
    assert [Path(f).stem for f in res["files"]] == ["R_0603_1608Metric"]
    res = exports.export_library_svg(str(lib / "R_0805_2012Metric.kicad_mod"), output=str(work / "single"))
    assert [Path(f).stem for f in res["files"]] == ["R_0805_2012Metric"]
    try:
        exports.export_library_svg(str(lib), item="NOPE", output=str(work / "nope"))
        raise AssertionError("unknown footprint should be refused")
    except KeyError:
        pass
    symlib = work / "Dev.kicad_sym"
    shutil.copy(KICAD_SHARE / "symbols" / "Device.kicad_sym", symlib)
    res = exports.export_library_svg(str(symlib), item="R", options={"include_hidden_pins": True})
    assert res["files"] and all(ET.parse(f).getroot().tag.endswith("svg") for f in res["files"])
    try:
        exports.export_library_svg(str(symlib), item="NOPE_NOT_A_SYMBOL")
        raise AssertionError("unknown symbol should be refused")
    except KeyError:
        pass


# ----------------------------------------------------------------------------- upgrade
def _version(path: Path) -> int:
    return int(re.search(r"\(version\s+(\d+)\)", path.read_text(encoding="utf-8")).group(1))


def test_upgraded_files_still_load(work):
    d = _design(work)
    pcb, sch = Path(d["board"]), Path(d["schematic"])
    pcb.write_text(re.sub(r"\(version \d+\)", "(version 20221018)", pcb.read_text(encoding="utf-8"), count=1),
                   encoding="utf-8")
    before_refs = _facts(str(pcb))["refs"]
    res = exports.upgrade_files(str(pcb))
    assert res["upgraded"] and _version(pcb) > 20221018 and Path(res["backup"]).exists()
    assert _version(Path(res["backup"])) == 20221018
    assert _facts(str(pcb))["refs"] == before_refs
    old = _version(sch)
    res = exports.upgrade_files(str(sch), force=True)
    assert _version(sch) >= old and Path(res["backup"]).exists()
    assert set(exports.export_netlist(str(sch), "kicadsexpr")["refs"]) == _sch_refs(d)
    again = exports.upgrade_files(str(pcb))
    assert not again["upgraded"], again
    lib = work / "lib.pretty"
    lib.mkdir()
    shutil.copy(KICAD_SHARE / "footprints" / "Resistor_SMD.pretty" / "R_0805_2012Metric.kicad_mod", lib)
    res = exports.upgrade_files(str(lib), output=str(work / "lib2.pretty"), force=True)
    assert pcbnew.FootprintLoad(str(work / "lib2.pretty"), "R_0805_2012Metric") is not None
    sym = work / "Dev.kicad_sym"
    shutil.copy(KICAD_SHARE / "symbols" / "Device.kicad_sym", sym)
    res = exports.upgrade_files(str(sym), output=str(work / "Dev2.kicad_sym"))
    assert '(symbol "R"' in (work / "Dev2.kicad_sym").read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- jobset
def test_jobset_runs_and_reports(work):
    d = _design(work)
    jobs = [{"type": "pcb_export_gerbers"}, {"type": "pcb_export_drill"},
            {"type": "pcb_export_3d", "settings": {"format": "step"}}, {"type": "sch_export_plot_pdf"},
            {"type": "sch_export_bom"}]
    res = exports.run_jobset(d["project"], jobs=jobs, output_dir=str(work / "js"))
    assert res["ok"] and res["succeeded"] == len(jobs) and res["failed"] == 0, res
    names = {Path(f).name for f in res["files"]}
    assert {"demo.drl", "demo.step", "demo.pdf", "demo.csv", "demo-F_Cu.gtl"} <= names, names
    assert _pdf_pages(work / "js" / "demo.pdf") == 2
    assert Path(res["jobset"]).suffix == ".kicad_jobset"
    res = exports.run_jobset(d["project"], jobset_path=res["jobset"], output_dir=str(work / "js2"),
                             archive=True)
    with zipfile.ZipFile(res["archive"]) as z:
        assert "demo.drl" in z.namelist()
    for bad in ({"type": "pcb_bogus"}, {"settings": {}}, {"type": "pcb_export_3d", "settings": "x"}):
        try:
            exports.run_jobset(d["project"], jobs=[bad], output_dir=str(work / "bad"))
            raise AssertionError(f"{bad} should be refused")
        except (ValueError, TypeError):
            pass
    broken = work / "broken.kicad_jobset"
    broken.write_text("{bad", encoding="utf-8")
    try:
        exports.run_jobset(d["project"], jobset_path=str(broken))
        raise AssertionError("unparsable jobset should be refused")
    except ValueError:
        pass


# ----------------------------------------------------------------------------- render, version
def test_render_and_version(work):
    d = _design(work)
    res = exports.render_3d(d["board"], width=160, height=120, side="bottom", zoom=1.5, rotate="-45,0,45",
                            output=str(work / "r.png"))
    data = Path(res["file"]).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (160, 120)
    res = exports.render_3d(d["board"], width=100, height=80, output=str(work / "r.jpg"))
    assert Path(res["file"]).read_bytes()[:3] == b"\xff\xd8\xff"
    from PIL import Image
    with Image.open(res["file"]) as im:  # the JPEG's real size, not the size the tool claims
        assert im.size == (100, 80) == (res["width"], res["height"]), (im.size, res)
    v = exports.kicad_version()
    assert re.match(r"\d+\.\d+", v["version"])


def test_render_show_returns_the_same_picture_through_mcp(work):
    """show=True (what the old render_board did) hands the client the rendered PNG itself, byte for
    byte the file on disk, plus the {file, width, height} record; show=False sends no image."""
    import asyncio
    import base64
    from kicad_mcp.app import mcp
    d = _design(work)
    out = work / "shown.png"
    res = asyncio.run(mcp.call_tool("render_3d", {"board_path": d["board"], "width": 200, "height": 150,
                                                  "output": str(out), "show": True}))
    blocks = res[0] if isinstance(res, tuple) else res
    imgs = [b for b in blocks if getattr(b, "type", "") == "image"]
    texts = [b for b in blocks if getattr(b, "type", "") == "text"]
    assert len(imgs) == 1 and imgs[0].mimeType == "image/png", blocks
    assert base64.b64decode(imgs[0].data) == out.read_bytes()
    rec = json.loads(texts[0].text)
    assert rec["file"] == str(out) and (rec["width"], rec["height"]) == (200, 150)
    res = asyncio.run(mcp.call_tool("render_3d", {"board_path": d["board"], "width": 64, "height": 64,
                                                  "output": str(work / "plain.png")}))
    blocks = res[0] if isinstance(res, tuple) else res
    assert not [b for b in blocks if getattr(b, "type", "") == "image"]
    for bad in ({"show": "yes"}, {"show": True, "output": str(work / "x.jpg")}):
        try:
            exports.render_3d(d["board"], width=64, height=64, **{"output": str(work / "y.png"), **bad})
        except (TypeError, ValueError):
            continue
        raise AssertionError(f"accepted {bad}")


# ----------------------------------------------------------------------------- determinism
_DET = [("fab", "ipcd356"), ("fab", "gencad"), ("fab", "ipc2581"), ("fab", "odb"), ("fab", "pos"),
        ("3d", "stl"), ("3d", "glb"), ("3d", "step"), ("3d", "vrml"), ("net", "kicadxml"), ("net", "cadstar"),
        ("bom", "csv"), ("plot", "svg"), ("sch", "pdf")]


def test_exporting_twice_gives_the_same_content(work):
    d = _design(work)

    def gen(rng):
        return rng.sample(_DET, 4)

    def content(case):
        out = []
        for kind, fmt in case:
            if kind == "fab":
                f = exports.export_fabrication(d["board"], fmt)["file"]
            elif kind == "3d":
                f = exports.export_3d(d["board"], format=fmt)["file"]
            elif kind == "net":
                f = exports.export_netlist(d["schematic"], fmt)["file"]
            elif kind == "bom":
                f = exports.export_bom(d["schematic"])["file"]
            elif kind == "plot":
                f = exports.export_board_plot(d["board"], fmt, layers=["F.Cu"])["files"][0]
            else:
                f = exports.export_schematic(d["schematic"], fmt)["files"][0]
            p = Path(f)
            if p.suffix == ".zip":
                with zipfile.ZipFile(p) as z:
                    files = {n: _norm(z.read(n).decode("utf-8", "replace")) for n in z.namelist()}
                    out.append(sorted((_odb(files) if fmt == "odb" else files).items()))
            elif fmt == "ipc2581":
                out.append(_ipc2581(_norm(p.read_text(encoding="utf-8"))))
            elif fmt == "step":
                out.append(_step_digest(_norm(_step_text(p))))
            elif fmt == "glb":
                j = _glb(p)
                j.get("asset", {}).get("extras", {}).pop("generated_at", None)
                out.append((json.dumps(j, sort_keys=True), len(p.read_bytes())))
            elif fmt == "pdf":
                out.append(_norm(_pdf_text(p.read_bytes())))
            elif fmt == "gencad":
                out.append(_norm(_gencad(p.read_bytes().decode("latin-1"))))
            else:
                out.append(_norm(p.read_bytes().decode("latin-1")))
        return out

    def same(case):
        first, second = content(case), content(case)
        for what, a, b in zip(case, first, second):
            d = _first_difference(a, b)
            assert d is None, f"{'/'.join(what)}, exported twice, differs{d}"

    P.for_all(gen, same, seeds=range(3), template="deterministic")


def test_gencad_names_any_part_of_a_footprint_and_no_other(work):
    """The two failures seen on Windows, made here: the demo's 0805 resistors are 10k, 4k7 and 1k. Catches: the export
    called different for it, and a value no part of that footprint has, or a component's own value, let through."""
    d = _design(work)
    text = Path(exports.export_fabrication(d["board"], "gencad")["file"]).read_bytes().decode("latin-1").replace("\r\n", "\n")
    dev = 'DEVICE "DEV_Resistor_SMD:R_0805_2012Metric"\nPART "'
    now = re.search(re.escape(dev) + '(.*)"', text)[1]
    others = {"10k", "4k7", "1k"} - {now}
    assert len(others) == 2 and text.count(dev) == 1, now
    for v in others:
        assert _gencad(text.replace(dev + now, dev + v)) == _gencad(text), v
    for wrong in (text.replace(dev + now, dev + "100n"), text.replace("RefDes: R3, Value: 1k", "RefDes: R3, Value: 10k"),
                  text.replace('COMPONENT "R1"', 'COMPONENT "R9"')):
        assert wrong != text and _gencad(wrong) != _gencad(text)


def test_the_order_of_pads_is_no_difference_and_anything_else_is(work):
    """An export put in another order by hand, its shapes numbered anew, as KiCad does from run to run. Catches: the
    order called a difference (seen at random on Windows), and a moved pad, another net or another shape called order."""
    d = _design(work)
    text = _norm(Path(exports.export_fabrication(d["board"], "ipc2581")["file"]).read_text(encoding="utf-8"))
    pad = r"[ \t]*<Pad (?:(?!</Pad>).)*</Pad>\n"
    turned = re.sub(f"(?:{pad}){{2,}}", lambda m: "".join(reversed(re.findall(pad, m[0], re.S))), text, flags=re.S)
    a, b = sorted(set(re.findall(r'EntryStandard id="(ROUNDRECT_\d+)"', text)))[:2]
    turned = re.sub(rf"\b({a}|{b})\b", lambda m: b if m[1] == a else a, turned)
    assert turned != text and _ipc2581(turned) == _ipc2581(text)
    for old, new in ((r'(<Pad .*?<Location x=")', r"\g<1>9"), (r'(<Set [^>]*net=")', r"\1X"), (rf'(<StandardPrimitiveRef id="){a}"', rf'\g<1>{b}"')):
        wrong = re.sub(old, new, turned, count=1, flags=re.S)
        assert wrong != turned and _ipc2581(wrong) != _ipc2581(text), old

    with zipfile.ZipFile(exports.export_fabrication(d["board"], "odb")["file"]) as z:
        files = {n: _norm(z.read(n).decode("utf-8")) for n in z.namelist()}
    cu, = (n for n in files if n.endswith("/layers/f.cu/features"))
    eda, = (n for n in files if n.endswith("/eda/data"))
    feats = [ln for ln in files[cu].splitlines() if re.match("[PLA] ", ln)]
    i, j = [k for k, ln in enumerate(feats) if ln.startswith("P ")][-2:]
    layer = re.search(r"^LYR (.*)$", files[eda], re.M)[1].split().index("f.cu")
    pair = files[cu].replace(feats[i], "@@").replace(feats[j], feats[i]).replace("@@", feats[j])
    pair = re.sub(r"^\$([01]) ", lambda m: f"${1 - int(m[1])} ", pair, flags=re.M)
    pair = re.sub(r"^((?:P \S+ \S+|L \S+ \S+ \S+ \S+) )([01]) ", lambda m: f"{m[1]}{1 - int(m[2])} ", pair, flags=re.M)
    again = re.sub(rf"^(FID C {layer}) ({i}|{j})$", lambda m: f"{m[1]} {j if int(m[2]) == i else i}", files[eda], flags=re.M)
    assert again != files[eda] and _odb({**files, cu: pair, eda: again}) == _odb(files)
    for wrong in ({cu: pair}, {eda: again}, {cu: pair.replace(feats[i], feats[i].replace("P ", "P 9")), eda: again}):
        assert _odb({**files, **wrong}) != _odb(files), list(wrong)


def test_a_difference_between_two_pdfs_is_found_and_shown():
    """Catches: a stream compared packed, where one changed letter is unreadable noise and a date can't be taken out;
    and a difference reported without its text."""
    def pdf(text, date="D:2026:12:22:10:00:56"):
        packed = zlib.compress(text.encode())
        return b"%PDF-1.5\n1 0 obj\nstream\n" + packed + b"\nendstream\n/CreationDate (" + date.encode() + b")\n%%EOF"
    body = "".join(f"{i} 0 m {i} 9 l S\n" for i in range(300))
    one = _norm(_pdf_text(pdf(body + "2026-12-22T10:00:56")))
    assert one == _norm(_pdf_text(pdf(body + "2026-12-22T10:00:57", "D:2026:12:22:10:00:57")))
    said = _first_difference([one], [_norm(_pdf_text(pdf(body.replace("150 9 l", "151 9 l") + "2026-12-22T10:00:56")))])
    assert "[0]: at character" in said and "150 0 m 150 9 l" in said and "150 0 m 151 9 l" in said, said
    assert "1 against 2 items" in _first_difference(["x"], ["x", "y"]) and "'y'" in _first_difference(["x"], ["x", "y"])
    assert _first_difference([("a", "b")], [("a", "b")]) is None


# ----------------------------------------------------------------------------- hostile input
_SOURCE_SUFFIXES = (".kicad_pcb", ".kicad_sch", ".kicad_pro")


def _gen_hostile(rng):
    tool = rng.choice(["3d", "fab", "plot", "sch", "net", "bom", "lib", "jobset", "render", "upgrade"])
    bad = rng.choice(["unknown_opt", "wrong_type", "flag_injection", "newline", "nan", "huge", "neg",
                      "bad_format", "overwrite_source", "design_suffix", "missing_input", "bad_layer", "list"])
    return {"tool": tool, "bad": bad, "pick": rng.random()}


def test_hostile_options_are_refused_not_crashed(work):
    d = _design(work)
    before = _sources(d)
    src_out = {"overwrite_source": d["board"], "design_suffix": str(work / "x.kicad_sch")}

    def call(case):
        t, bad = case["tool"], case["bad"]
        out = src_out.get(bad)
        if t == "upgrade" and bad == "overwrite_source":
            out = d["schematic"]
        val = {"unknown_opt": "x", "wrong_type": ["a"], "flag_injection": "--output=C:/x", "newline": "a\nb",
               "nan": float("nan"), "huge": 1e12, "neg": -3, "list": [1, 2], "bad_layer": "Nope.Cu"}.get(bad, "x")
        brd = d["board"] if bad != "missing_input" else str(work / "nope.kicad_pcb")
        sch = d["schematic"] if bad != "missing_input" else str(work / "nope.kicad_sch")
        fmt_bad = bad == "bad_format"
        if t == "3d":
            kw = {"min_distance_mm": val} if bad in ("nan", "huge", "neg", "wrong_type") else \
                {"component_filter": val} if bad in ("flag_injection", "newline", "list") else {}
            if bad == "unknown_opt":
                kw = {"options": {"no_such_option": True}}
            return exports.export_3d(brd, format="exe" if fmt_bad else "stl", output=out, board_only=True, **kw)
        if t == "fab":
            opts = {"precision": val} if bad in ("nan", "huge", "neg", "wrong_type", "list") else \
                {"bom_rev": val} if bad in ("flag_injection", "newline") else {"nope": 1} if bad == "unknown_opt" else {}
            return exports.export_fabrication(brd, "exe" if fmt_bad else "ipc2581", output=out, options=opts)
        if t == "plot":
            layers = [val] if bad in ("bad_layer", "flag_injection", "newline") else ["F.Cu"]
            opts = {"scale": val} if bad in ("nan", "huge", "neg", "wrong_type", "list") else \
                {"bogus": 1} if bad == "unknown_opt" else {}
            return exports.export_board_plot(brd, "exe" if fmt_bad else "svg", layers=layers, output=out,
                                             options=opts)
        if t == "sch":
            pages = [val] if bad in ("nan", "huge", "neg", "wrong_type", "list") else None
            opts = {"theme": val} if bad in ("flag_injection", "newline") else {"bogus": 1} if bad == "unknown_opt" else {}
            return exports.export_schematic(sch, "exe" if fmt_bad else "svg", pages=pages, output=out, options=opts)
        if t == "net":
            return exports.export_netlist(sch, "exe" if fmt_bad else "spice", output=out,
                                          variant=val if isinstance(val, str) and bad != "unknown_opt" else None)
        if t == "bom":
            kw = {"fields": val} if bad in ("flag_injection", "newline", "wrong_type", "list") else \
                {"field_delimiter": "\n"} if bad == "nan" else {}
            return exports.export_bom(sch, format="exe" if fmt_bad else "csv", output=out, **kw)
        if t == "lib":
            lib = str(work / "nope.pretty") if bad == "missing_input" else str(KICAD_SHARE / "symbols" / "Device.kicad_sym")
            item = val if isinstance(val, str) else ("R" if bad != "wrong_type" else val)
            return exports.export_library_svg(lib, item=item, output=out,
                                              options={"bogus": 1} if bad == "unknown_opt" else None)
        if t == "jobset":
            jobs = [{"type": "pcb_export_gerbers", "settings": val if bad == "wrong_type" else {}}]
            if bad == "unknown_opt":
                jobs = [{"type": "pcb_export_gerbers", "colour": 1}]
            if fmt_bad:
                jobs = [{"type": "exe"}]
            return exports.run_jobset(d["project"] if bad != "missing_input" else str(work / "n.kicad_pro"),
                                      jobs=jobs, output_dir=out or str(work / f"js_{bad}"))
        if t == "render":
            kw = {"width": val} if bad in ("nan", "huge", "neg", "wrong_type", "list") else \
                {"rotate": val} if bad in ("flag_injection", "newline", "bad_layer") else {}
            if fmt_bad:
                kw = {"side": "inside"}
            return exports.render_3d(brd, output=out, **kw)
        # upgrade: every case must carry its hostile value (a plain in-place upgrade rightly rewrites
        # the schematic, so a case that passed nothing hostile would only test the test)
        kw = {"output": out} if out else {}
        if bad in ("nan", "huge", "neg", "wrong_type", "list"):
            kw["force" if case["pick"] < 0.5 else "backup"] = val
        elif bad in ("flag_injection", "newline", "bad_layer"):
            kw["output"] = val
        elif bad == "unknown_opt":
            kw["bogus"] = 1
        path = str(work / "n.kicad_sch") if bad == "missing_input" else d["project"] if fmt_bad else sch
        return exports.upgrade_files(path, **kw)

    def f(case):
        try:
            call(case)
        finally:
            assert _sources(d) == before, f"{case} changed a design file"
            forget()

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(30))
    # the exact cases that must be refused, whatever the seeds drew
    for case in ({"tool": "fab", "bad": "overwrite_source"}, {"tool": "3d", "bad": "design_suffix"},
                 {"tool": "plot", "bad": "flag_injection"}, {"tool": "net", "bad": "overwrite_source"},
                 {"tool": "upgrade", "bad": "overwrite_source"}, {"tool": "upgrade", "bad": "flag_injection"}):
        try:
            call({**case, "pick": 0})
            raise AssertionError(f"{case} was not refused")
        except ValueError:
            pass
    assert _sources(d) == before


def test_a_binary_stl_is_measured_by_its_corners(work):
    """KiCad writes its STL as text; other programs write the binary kind. Catches: a triangle's normal read as a corner."""
    from kicad_mcp.output.exports import inspect_3d
    corners = [((0, 0, 0), (30, 0, 0), (30, 20, 0)), ((0, 0, 1.6), (30, 20, 1.6), (0, 20, 1.6))]
    f = Path(work) / "b.stl"
    f.write_bytes(b"\0" * 80 + struct.pack("<I", 2) + b"".join(struct.pack("<12fH", 0, 0, 99, *sum(t, ()), 0) for t in corners))
    got = inspect_3d(str(f), "stl")
    assert got["ok"] and got["triangles"] == 2 and all(abs(a - b) < 1e-4 for a, b in zip(got["size_mm"], (30, 20, 1.6))), got
