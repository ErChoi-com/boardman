"""The test bench's page: a small local web server (127.0.0.1 only) that draws the board from its PCB
and puts the bench's controls on the parts. Standard library only.

GET  /              the page (bench_ui/index.html)
GET  /board.svg     the board's top side: solder mask, copper, pads, silkscreen (from kicad-cli)
GET  /api/plan      the board's inputs and outputs, and where each part sits on the picture
GET  /api/state     what the board does now; ?since=<uart>:<count>,... returns UART text after that
POST /api/act       {"do": press|release|set|uart|run|pause|step|restart|speed|mips, ...}
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

UI = Path(__file__).with_name("bench_ui") / "index.html"
HOST = "127.0.0.1"
MAX_BODY = 64 * 1024
LAYERS = ("F.Cu", "F.Mask", "F.Silkscreen", "Edge.Cuts")
# colours of the picture: green mask over copper, gold pads, white silkscreen
COLOURS = {"F.Cu": "#2e7d3c", "F.Mask": "#d9b55a", "F.Silkscreen": "#f2f2ee", "Edge.Cuts": "#c9c08a"}
BOARD_FILL, HOLE = "#1f5f2c", "#151515"
_SERVERS: dict = {}


# ----------------------------------------------------------------------------- the board picture
def _svg_inner(text: str) -> tuple[str, list]:
    """The drawing inside a kicad-cli SVG (no title, desc or outer tag) and its viewBox."""
    m = re.search(r'viewBox="([\d.\s\-]+)"', text)
    vb = [float(v) for v in m.group(1).split()] if m else [0, 0, 0, 0]
    body = text[text.index(">", text.index("<svg")) + 1:text.rindex("</svg>")]
    body = re.sub(r"<title>.*?</title>|<desc>.*?</desc>", "", body, flags=re.S)
    return body, vb


def _recolour(body: str, colour: str, keep_white_as: str | None = None) -> str:
    def sub(m):
        c = m.group(0).upper()
        if keep_white_as and c == "#FFFFFF":
            return keep_white_as
        return colour
    return re.sub(r"#[0-9A-Fa-f]{6}\b", sub, body)


def board_picture(pcb: str, out_dir: str) -> dict:
    """Write out_dir/board.svg (the board's top side) and return {svg, width, height, parts}, parts
    {ref: {x, y, w, h, rot, side}} in the picture's millimetres (origin at its top-left)."""
    import pcbnew

    from ..app import cli
    out = Path(out_dir)
    tmp = Path(tempfile.mkdtemp(prefix="layers-", dir=out))
    try:
        cli("pcb", "export", "svg", "--mode-multi", "-o", str(tmp), "-l", ",".join(LAYERS), "--page-size-mode", "2",
            "--exclude-drawing-sheet", "--drill-shape-opt", "2", str(pcb))
        layers, vb = {}, None
        for layer in LAYERS:
            f = next(iter(sorted(tmp.glob(f"*-{layer.replace('.', '_')}.svg"))), None)
            if f is None:
                continue
            body, vb_l = _svg_inner(f.read_text(encoding="utf-8", errors="replace"))
            vb = vb or vb_l
            layers[layer] = body
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not layers or not vb:
        raise RuntimeError(f"kicad-cli drew no layers of {pcb}")
    board = pcbnew.LoadBoard(str(pcb))
    bb = board.GetBoardEdgesBoundingBox()
    ox = pcbnew.ToMM(bb.GetX()) + (pcbnew.ToMM(bb.GetWidth()) - vb[2]) / 2
    oy = pcbnew.ToMM(bb.GetY()) + (pcbnew.ToMM(bb.GetHeight()) - vb[3]) / 2
    outline = ""
    try:
        poly = pcbnew.SHAPE_POLY_SET()
        try:
            board.GetBoardPolygonOutlines(poly, True)
        except TypeError:
            board.GetBoardPolygonOutlines(poly)
        for i in range(poly.OutlineCount()):
            for chain in [poly.Outline(i)] + [poly.Hole(i, j) for j in range(poly.HoleCount(i))]:
                pts = [chain.CPoint(k) for k in range(chain.PointCount())]
                if pts:
                    outline += "M" + " L".join(f"{pcbnew.ToMM(p.x) - ox:.3f},{pcbnew.ToMM(p.y) - oy:.3f}"
                                               for p in pts) + " Z "
    except Exception:                   # noqa: BLE001  (no closed outline: the picture has no board fill)
        outline = ""
    parts = {}
    for fp in board.GetFootprints():
        try:
            box = fp.GetBoundingBox(False)
        except TypeError:
            box = fp.GetBoundingBox()
        pos = fp.GetPosition()
        parts[fp.GetReference()] = {
            "x": round(pcbnew.ToMM(pos.x) - ox, 3), "y": round(pcbnew.ToMM(pos.y) - oy, 3),
            "w": round(pcbnew.ToMM(box.GetWidth()), 3), "h": round(pcbnew.ToMM(box.GetHeight()), 3),
            "cx": round(pcbnew.ToMM(box.GetCenter().x) - ox, 3), "cy": round(pcbnew.ToMM(box.GetCenter().y) - oy, 3),
            "rot": round(fp.GetOrientationDegrees(), 1), "side": "bottom" if fp.IsFlipped() else "top"}
    w, h = vb[2], vb[3]
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.4f} {h:.4f}" width="{w:.4f}mm" height="{h:.4f}mm">']
    if outline:
        svg.append(f'<path d="{outline}" fill="{BOARD_FILL}" fill-rule="evenodd" stroke="none"/>')
    for layer in LAYERS:
        if layer in layers:
            white = HOLE if layer == "F.Cu" else None
            op = ' opacity="0.55"' if layer == "F.Cu" else ""
            svg.append(f'<g id="{layer.replace(".", "_")}"{op}>{_recolour(layers[layer], COLOURS[layer], white)}</g>')
    svg.append("</svg>")
    path = out / "board.svg"
    path.write_text("\n".join(svg), encoding="utf-8")
    return {"svg": str(path), "width": round(w, 3), "height": round(h, 3), "parts": parts}


