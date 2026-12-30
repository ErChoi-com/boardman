"""Play the gamepad before it exists: its circuit in ngspice and its compiled firmware in Renode, run together.

    python examples/gamepad-two-stick/play.py [picture.svg]

Pushes a stick, presses a button whose contacts bounce, and has the PC ask for rumble. Prints what the firmware told
the PC, and what that did to the circuit; with a file name, draws it too. Nothing here is measured on a real board.
firmware/gamepad.elf is the firmware as it is, compiled; after a change to it, `sh firmware/build.sh` makes the one that is played.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from kicad_mcp.installed import in_terminal  # noqa: E402
from kicad_mcp.sim.cosim import Cosim, _node  # noqa: E402

STICK, PRESS, RUMBLE, END = 0.010, 0.020, 0.040, 0.080      # seconds
BUTTONS = ("A", "B", "X", "Y", "L", "R", "SELECT", "START")
AXES = {"X": 3, "Y": 4, "RX": 5, "RY": 6}                   # and where each is in the report, 0 to 255


def play():
    """The run: rows of (seconds, stick volts, button volts, motor mA), each the
    (lowest, average, highest) of half a millisecond, and the reports the PC got."""
    elf = next(f for f in (HERE / "firmware" / "out" / "gamepad.elf", HERE / "firmware" / "gamepad.elf") if f.is_file())
    with Cosim(str(HERE / "board" / "gamepad.kicad_sch"), str(elf), str(HERE / "firmware")) as c:
        c.run(STICK)
        c.stick("STICK_X", 0.30)                    # 30 % of the way along its track
        c.run(PRESS - STICK)
        c.press("SW5", bounce_s=0.003)              # the A button: 3 ms of contact bounce
        c.run(RUMBLE - PRESS)
        c.rumble(255)                               # the PC's report to the gamepad, over the simulated USB
        c.run(END - RUMBLE)
        stick, button, motor = f"v({_node('/STICK_X')})", f"v({_node('/BTN_A')})", f"i({c.board.currents['M1']})"
        rows = [(r["t"], *(tuple(r["v"][k][w] * f for w in ("min", "mean", "max")) for k, f in ((stick, 1), (button, 1), (motor, 1e3))))
                for r in c.trace]
        return rows, c.reports, {"before": c.rail("+5V", until=RUMBLE), "after": c.rail("+5V", since=RUMBLE)}


def news(reports):
    """(seconds, what is new in it) of every report after the first."""
    for (_, was), (t, now) in zip(reports, reports[1:]):
        new = [f"{b} {'pressed' if now[0] >> i & 1 else 'let go'}" for i, b in enumerate(BUTTONS) if (was[0] ^ now[0]) >> i & 1]
        yield t, ", ".join(new + [f"{a} = {now[i]}" for a, i in AXES.items() if was[i] != now[i]])


def tell(rows, reports, five):
    on = next(r[0] for r in rows if r[0] > RUMBLE and r[3][2] > 10)
    said = [(STICK, "you push the left stick to 30 % of its track (the middle is 50 %)"), (PRESS, "you press A; its contacts bounce for 3 ms"),
            (RUMBLE, "the PC asks for full rumble"), *((t, f"  the PC receives {what}") for t, what in news(reports)),
            (on, f"  the firmware switches the motor on: up to {max(r[3][2] for r in rows):.0f} mA"),
            (on, f"  the 5 V rail dips from {five['before']['min']:.2f} to {five['after']['min']:.2f} V")]
    for t, what in sorted(said, key=lambda x: x[0]):
        print(f"{t * 1e3:5.1f} ms  {what}")


def draw(rows, reports) -> str:
    """The run as an SVG that plays once every ten seconds, and stands still where motion isn't wanted."""
    left, right, width = 76, 700, 720
    x = lambda t: left + (right - left) * t / END                       # noqa: E731
    out = []
    for i, (name, unit, top) in enumerate((("Stick, volts at the chip's pin", "V", 3.3), ("Button A, volts at the chip's pin", "V", 3.3),
                                           ("Motor current, with a typical motor's figures", "mA", 250))):
        y0, high = 150 + i * 118, 70                                    # the strip's zero line, its height
        y = lambda v, y0=y0: y0 - high * v / top                        # noqa: E731
        low, mean, high_ = ([(x(t), y(r[i][n])) for t, *r in rows] for n in range(3))
        d = lambda points: "M" + " L".join(f"{a:.1f} {b:.1f}" for a, b in points)   # noqa: E731
        out.append(f'<path class="range" d="{d([*high_, *reversed(low)])}Z"/><path class="line" d="{d(mean)}"/>')
        out.append(f'<g class="front"><text class="name" x="{left}" y="{y0 - high - 10}">{name}</text>'
                   f'<path class="axis" d="M{left} {y0}H{right}"/><path class="grid" d="M{left} {y0 - high}H{right}"/>'
                   f'<text class="tick" x="{left - 8}" y="{y0 + 5}">0</text>'
                   f'<text class="tick" x="{left - 8}" y="{y0 - high + 5}">{top} {unit}</text></g>')
    y = 440
    got = list(news(reports))
    for n, (t, what) in enumerate(got):
        out.append(f'<circle class="dot" cx="{x(t):.1f}" cy="{y}" r="4"/>')
        if n + 1 == len(got) or got[n + 1][0] - t > 0.005:              # two close together: the later one has the words
            out.append(f'<text x="{x(t) + 10:.1f}" y="{y + 5}">{what}</text>')
    front, lines = [f'<text class="name" x="{left}" y="{y - 20}">What the PC receives over USB</text>',
                    f'<text class="tick mid" x="{(left + right) / 2}" y="{y + 60}">Line: average. Shaded: lowest to highest. Both for each half millisecond. Sticks: 0 to 255.</text>'], []
    for t, what in ((STICK, "push the stick"), (PRESS, "press A"), (RUMBLE, "PC asks for rumble")):
        lines.append(f'<path class="event" d="M{x(t):.1f} {34 if t != PRESS else 16}V{y + 14}"/>')
        front.append(f'<text x="{x(t) + 5:.1f}" y="{44 if t != PRESS else 26}">{what}</text>')
    front += [f'<text class="tick mid" x="{x(ms / 1e3):.1f}" y="{y + 36}">{ms}{" ms" if ms == 80 else ""}</text>' for ms in range(0, 81, 20)]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 515" role="img" aria-label="Simulated run of the gamepad: \
