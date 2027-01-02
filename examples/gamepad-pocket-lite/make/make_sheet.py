"""The soldering sheet: one page with the board's picture and the steps.    python make_sheet.py BOARD_TOP.png SHEET.pdf      (needs reportlab and Pillow)

BOARD_TOP.png: kicad-cli pcb render --side top --background transparent -w 3000 --height 1900"""
import io
import os
import sys

from PIL import Image, ImageChops
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Frame, Paragraph

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../design"))
from shape import BOARD_W, BUTTONS, HALL_L, HALL_R, INSET, L, PLACE, R, RADIO, H  # noqa: E402

INK, GREY, RED = HexColor("#1f2937"), HexColor("#6b7280"), HexColor("#b91c1c")
COLOUR = {1: "#7c3aed", 2: "#0891b2", 3: "#2563eb", 4: "#ea580c", 5: "#15803d", 6: "#b91c1c"}
STEPS = [
    ("", "First, the radio board's program", "While it is still loose. Plug it into a computer and touch RST to GND twice within half a second: a drive shows up. Open INFO_UF2.TXT on it. If it says "
        "S140 <b>6</b>, copy <b>zephyr.uf2</b> onto the drive; if S140 <b>7</b>, copy <b>zephyr-s140-7.uf2</b>. The computer should now see a gamepad, <b>Boardman Pad</b>. Then plug the board into a phone "
        "<b>charger</b>, not a computer: a phone's Bluetooth should find Boardman Pad. If either fails, try the other radio board."),
    ("1", "U8, the switch chip: 16 legs", "The dot on the chip goes to the small triangle on the board. Tack one corner, check that it sits straight, then the rest. A bridge comes off with flux and a clean tip."),
    ("2", "U5 and U6, the triggers' sensors: 3 legs each", "They fit one way only. Keep them flat."),
    ("3", "The 13 switches: 4 legs each", "Any way round that fits the pads. Press them flat while you solder the first leg, or the buttons will rub."),
    ("4a", "Measure before the radio board goes on", "Meter on ohms, at the radio board's holes. The right-hand row is, from the top: <b>B+, RAW, GND, RST, VCC</b>. Neither B+ nor VCC may be a short to GND. They may start low and climb."),
    ("4b", "U3, the radio board: 25 pins", "A strip of thin tape on our board first. Radio board chip side up, its USB socket over the notch, flat on ours. With pliers, pull the pin for <b>RAW</b> out of its strip: that hole stays empty. "
        "Put the two pin strips in from above, long ends down, plastic on top. Solder underneath. Pull the plastic off, solder on top. Then <b>cut the pins to 1 mm, above and below</b>, and file them smooth: "
        "the battery lies right over them. Wear glasses, the ends fly."),
    ("5a", "The motors: 2 wires each", "To <b>L MOTOR</b> and <b>R MOTOR</b>, either way round. Leave 6 cm of wire: later they go into the two rings in the front shell."),
    ("5b", "Try it on USB, with no battery", "Both sticks in their plugs. VCC to GND should read 3.2 to 3.4 V, and a computer should see a gamepad. Press everything once. A drive instead of a gamepad: look for a bridge at the Home "
        "switch. Then teach it its sticks: cable out, <b>hold d-pad right while the cable goes in</b>, the light stays on; push each stick right, let go, push it up, let go."),
    ("6", "Last, the battery: 2 wires", "<b>USB out.</b> Cut its plug off <b>one wire at a time</b> and keep the bare ends apart. Check with the meter which wire is plus. Minus to <b>-</b>, then plus to <b>+</b> (the square pad). "
        "From now on the board is live: no loose metal near it, and before any repair take plus off first. Keep the wires out of the patch marked <b>no metal here</b>."),
]


def main(top, sheet):
    w, h = letter
    c = canvas.Canvas(sheet, pagesize=letter)
    c.setTitle("Soldering sheet: pocket gamepad")
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(36, h - 42, "Pocket gamepad: what to solder, in this order")
    c.setFont("Helvetica", 9.5)
    c.setFillColor(GREY)
    c.drawString(36, h - 57, "The factory has fitted every small part and the two stick plugs. 130 joints are left. Fine tip, 330 °C, flux, thin solder.")
    pic = Image.open(top).convert("RGBA")
    pic = pic.crop(pic.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox())
    wide, x0 = w - 72, 36
    k = wide / BOARD_W
    high = wide * pic.height / pic.width
    y0 = h - 70 - high
    page = Image.new("RGB", pic.size, "white")
    page.paste(ImageChops.add(pic.convert("RGB"), Image.new("RGB", pic.size, (38, 38, 38))), mask=pic.getchannel("A"))
    buf = io.BytesIO()
    page.save(buf, "JPEG", quality=88)
    c.drawImage(ImageReader(buf), x0, y0, wide, high)
    low = H / 2 - INSET                    # the board's lower edge, from its middle

    def at(x, y):
        return x0 + (x + BOARD_W / 2) * k, y0 + (y + low) * k

    def ring(x, y, n, rw, rh, tag=True):
        px, py = at(x, y)
        c.setStrokeColor(HexColor(COLOUR[n]))
        c.setLineWidth(2)
        c.roundRect(px - rw * k / 2, py - rh * k / 2, rw * k, rh * k, 5)
        if tag:
            c.setFillColor(HexColor(COLOUR[n]))
            c.circle(px - rw * k / 2, py + rh * k / 2, 7.5, stroke=0, fill=1)
            c.setFillColor(white)
            c.setFont("Helvetica-Bold", 9.5)
            c.drawCentredString(px - rw * k / 2, py + rh * k / 2 - 3.3, str(n))

    ring(*PLACE["U8"][:2], 1, 8.5, 11.5)
    for p in (HALL_L, HALL_R):
        ring(*p, 2, 6.2, 5.0)
    for p in [*BUTTONS.values(), L, R]:
        ring(*p, 3, 8.4, 7.2)
    ring(RADIO[0], RADIO[1], 4, 18.6, 33.0)
    ring(PLACE["M3"][0] + 1.8, PLACE["M3"][1], 5, 8, 4.5)
    ring(PLACE["M4"][0] - 1.8, PLACE["M4"][1], 5, 8, 4.5)
    ring(PLACE["J2"][0] + 1.0, PLACE["J2"][1] + 1.8, 6, 7, 7.5)

    head = ParagraphStyle("t", fontName="Helvetica", fontSize=9.1, leading=10.9, textColor=INK, alignment=TA_LEFT, spaceAfter=5.5, leftIndent=17)
    flow = [Paragraph(f'<font color="{COLOUR.get(int(n[0]) if n else 0, "#1f2937")}"><b>{(n + ".  " if n else "") + title}.</b></font> {text}', head) for n, title, text in STEPS]
    col, gap = (w - 72 - 14) / 2, 14
    for i in (0, 1):
        Frame(36 + i * (col + gap), 52, col, y0 - 58, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0).addFromList(flow, c)
    if flow:
        raise SystemExit(f"{len(flow)} steps don't fit on the page")
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 9.3)
    c.drawString(36, 39, "Never solder with the battery connected, never let its two wires touch, and stop if it gets warm or swells.")
    c.setFillColor(GREY)
    c.setFont("Helvetica", 8.3)
    c.drawString(36, 27, "Leave empty: the three screw holes and the two RESET holes (joined twice, they bring the radio board's drive back). The case: see the README.")
    c.save()


if __name__ == "__main__":
    main(*sys.argv[1:])