# ----------------------------------------------------------------------------- the server
def _page_plan(bench) -> dict:
    p = bench.plan
    pic = getattr(bench, "picture", None)
    return {"mcu": p["mcu"], "mcu_part": p["mcu_part"], "cpu": p["cpu"], "board": Path(bench.schematic).stem,
            "vref": p["vref"], "buttons": p["buttons"], "leds": p["leds"], "rail_leds": p["rail_leds"],
            "loads": p["loads"], "analog": p["analog"], "sticks": p["sticks"], "digital": p["digital"],
            "uarts": p["firmware_uarts"] or p["uarts"], "all_uarts": p["uarts"], "usb_parts": p["usb_parts"], "usb": bool(p["usb"]),
            "not_simulated": p["not_simulated"], "pins": {k: {"net": v["net"], "function": v.get("function"), "usb": bool(v.get("usb"))}
                     for k, v in p["pins"].items()},
            "picture": {k: v for k, v in pic.items() if k != "svg"} if pic else None,
            "picture_error": getattr(bench, "picture_error", None)}


def _cursors(query: str) -> dict:
    """'usart1:120,usart2:0' -> {'usart1': 120, 'usart2': 0}"""
    cur = {}
    for item in filter(None, query.split(",")):
        name, _, n = item.partition(":")
        try:
            cur[name] = int(n)
        except ValueError:
            pass
    return cur


def _act(bench, a: dict) -> dict:
    do = a.get("do")
    if do == "press":
        bench.press(a["name"], True)
    elif do == "release":
        bench.press(a["name"], False)
    elif do == "set":
        for k, v in (a.get("values") or {a["name"]: a["value"]}).items():
            bench.set(k, v)
    elif do == "uart":
        bench.uart_write(a["uart"], str(a.get("text", "")))
    elif do == "pause":
        bench.pause()
    elif do == "run":
        bench.resume()
    elif do == "step":
        bench.pause()
        bench.run(float(a.get("seconds", 0.1)))
    elif do == "restart":
        bench.restart()
    elif do == "speed":
        bench.speed = max(0.0, float(a["value"]))
    elif do == "mips":
        bench.set_mips(float(a["value"]))
    else:
        raise ValueError(f"unknown action {do!r}")
    return {"ok": True}


def _handler(bench):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):   # quiet: the MCP server's stdout is the protocol
            pass

        def _send(self, code: int, body: bytes, kind: str):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("X-Frame-Options", "DENY")             # no framing by another site (clickjacking)
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

        def _host_ok(self) -> bool:
            """Only this server's own name: a page on another site that re-points its name at
            127.0.0.1 (DNS rebinding) sends its own name here, and is refused."""
            port = self.server.server_port
            if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return True
            self._json({"error": "wrong host"}, 403)
            return False

        def do_GET(self):
            if not self._host_ok():
                return
            u = urlparse(self.path)
            try:
                if u.path in ("/", "/index.html"):
                    self._send(200, UI.read_bytes(), "text/html; charset=utf-8")
                elif u.path == "/board.svg":
                    pic = getattr(bench, "picture", None)
                    if not pic:
                        self._send(404, b"no board picture", "text/plain")
                    else:
                        self._send(200, Path(pic["svg"]).read_bytes(), "image/svg+xml")
                elif u.path == "/api/plan":
                    self._json(_page_plan(bench))
                elif u.path == "/api/state":
                    s = bench.state()
                    s["uart"], s["uart_total"] = bench.uart_since(_cursors(parse_qs(u.query).get("since", [""])[0]))
                    self._json(s)
                else:
                    self._send(404, b"not found", "text/plain")
            except Exception as e:      # noqa: BLE001  (an error on the page, not a dead server)
                self._json({"error": str(e)}, 500)

        def do_POST(self):
            if not self._host_ok():
                return
            if urlparse(self.path).path != "/api/act":
                return self._send(404, b"not found", "text/plain")
            # the page is same-origin; refuse requests a web page on another origin could forge
            origin = self.headers.get("Origin")
            if origin and not re.match(rf"^http://(127\.0\.0\.1|localhost):{self.server.server_port}$", origin):
                return self._json({"error": "cross-origin request refused"}, 403)
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self._json({"error": "send application/json"}, 415)
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY:
                return self._json({"error": "give a Content-Length up to 64 KiB"}, 413)
            try:
                a = json.loads(self.rfile.read(n) or b"{}")
                self._json(_act(bench, a))
            except (KeyError, ValueError, TypeError) as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:      # noqa: BLE001
                self._json({"error": str(e)}, 500)
    return H


def serve(bench, port: int = 0) -> str:
    """Start the page for a bench (a thread in this process); returns its url."""
    if bench.pcb and not getattr(bench, "picture", None):
        try:
            bench.picture = board_picture(bench.pcb, str(bench.dir))
        except Exception as e:          # noqa: BLE001  (the page still works without the board drawing)
            bench.picture, bench.picture_error = None, f"no board picture: {e}"
    srv = ThreadingHTTPServer((HOST, port), _handler(bench))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="bench-web", daemon=True).start()
    _SERVERS[id(bench)] = srv
    return f"http://{HOST}:{srv.server_port}/"


def stop(bench):
    srv = _SERVERS.pop(id(bench), None)
    if srv:
        srv.shutdown()
        srv.server_close()
