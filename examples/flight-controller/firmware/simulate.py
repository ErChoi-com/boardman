"""Fly the firmware on the simulated board: battery, sticks and motion sensor played in, motor pulses read back.

  python simulate.py [schematic]      with boardman's Python (it uses boardman's run_firmware and Renode)"""
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CCR = 0x40010434                                        # TIM8's four pulse widths: M1..M4


def frame(roll=992, pitch=992, throttle=172, yaw=992, arm=172, flags=0):
    v = 0
    for c, x in enumerate([roll, pitch, throttle, yaw, arm] + [992] * 11):
        v |= x << 11 * c
    return (bytes([0x0F]) + v.to_bytes(22, "little") + bytes([flags, 0])).hex()


def turning(roll=0, pitch=0, yaw=0):
    """U8's own three rates for the board turning so (degrees a second), by the way it lies there (board.h)."""
    lies = [int(x) for x in re.search(r"define IMU1 .*?\{(-?\d), (-?\d), (-?\d)\}", open(HERE + "/board.h").read()).groups()]
    out = [0, 0, 0]
    for axis, rate in zip(lies, (roll, pitch, yaw)):
        out[abs(axis) - 1] = rate if axis > 0 else -rate
    return {"DefaultAngularRate" + k: v for k, v in zip("XYZ", out)}


def script():
    ev, t = [{"at": 0.0, "part": "U1", "set": {"BusVoltage": 16.2}}, {"at": 0.0, "part": "U8", "set": {"DefaultAccelerationZ": 1}}], 0.15
    marks = {}
    def sticks(until, **kw):
        nonlocal t
        while t < until:
            ev.append({"at": round(t, 4), "uart": "usart1", "hex": frame(**kw)})
            t += 0.028                                  # the simulated serial port takes a byte a millisecond
    def cut(**kw):                                      # the receiver was sending already when the board came on
        nonlocal t
        ev.append({"at": round(t, 4), "uart": "usart1", "hex": frame(**kw)[20:]})
        t += 0.028
    def look(name):
        marks[name] = len(ev)
        ev.extend({"at": round(t, 4), "read": CCR + 4 * m} for m in range(4))
    look("before any stick"); cut(arm=1811); sticks(t + 0.08, arm=1811); look("switch on since power-up")
    sticks(t + 0.08); sticks(t + 0.08, arm=1811); look("off and on, throttle down")
    sticks(t + 0.08, arm=1811, throttle=992); look("half throttle")
    for name, part in (("right side goes down, 100 deg/s", turning(roll=100)), ("nose goes down, 100 deg/s", turning(pitch=100)),
                       ("turns left, 100 deg/s", turning(yaw=100))):
        ev.append({"at": round(t, 4), "part": "U8", "set": part})
        sticks(t + 0.08, arm=1811, throttle=992); look(name)
    ev.append({"at": round(t, 4), "part": "U8", "set": turning()})
    sticks(t + 0.08, arm=1811, throttle=992)
    t += 0.35; look("receiver silent for 0.35 s")
    sticks(t + 0.08, arm=1811, throttle=992); look("receiver back, throttle still up")
    return ev, marks, t + 0.03


LIES = {0: (2, -1, 3), 90: (1, 2, 3), 180: (-2, 1, 3), 270: (-1, -2, 3)}       # by the footprint's angle: which sensor axis is the nose, left, up


def as_placed(pcb):
    """The two maps in board.h against how the sensors lie on the board: a chip turned in the layout and not in the firmware
    would steer the wrong way, and the simulation, which goes by the same map, would not show it."""
    text, code = open(pcb, encoding="utf-8").read(), open(HERE + "/board.h").read()
    for n, ref in ((1, "U8"), (2, "U9")):
        block = next(b for b in text.split("\n\t(footprint ")[1:] if f'"Reference" "{ref}"' in b)
        x, y, *angle = re.search(r"\n\t\t\(at ([^)]+)\)", block)[1].split()
        assert '(layer "F.Cu")' in block[:200], f"{ref} is not on the top"
        want = LIES[round(float(angle[0]) if angle else 0) % 360]
        has = tuple(int(v) for v in re.search(rf"define IMU{n} .*?\{{(-?\d), (-?\d), (-?\d)\}}", code).groups())
        assert has == want, f"{ref} lies at {angle or 0} degrees: board.h's IMU{n} wants {want}, not {has}"


def main(sch):
    as_placed(sch.replace(".kicad_sch", ".kicad_pcb"))
    from kicad_mcp.sim.firmware import run_firmware
    ev, marks, end = script()
    out = run_firmware(sch, HERE + "/out/flightcore.elf", HERE + "/pins.json", seconds=end, inputs=ev, register_tables=HERE + "/register_tables", out_dir=tempfile.mkdtemp())
    got = {name: [e.get("value") for e in out["inputs"][i:i + 4]] for name, i in marks.items()}
    print(out["uart"].get("uart5"), "\nerrors:", out["errors"], "\nnot simulated:", out["not_modelled"])
    for name, m in got.items():
        print(f"{name:36} M1 {m[0]}  M2 {m[1]}  M3 {m[2]}  M4 {m[3]}")
    return got, out


if __name__ == "__main__":
    sys.path.insert(0, os.environ.get("BOARDMAN", os.path.join(HERE, "../../..")))
    main(sys.argv[1] if len(sys.argv) > 1 else HERE + "/../board/flightcore.kicad_sch")
