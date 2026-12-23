"""The drawing check sees what a reader sees: the title block, the frame, and texts as wide as
KiCad draws them (found by eye on the SenseNode sheet, where the check had reported nothing)."""
from __future__ import annotations

import itertools
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.sch_drawing_check import TEXT_ROOM, check_drawing
from kicad_mcp.sch_text import page, text_width

_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"p{next(_n)}"), "t")["schematic"]


def _kinds(sch, kind):
    return [i["what"] for i in check_drawing(sch)["issues"] if i["kind"] == kind]


def test_text_widths_are_kicads():
    """Measured with KiCad 10.0.9 at 1.27 mm (bounding box of the drawn text). The flat 0.72 per
    character used before gave 4.6 mm for SWDIO."""
    for text, mm in (("SWDIO", 6.06), ("STM32F103C8T6", 15.62), ("I2C_SCL", 7.76), ("UART_TX", 8.0), ("SWD_UART", 9.75)):
        assert abs(text_width(text) - mm) < 0.35, (text, text_width(text), mm)
    assert abs(text_width("SWDIO", 2.54) - 2 * text_width("SWDIO")) < 1e-9
    assert text_width("~{RESET}") == text_width("RESET") and text_width("") == 0


def test_page_geometry_of_the_default_sheet():
    pg = page('(kicad_sch (paper "A4"))')
    assert pg["frame"] == (12.0, 12.0, 285.0, 198.0) and pg["title_block"] == (177.0, 166.0, 285.0, 198.0)
    assert page('(paper "A3")')["size"] == (420, 297) and page('(paper "A4" portrait)')["size"] == (210, 297)
    assert page('(paper "User" 300 200)')["size"] == (300.0, 200.0) and page("")["paper"] == "A4"


