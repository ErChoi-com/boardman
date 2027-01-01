"""bench_open, bench and bench_close: the test bench as tools, and `python -m kicad_mcp.bench`. bench.py runs the board,
bench_desk.py holds the page's elements and the circuit run beside it, bench_web.py serves the page."""
from __future__ import annotations

import itertools
import subprocess
import time

from ..answer import first
from ..app import mcp
from .bench import _BENCHES, DEFAULT_MIPS, Bench, find_files, make_bench
from .bench_desk import CIRCUIT, Desk
from .bench_layout import addresses
from .bench_web import serve, stop

_IDS = itertools.count(1)
CIRCUIT_WALL_S = 45.0           # wall time one call may wait for the circuit; it computes on after that


def controls(b: Bench) -> dict:
    p = b.plan
    return {"buttons": [f"{x['id']} ({x['label']}, {x['pin']})" for x in p["buttons"]],
            "analog": [f"{a['net']} ({a['pin']}, 0..{p['vref']} V)" for a in p["analog"]],
            "sticks": [f"{s['part']}: x={s['x']} y={s['y']}" + (f" press={s['press']}" if s["press"] else "")
                       for s in p["sticks"]],
            "pins": [f"{d['net']} ({d['pin']})" for d in p["digital"]],
            "uarts": p["firmware_uarts"] or p["uarts"]}


@mcp.tool()
def bench_open(path: str, elf: str, firmware: str | None = None, pcb: str | None = None, mcu: str | None = None,
               run: bool = True, open_browser: bool = True, port: int = 0, mips: float = DEFAULT_MIPS,
               usbip: int | None = None, chips: str | list[str] | None = None, peer: str | dict | None = None) -> dict:
    """Start an interactive test bench: the firmware ELF running live on this board, and a page (url, on this computer only)
    with controls and displays chosen from what the board has and the program does: buttons, sticks, sensors' readings,
    gauges, displays, serial text, plots. The user arranges them there, you with bench(elements=...); they are kept in
    bench.json beside the board. On the page and with bench(mode='circuit') the same firmware runs with the board's real
    circuit instead of ideal inputs, somewhat slower. "Look inside" on the page shows step by step what a press sets off in the circuit,
    the chip and the firmware's source (build it with -g).
    path: the board folder or its .kicad_sch; firmware: its pin file (default pins.json beside the ELF). chips: chip.json of
    the user's own chips on the board. usbip: a port (0: a free one, 3240 is the standard) that offers the board's USB device to this
    Linux PC in place of the simulated host: `usbip attach -r 127.0.0.1 -b 1-1` plugs it in.
    peer: a second device on the same air, for a chip with a simulated radio, as run_firmware's: "ble_hid_host" is a computer that connects to a
    Bluetooth gamepad, keyboard or mouse.
    Returns id (for bench), url, the elements on the page, the controls and what the simulator can't show."""
    sch, pcb, firmware = find_files(path, elf, firmware, pcb)
    b = make_bench(sch, elf, firmware, pcb, mcu, mips, chips=chips, peer=peer)
    bid = f"b{next(_IDS)}"
    _BENCHES[bid] = b
    try:
        url = serve(b, port=port, look=run)
        if usbip is not None:
            b.usbip(usbip)
    except Exception:
        stop(b)
        b.close()
        _BENCHES.pop(bid, None)
        raise
    if run:
        b.resume()
    if open_browser:
        _open_browser(url)
    return {"id": bid, "url": url, "mcu": f"{b.plan['mcu']} ({b.plan['mcu_part']})", "controls": controls(b),
            "outputs": {"leds": [d["id"] for d in b.plan["leds"]] + [d["ref"] for d in b.plan["rail_leds"]],
                        "loads": [f"{d['ref']} ({d['kind']}, from {d['pin']} via {d['via']})" for d in b.plan["loads"]],
                        "uarts": b.plan["firmware_uarts"] or b.plan["uarts"]},
            "elements": [f"{e['id']}: {e['title']}" for e in b.desk.layout.elements],
            "elements_from": str(b.desk.layout.file) if b.desk.layout.saved else "suggested for this board and program",
            "not_simulated": b.plan["not_simulated"], "running": run, "dir": str(b.dir),
            **({"usbip_port": b.usbip_port} if b.usbip_port else {})}


