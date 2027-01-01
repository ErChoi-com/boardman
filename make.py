"""What fills this branch. Needs KiCad 10 (kicad-cli, and its Python for `check`), rsvg-convert and Pillow.

    python3 make.py check NAME [START.kicad_pcb]   KiCad's own check of each version of a board, written into its board.json
    python3 make.py draw NAME                      the pictures, from the copper as it lies in the files
    python3 make.py page                           README.md here and in each board's folder, from the board.json files

To add a board: make boards/NAME/ with board.json, LICENSE.txt and a folder for each version (agent, alone, boardman, freerouting)
that holds its KiCad files, then run the three. With START, errors that were there before any track was laid are not counted.
Check one board at a time: on a busy machine KiCad can name more places where the solder mask is bridged, and the count goes up.
"""
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOARDS = ROOT / "boards"
HERE = "https://github.com/ErChoi-com/boardman/tree/boards"
MAIN = "https://github.com/ErChoi-com/boardman"
WHO = {"agent": "Claude with boardman", "alone": "boardman alone", "boardman": "boardman", "freerouting": "Freerouting 2.6.0"}
# faults of a part's own drawing or its library, not of where it stands or how it is connected
NOT_LAYOUT = {"lib_footprint_issues", "lib_footprint_mismatch", "footprint_symbol_mismatch", "missing_footprint", "extra_footprint",
              "net_conflict", "duplicate_footprints", "silk_overlap", "silk_over_copper", "silk_edge_clearance", "text_height",
              "text_thickness", "courtyards_overlap", "malformed_courtyard", "missing_courtyard", "footprint_type_mismatch",
              "footprint", "padstack", "text_on_edge_cuts"}


def load(name):
    return json.loads((BOARDS / name / "board.json").read_text(encoding="utf-8"))


def save(name, d):
    (BOARDS / name / "board.json").write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def pcb_of(name, version):
    return next((BOARDS / name / version).glob("*.kicad_pcb"))


def drc(pcb):
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones", "-o", str(out), str(pcb)],
                       capture_output=True, check=True)
        return json.loads(out.read_text())


def check(name, start=None):
    import pcbnew
    d = load(name)
    key = lambda v: (v["type"], tuple(sorted(i.get("uuid", "") for i in v["items"])))
    before = Counter(key(v) for v in drc(start)["violations"]) if start else Counter()
    for version, v in d["versions"].items():
        pcb = pcb_of(name, version)
        r, was, errors = drc(pcb), before.copy(), Counter()
        for x in r["violations"]:
            if was[key(x)] > 0:
                was[key(x)] -= 1
            elif x["severity"] == "error" and not (start and x["type"] in NOT_LAYOUT):
                errors[x["type"]] += 1
        b = pcbnew.LoadBoard(str(pcb))
        vias = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
        tracks = [t for t in b.GetTracks() if t.Type() != pcbnew.PCB_VIA_T]
        v.update(open=len(r["unconnected_items"]), errors=sum(errors.values()), error_types=dict(errors),
                 track_mm=round(sum(t.GetLength() for t in tracks) / 1e6), vias=len(vias))
        box = b.GetBoardEdgesBoundingBox()
        d.update(size_mm=[round(box.GetWidth() / 1e6, 1), round(box.GetHeight() / 1e6, 1)], layers=b.GetCopperLayerCount(),
                 parts=sum(1 for f in b.GetFootprints() if len(f.Pads())))
        print(name, version, v["open"], "open", dict(errors), v["track_mm"], "mm", v["vias"], "vias")
    save(name, d)


def draw(name, width=1100):
    from PIL import Image, ImageChops
    d = load(name)
    for version in d["versions"]:
        pcb = pcb_of(name, version)
        inner = [f"In{i}.Cu" for i in range(1, d["layers"] - 1)]
        layers = inner[::-1] + ["B.Cu", "F.Cu", "Edge.Cuts"]
        with tempfile.TemporaryDirectory() as t:
            bare = Path(t) / "b.kicad_pcb"            # without its copper areas, which would hide the tracks
            subprocess.run([sys.executable, __file__, "bare", str(pcb), str(bare)], check=True, capture_output=True)
            w, h = d["size_mm"]
            px = width if w >= h else max(420, round(width * w / h))
            full = None
            for layer in layers:
                svg = Path(t) / f"b-{layer.replace('.', '_')}.svg"
                png = svg.with_suffix(".png")
                subprocess.run(["kicad-cli", "pcb", "export", "svg", "--mode-single", "-o", str(svg), "-l", layer, "--page-size-mode", "2",
                                "--exclude-drawing-sheet", "--black-and-white", "--drill-shape-opt", "0", str(bare)], check=True, capture_output=True)
                subprocess.run(["rsvg-convert", "-w", str(px * 2), "-b", "white", "-o", str(png), str(svg)], check=True)
                mask = ImageChops.invert(Image.open(png).convert("L"))
                full = full or Image.new("RGB", mask.size, (17, 24, 32))
                colour, strength = {"F.Cu": ((232, 140, 74), .95), "B.Cu": ((74, 144, 217), .9),
                                    "Edge.Cuts": ((235, 235, 235), 1)}.get(layer, ((92, 150, 112), .55))
                full.paste(Image.new("RGB", mask.size, colour), (0, 0), mask.point(lambda p, s=strength: int(p * s)))
            full.resize((px, round(px * full.height / full.width)), Image.LANCZOS).quantize(128).save(
                BOARDS / name / f"{version}.png", optimize=True)