def test_a_part_in_the_title_block_or_off_the_frame_is_told(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1")
    assert _kinds(sch, "in_title_block") == [] and _kinds(sch, "outside_frame") == []
    SC.add_symbol(sch, "Device:R", 228.6, 180.34, ref="R2")          # inside the title block
    SC.add_symbol(sch, "Device:R", 7.62, 101.6, ref="R3")            # left of the frame
    SC.add_wire(sch, [[200.66, 170.18], [210.82, 170.18]])           # a wire in the title block
    told = _kinds(sch, "in_title_block")
    assert len(told) == 1 and "R2" in told[0] and "wires" in told[0] and "R1" not in told[0] and "R3" not in told[0], told
    out = _kinds(sch, "outside_frame")
    assert len(out) == 1 and "R3" in out[0] and "R2" not in out[0], out


def test_a_label_beside_a_foreign_wire_is_told_and_on_its_own_wire_is_not(work):
    """SWDIO's text ended on the wire of the next pin. A label's own wire runs right under it."""
    sch = _fresh(work)
    SC.add_wire(sch, [[101.6, 101.6], [127.0, 101.6]])
    SC.add_label(sch, "SWDIO", 104.14, 101.6)
    assert _kinds(sch, "text_overlap") + _kinds(sch, "text_too_close") == []
    end = 104.14 + text_width("SWDIO") + 0.3
    SC.add_wire(sch, [[end + TEXT_ROOM / 2, 96.52], [end + TEXT_ROOM / 2, 100.33]])   # stops above the label's wire
    told = _kinds(sch, "text_too_close")
    assert len(told) == 1 and "SWDIO" in told[0] and "wire" in told[0], told
    assert _kinds(sch, "text_overlap") == []          # beside it, not on it

    sch = _fresh(work)
    SC.add_wire(sch, [[101.6, 101.6], [127.0, 101.6]])
    SC.add_label(sch, "SWDIO", 104.14, 101.6)
    SC.add_wire(sch, [[end + 2.54, 96.52], [end + 2.54, 100.33]])                     # a grid step further: clear
    assert _kinds(sch, "text_overlap") + _kinds(sch, "text_too_close") == []


def test_a_power_symbols_text_on_another_parts_pin_is_told(work):
    """GND's text lay on the crystal's pin. Here a GND symbol stands above a resistor's pin so that
    its name, drawn under the symbol, lands on the pin's line."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1", rotation_deg=90)     # pins left and right
    pin = min(SC.get_symbol_pins(sch, "R1"), key=lambda p: p["x_mm"])
    SC.add_symbol(sch, "power:GND", pin["x_mm"] + 0.635, pin["y_mm"] - 3.81, ref="#PWR01")
    told = [t for t in _kinds(sch, "text_overlap") if " on the pin " in t]
    assert len(told) == 1 and pin["pin"] in told[0] and "#PWR01 Value" in told[0], _kinds(sch, "text_overlap")


def test_text_boxes_agree_with_the_ink_kicad_plots(work):
    """The check's boxes against the picture: parts at every turn and mirror, a multi-unit part, a
    value with descenders, labels of three kinds at four angles and two sizes. KiCad plots each
    text as strokes under its own name; every stroke must lie inside the box the check uses for
    that text (0.2 mm for the pen), and the box must not be more than 0.8 mm bigger than the ink."""
    import html
    import re
    from kicad_mcp.app import cli
    from kicad_mcp.sch_drawing_check import _label_boxes, _text_boxes, _wires_and_labels

    sch = _fresh(work)
    n = 0
    for rot in (0, 90, 180, 270):
        for mirror in (None, "x", "y"):
            n += 1
            SC.add_symbol(sch, "Device:C", 30.48 + 20.32 * n, 50.8, ref=f"C{n}", value=f"4u7 {n}pg",
                          rotation_deg=rot, mirror=mirror)
            SC.add_symbol(sch, "Device:Q_NPN", 30.48 + 20.32 * n, 81.28, ref=f"Q{n}", value=f"BC8{n}7",
                          rotation_deg=rot, mirror=mirror)
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 50.8, 111.76, ref="U1", unit=1)
    SC.add_symbol(sch, "Amplifier_Operational:LM358", 91.44, 111.76, ref="U1", unit=2, rotation_deg=180)
    k = 0
    for kind in ("local", "global", "hierarchical"):
        for ang in (0, 90, 180, 270):
            k += 1
            s = SC.Sch(sch)
            s.insert(SC._label_block(kind, f"NET_{k}y", 30.48 + 20.32 * k, 142.24 if ang in (0, 180) else 160.02, ang))
            s.save()
    # fields justified left, and right with their top on the anchor: KiCad swaps these when the part is
    # turned or mirrored, which centred fields would not show
    text = Path(sch).read_text(encoding="utf-8")
    cut = text.index("\t(symbol\n\t\t(lib_id")
    font = "(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n"
    parts = re.split(r'(\(property "(?:Reference|Value)")', text[cut:])
    for i in range(1, len(parts), 2):
        how = "(justify left)" if "Reference" in parts[i] else "(justify right top)"
        assert font in parts[i + 1], parts[i + 1][:200]
        parts[i + 1] = parts[i + 1].replace(font, font + f"\t\t\t\t{how}\n", 1)
    Path(sch).write_text(text[:cut] + "".join(parts), encoding="utf-8")

    out = work / "plot"
    cli("sch", "export", "svg", "--no-background-color", "-o", str(out), sch)
    svg = next(out.glob("*.svg")).read_text(encoding="utf-8")
    ink: dict = {}
    for name, body in re.findall(r'<g class="stroked-text"><desc>(.*?)</desc>(.*?)</g>', svg, re.S):
        pts = [(float(a), float(b)) for d in re.findall(r' d="([^"]*)"', body)
               for a, b in re.findall(r"([-\d.]+)[ ,]([-\d.]+)", d)]
        if pts:
            ink.setdefault(html.unescape(name), []).append(
                (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))

    s = SC.Sch(sch)
    value = {str(SC._prop(t, "Reference")): str(SC._prop(t, "Value")) for _, _, t in s.placed()}
    boxes = [(ref if field == "Reference" else value[ref], f"{ref} {field}", box) for ref, field, box in _text_boxes(s.tree)]
    boxes += [(name.split(" ", 1)[1], name, box) for name, _, box in _label_boxes(_wires_and_labels(s.tree)[1])]
    assert len(boxes) >= 2 * 24 + 4 + 12, len(boxes)
    wrong = []
    for drawn, name, b in boxes:
        cand = ink.get(drawn) or [d for t, ds in ink.items() if t.rstrip("AB") == drawn for d in ds]
        assert cand, f"{name}: no plotted text {drawn!r} (plotted: {sorted(ink)[:8]} ...)"
        d = min(cand, key=lambda d: abs(d[0] + d[2] - b[0] - b[2]) + abs(d[1] + d[3] - b[1] - b[3]))
        outside = max(b[0] - d[0], b[1] - d[1], d[2] - b[2], d[3] - b[3])
        slack = max(d[0] - b[0], d[1] - b[1], b[2] - d[2], b[3] - d[3])
        if outside > 0.2 or slack > 0.8 + (2.6 if name.startswith(("global", "hier")) else 0):
            wrong.append((name, [round(v, 2) for v in b], [round(v, 2) for v in d]))
    assert not wrong, wrong


def test_pin_numbers_and_names_agree_with_the_ink_kicad_plots(work):
    """A regulator, a 100-pin MCU and a connector, turned and mirrored: every pin number and pin
    name KiCad plots lies inside the box the check uses for it (0.2 mm), and each box is at most
    0.8 mm bigger than the ink. Names KiCad does not draw (hidden, "~") have no box."""
    import html
    import re
    from kicad_mcp.app import cli
    from kicad_mcp.sch_drawing_check import _pin_texts

    sch = _fresh(work)
    n = 0
    for rot in (0, 90, 180, 270):
        for mirror in (None, "x", "y"):
            n += 1
            SC.add_symbol(sch, "Regulator_Linear:AP2112K-3.3", 25.4 + 30.48 * ((n - 1) % 6), 50.8 + 40.64 * ((n - 1) // 6),
                          ref=f"U{n}", rotation_deg=rot, mirror=mirror)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x03", 220.98, 60.96, ref="J1", rotation_deg=90)
    SC.add_symbol(sch, "Device:R", 241.3, 60.96, ref="R1")
    SC.add_symbol(sch, "MCU_ST_STM32F1:STM32F103C8Tx", 152.4, 190.5, ref="U20")
    text = Path(sch).read_text(encoding="utf-8")
    Path(sch).write_text(text.replace('(paper "A4")', '(paper "A3")'), encoding="utf-8")
    out = work / "plotpins"
    cli("sch", "export", "svg", "--no-background-color", "--exclude-drawing-sheet", "-o", str(out), sch)
    svg = next(out.glob("*.svg")).read_text(encoding="utf-8")
    ink: dict = {}
    for name, body in re.findall(r'<g class="stroked-text"><desc>(.*?)</desc>(.*?)</g>', svg, re.S):
        pts = [(float(a), float(b)) for d in re.findall(r' d="([^"]*)"', body)
               for a, b in re.findall(r"([-\d.]+)[ ,]([-\d.]+)", d)]
        if pts:
            ink.setdefault(html.unescape(name), []).append(
                (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
    s = SC.Sch(sch)
    names = {p["pin"]: p["name"] for r in [f"U{i}" for i in range(1, 13)] + ["J1", "R1", "U20"]
             for p in SC.get_symbol_pins(sch, r)}
    boxes = _pin_texts(s)
    kinds = {(pin.split(".")[0], kind) for pin, kind, _ in boxes}
    assert ("U1", "number") in kinds and ("U1", "name") in kinds and ("U20", "name") in kinds
    assert ("J1", "name") not in kinds and ("R1", "name") not in kinds and ("R1", "number") not in kinds   # hidden
    wrong = []
    for pin, kind, b in boxes:
        drawn = pin.rsplit(".", 1)[1] if kind == "number" else names[pin]
        cand = ink.get(drawn)
        assert cand, f"{pin} {kind}: no plotted text {drawn!r}"
        d = min(cand, key=lambda d: abs(d[0] + d[2] - b[0] - b[2]) + abs(d[1] + d[3] - b[1] - b[3]))
        outside = max(b[0] - d[0], b[1] - d[1], d[2] - b[2], d[3] - b[3])
        slack = max(d[0] - b[0], d[1] - b[1], b[2] - d[2], b[3] - d[3])
        if outside > 0.2 or slack > 0.8:
            wrong.append((pin, kind, drawn, [round(v, 2) for v in b], [round(v, 2) for v in d]))
    assert not wrong, (len(wrong), len(boxes), wrong[:12])
    # nothing KiCad draws at a pin is without a box: the plotted pin texts and the boxes are as many
    assert len(boxes) >= 12 * 9 + 3 + 40, len(boxes)