a stick push, a bouncing button press and a rumble request, with the pin voltages, the motor current and what the PC received">
<style>
svg {{ --page: #ffffff; --ink: #191919; --soft: #666666; --hair: #d9d9d9; --line: #257de0; --dot: #f47230; font: 15px system-ui, "Segoe UI", Helvetica, Arial, sans-serif }}
@media (prefers-color-scheme: dark) {{ svg {{ --page: #191919; --ink: #efefef; --soft: #9c9c9c; --hair: #3a3a3a; --line: #338ced; --dot: #e76624 }} }}
.page {{ fill: var(--page) }} .line {{ fill: none; stroke: var(--line); stroke-width: 2; stroke-linejoin: round }} .dot {{ fill: var(--dot) }}
.range {{ fill: var(--line); opacity: 0.3 }}
.axis, .grid, .event {{ fill: none; stroke: var(--hair) }} .event {{ stroke: var(--soft); stroke-dasharray: 2 3 }} text {{ fill: var(--ink); paint-order: stroke; stroke: var(--page); stroke-width: 5px; stroke-linejoin: round }}
.name {{ font-weight: 600 }} .tick {{ fill: var(--soft); font-size: 13px; text-anchor: end }} .mid {{ text-anchor: middle }}
.cover {{ fill: var(--page); transform: translateX({right - left + 20}px) }}
@media (prefers-reduced-motion: no-preference) {{ .cover {{ animation: play 10s linear infinite }} }}
@keyframes play {{ 0% {{ transform: translateX(0) }} 60%, 100% {{ transform: translateX({right - left + 20}px) }} }}
</style>
<rect class="page" width="{width}" height="515" rx="10"/>
{chr(10).join(o for o in out if not o.startswith('<g class="front">'))}
<svg x="{left - 1}" y="0" width="{right - left + 20}" height="{y + 14}"><rect class="cover" width="{right - left + 20}" height="{y + 14}"/></svg>
{chr(10).join(lines)}
{chr(10).join(o for o in out if o.startswith('<g class="front">'))}
{chr(10).join(front)}
</svg>
"""


if __name__ == "__main__":
    run = in_terminal(play)
    tell(*run)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(draw(*run[:2]), encoding="utf-8")
        print("drawn:", sys.argv[1])