def bare(src, dst):
    import pcbnew
    b = pcbnew.LoadBoard(src)
    for z in list(b.Zones()):
        b.Delete(z)
    for f in b.GetFootprints():
        for z in list(f.Zones()):
            f.Delete(z)
    pcbnew.SaveBoard(dst, b)


def count(v):
    return f"{v['open']} / {v['errors']}"


def one_page(name, d):
    size = " x ".join(f"{x:g}" for x in d["size_mm"])
    t = [f"# {d['title']}", "", d["what"], "", f"{size} mm, {d['layers']} copper layers, {d['parts']} parts. Never built.", "",
         "| Version | Open connections | Rule errors | Track | Vias | Time |", "|---|---:|---:|---:|---:|---:|"]
    for version, v in d["versions"].items():
        minutes = f"{v['minutes']:g} min" if "minutes" in v else "-"
        t.append(f"| [{WHO[version]}]({version}/) | {v['open']} | {v['errors']} | {v['track_mm']:,} mm | {v['vias']} | {minutes} |")
    t += ["", d["counted"], ""]
    t += [x + "\n" for x in d.get("notes", [])]
    for version in d["versions"]:
        t += [f"**{WHO[version]}**", "", f"![{d['title']}: the tracks by {WHO[version]}]({version}.png)", ""]
    t += ["Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.", "",
          "## Whose design it is", ""]
    if "source" in d:
        t += [f"- **Made by:** {d['maker']}", f"- **Original:** [{d['source_name']}]({d['source']})",
              f"- **Licence:** {d['licence']}, the text is in [LICENSE.txt](LICENSE.txt). {d['licence_from']}",
              f"- **These changed versions** are under the same licence and are found at {HERE}/boards/{name}",
              f"- **Changed on {d['date']}:** {d['changed']}", "",
              "The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty."]
    else:
        t += [d["own"]]
    (BOARDS / name / "README.md").write_text("\n".join(t).rstrip() + "\n", encoding="utf-8")


def page():
    text = (ROOT / "page.md").read_text(encoding="utf-8")
    boards = {p.parent.name: load(p.parent.name) for p in sorted(BOARDS.glob("*/board.json"))}
    for name, d in boards.items():
        one_page(name, d)
    for group in ("routed", "placed", "own"):
        rows = []
        chosen = sorted(((n, d) for n, d in boards.items() if d["group"] == group), key=lambda x: (x[1].get("order", 0), x[1].get("connections", x[1]["parts"])))
        for name, d in chosen:
            first = next(iter(d["versions"]))
            w, h = d["size_mm"]
            wide = round(min(170, 170 * w / h))
            pic = f'<a href="boards/{name}/"><img src="boards/{name}/{first}.png" width="{wide}" alt="{d["title"]}"></a>'
            size = " x ".join(f"{x:.0f}" for x in d["size_mm"]) + f" mm, {d['layers']} layers"
            size += f", {d['connections']} connections" if group == "routed" else f", {d['parts']} parts"
            by = f"<br>by {d['maker_short']}, {d['licence_short']}" if "maker" in d else ""
            about = f"**[{d['title']}](boards/{name}/)**<br>{d['short']}<br>{size}{by}"
            v = d["versions"]
            if group == "routed":
                rows.append(f"| {pic} | {about} | {count(v['boardman'])} | {d['first_run']} | {count(v['freerouting'])} |")
            elif "boardman" in v:                      # only its tracks were laid anew
                rows.append(f"| {pic} | {about} | - | {count(v['boardman'])}<br>tracks only |")
            else:
                rows.append(f"| {pic} | {about} | {count(v['agent']) if 'agent' in v else '-'} | {count(v['alone'])} |")
        text = text.replace(f"<!-- {group} -->", "\n".join(rows))
    text = text.replace("<!-- count -->", str(len(boards)))
    (ROOT / "README.md").write_text(text, encoding="utf-8")
    print(len(boards), "boards")


if __name__ == "__main__":
    {"check": check, "draw": draw, "page": page, "bare": bare}[sys.argv[1]](*sys.argv[2:])