def _open_browser(url: str):
    """Open the page in the user's browser, in a child process whose output goes nowhere: a browser
    started from here would otherwise print into the MCP server's stdout, which is the protocol."""
    import sys
    try:
        subprocess.Popen([sys.executable, "-c", "import sys, webbrowser; webbrowser.open(sys.argv[1])", url],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:                     # no browser to open: the url is returned
        pass


def _bench(bid: str) -> Bench:
    if bid not in _BENCHES:
        raise KeyError(f"no open bench {bid!r}; open: {', '.join(_BENCHES) or 'none'}")
    return _BENCHES[bid]


@mcp.tool()
def bench(id: str, press: list[str] | None = None, release: list[str] | None = None, set: dict | None = None,
          uart: dict | None = None, usb: str | None = None, cable: bool | None = None, peer: str | None = None, run_s: float | None = None, pause: bool | None = None,
          restart: bool = False, mode: str | None = None, elements: list[dict] | None = None, show: str | None = None, close: bool = False) -> dict:
    """Drive an open bench and read it back. press / release: buttons (ref, net or label: 'SW5', 'A') or
    switch pins; set: {input: value}, an analog net to volts, a pin to 'high' / 'low' / 'auto', a button to true / false, or any
    address of show='joins': 'part:U2/Temperature': 30, 'var:gain:f32': 2, 'turn:EN1': 3, or a generator on an input:
    'input:SENSE': {'wave': 'sine', 'hz': 2, 'low': 0, 'high': 3}; uart: {name: text} typed into a UART; usb: a HID output report from
    the simulated USB host, as hex bytes ('80'); cable: false pulls the USB cable out, true plugs it in (nRF52840, nRF52833: in from the start unless there is a second device); peer: a line for the second device ('out 2 50ff' sends output report 2 over the air); run_s: seconds of board time to run first; pause: true stops the free run, false starts it;
    restart: power-cycle the board first, loading the ELF again (after a rebuild), inputs kept.
    mode: 'circuit' goes on with the board's real circuit, from the firmware's reset with the inputs as they are: compiled first (engine in the
    answer says how far it was from ngspice in a trial), then a second takes a few; 'exact' does it with ngspice itself (a second takes about
    half a minute, many minutes while a PWM drives a motor); 'live' goes back.
    elements: change the page, all steps or none: [{'add': {'kind': 'gauge', 'title': 'Speed', 'bind': {'value': 'print:usart1/rpm'},
    'props': {'max': 3000, 'unit': 'rpm'}}}, {'change': 'gauge1', 'at': [0, 0, 6, 4]}, {'remove': 'pins1'}, {'undo': true}]; at is
    [column of 24, row, columns, rows]. show: 'elements' (the page as it is), 'kinds' (what can be added, with settings), 'joins' (addresses).
    Returns the board's state: pins (mode, level, pull, PWM duty), leds, loads, buttons, analog, usb, peer (the second device: connected, its last report), noticed (what the firmware used
    that isn't simulated) and the UART output since the last call; in the circuit, volts and milliamps [last, least, most in the last
    step]. close: stop the bench and its page."""
    if close:
        return bench_close(id)
    b = _bench(id)
    desk = b.desk
    if mode is not None:
        desk.switch(mode)
    if restart:
        desk.restart()
    if elements:
        touched = desk.edit(elements)
        if not (show or press or release or set or uart or usb or cable is not None or peer or run_s):
            now = {e["id"]: e for e in desk.layout.elements}
            return {"changed": [now.get(i, {"id": i, "removed": True}) for i in touched], "saved_in": str(desk.layout.file), **_wrong(desk)}
    if show:
        return _show(desk, show)
    for names, down in ((press, True), (release, False)):
        for n in names or []:
            desk.press(n, down)
    for k, v in (set or {}).items():
        if k == "supply" or ":" in k:
            desk.give({k: v})
        else:
            desk.set(k, v)
    here = desk.here.bench
    for u, text in (uart or {}).items():
        here.uart_write(u, str(text))
    if cable is not None:
        here.cable(cable)
    if usb is not None:
        here.usb_report(usb)
    if peer is not None:
        here.peer_say(peer)
    if desk.mode == CIRCUIT:
        return _circuit(desk, run_s, pause)
    if pause is True:
        b.pause()
    elif pause is False:
        b.resume()
    s = b.run(run_s) if run_s else b.state()
    new, b._tool_cursor = b.uart_since(getattr(b, "_tool_cursor", {}))
    s = dict(s)
    s.pop("uart_total", None)
    s["uart"] = new
    return s


def _circuit(desk: Desk, run_s: float | None, pause: bool | None) -> dict:
    run = desk.circuit
    if run_s:
        desk.play(run_s)
    elif pause is False:
        desk.play()
    elif pause:
        desk.pause()
    end = time.monotonic() + CIRCUIT_WALL_S
    while time.monotonic() < end and (run.state in ("starting", "compiling") or run_s and run.state != "failed" and run.left >= run.cosim.slice / 2):
        time.sleep(0.05)
    if run.state == "failed":
        raise RuntimeError(f"the circuit can't run: {run.error}")
    if run.state in ("starting", "compiling"):
        return {"mode": CIRCUIT, "starting": True, "next": "call again in a few seconds"}
    s, c = desk.signals[CIRCUIT], run.cosim
    b = c.bench
    new, desk._tool_cursor = b.uart_since(getattr(desk, "_tool_cursor", {}))
    rails = [f"volts:{n}" for n in c.board.rails] + [f"input:{a['net']}" for a in desk.bench.plan["analog"]]
    joined = [a for a in desk.joined() if not a.startswith(("text:", "screen:"))]
    volts, amps = s.read(rails), s.read([f"amps:{n}" for n in c.board.currents])
    out = {"mode": CIRCUIT, "t": round(run.t, 6), "volts": {a.partition(":")[2]: v for a, v in volts.items()},
           "milliamps": {a[5:]: [round(x * 1e3, 4) for x in v] for a, v in amps.items()},
           "elements_show": {a: v for a, v in s.read(joined).items() if a not in volts and a not in amps},
           "uart": new, "engine": {k: v for k, v in run.engine.items() if v and k in ("engine", "why_exact", "error")},
           "noticed": list(dict.fromkeys([*b.errors, *b.state().get("noticed", [])]))}
    if run.pace:
        out["wall_s_per_second"] = round(run.pace, 1)
    if run_s and run.left >= c.slice / 2:
        out["still_running"] = f"{run.left:.4g} s of circuit time are left: call again without run_s to see how it stands"
    return out


def _wrong(desk: Desk) -> dict:
    """What is joined to nothing, so that nobody thinks an element works that can't."""
    bad = {a: d["wrong"] for a, d in desk.describe().items() if "wrong" in d}
    unread = desk.layout.unread
    return {**({"joined_to_nothing": bad} if bad else {}), **({"not_shown": unread} if unread else {})}


def _show(desk: Desk, what: str) -> dict:
    if what == "elements":
        return {"elements": desk.layout.elements, "saved_in": str(desk.layout.file) if desk.layout.saved else None, **_wrong(desk)}
    if what == "kinds":
        return {"kinds": {n: {"title": k["title"], "about": k["about"], "size": k["size"],
                              "bind": {s: f"{b['way']} {'|'.join(b['takes'])}{' list' if b['many'] else ''}{' (optional)' if b['optional'] else ''}" for s, b in k["bind"].items()},
                              "props": {p: "|".join(d["choices"]) if d["type"] == "choice" else d["type"] for p, d in k["props"].items()}} for n, k in desk.kinds.all.items()},
                "your_own": f"one .js or .json file each in {desk.folder / 'bench_elements'}", **({"wrong": desk.kinds.wrong} if desk.kinds.wrong else {})}
    if what == "joins":
        groups: dict = {}
        used = {a for e in desk.layout.elements for a in addresses(e)}
        for d in desk.here.offered():
            groups.setdefault(d["group"], []).append(d["to"] + (" *" if d["to"] in used else ""))
        return {"joins": {g: first(rows, 60) for g, rows in groups.items()}, "note": "* is on the page already. Also var:<name>:<u8|i16|u32|f32 ...> for a variable's type"}
    raise ValueError("show is 'elements', 'kinds' or 'joins'")


@mcp.tool()
def bench_close(id: str) -> dict:
    """Stop a bench: its simulators and its page."""
    b = _BENCHES.pop(id, None)
    if b is None:
        raise KeyError(f"no open bench {id!r}")
    stop(b)
    b.close()
    return {"closed": id}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m kicad_mcp.bench", description="A board's firmware, live, with controls and displays on a page of this computer.")
    ap.add_argument("board", help="board folder or .kicad_sch")
    ap.add_argument("elf", help="firmware .elf")
    ap.add_argument("--firmware", help="pin file (pins.json / .ioc / .overlay); default pins.json beside the ELF")
    ap.add_argument("--pcb", help=".kicad_pcb (default: beside the schematic)")
    ap.add_argument("--mcu", help="the MCU's reference, if it can't be told")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--mips", type=float, default=DEFAULT_MIPS)
    ap.add_argument("--usbip", type=int, metavar="PORT", help="offer the board's USB device to this Linux PC over USB/IP (3240)")
    ap.add_argument("--chip", action="append", metavar="FILE", help="chip.json of a chip of your own on the board")
    ap.add_argument("--peer", help="a second device on the same air: ble_hid_host, a computer for a Bluetooth gamepad, keyboard or mouse")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    from ..installed import in_terminal
    r = in_terminal(lambda: bench_open(a.board, a.elf, a.firmware, a.pcb, a.mcu, True, not a.no_browser, a.port, a.mips, a.usbip, a.chip, a.peer))
    print(f"Test bench for {r['mcu']} at {r['url']}  (Ctrl+C to stop)")
    for item in r["not_simulated"]:
        print("not simulated:", item)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        bench_close(r["id"])
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
