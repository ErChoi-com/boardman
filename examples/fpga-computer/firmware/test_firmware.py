"""The firmware on the simulated board (boardman's run_firmware, Renode): the start-up, and each fault it has to handle.

    python -m pytest -q test_firmware.py

Needs what boardman needs: KiCad, arm-none-eabi-gcc, and Renode on PATH or in RENODE. BOARD names another schematic.
Nothing in the simulation answers an enable: a test puts each rail's voltage on the ADC at a time of its own. So an enable that
comes before the rail before it has its voltage shows, and the times below say how the firmware reacts, not how fast a rail rises."""
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("BOARDMAN", str(HERE.parents[2])))
from kicad_mcp.sim.firmware import run_firmware  # noqa: E402

BOARD = os.environ.get("BOARD", str(HERE.parent / "board/fpga_computer.kicad_sch"))
RAILS = ["EN_1V2", "EN_3V3A", "EN_3V3"]
EXTRAS = {"DVI_PD", "PHY_RESET", "HDMI_EN", "DAC_UNMUTE"}
USB_500MA, USB_1A5, USB_3A = 0.41, 0.92, 1.68


def volts(at, pin, v):
    return {"at": at, "adc": pin, "volts": v}


def level(at, pin, high):
    return {"at": at, "pin": pin, "level": int(high)}


V1V2, V3V3A, V3V3 = volts(.030, "PA2", 1.203), volts(.040, "PB1", 3.30 / 2), volts(.050, "PA1", 3.31 / 2)
CDONE = level(.090, "PB3", 1)
GOOD = [V1V2, V3V3, V3V3A, CDONE]


class Run:
    """changes: (net, level, ms) of each output, in time order; log: the UART's lines; leds: when the LED went on or off, in ms"""
    def __init__(self, where, inputs, seconds=0.2, cc=USB_1A5):
        r = self.result = run_firmware(BOARD, str(HERE), seconds=seconds, out_dir=str(where),
                                       inputs=[volts(0, "PA0", 2.5), volts(0, "PA3", cc), level(0, "PB3", 0), *inputs])
        assert r["build"]["ok"] and r["pins"]["passed"] and r["errors"] == [], r
        assert r["ran_seconds"] == pytest.approx(seconds)
        self.changes = [(c["net"], c["level"], round(c["t"] * 1000, 1)) for c in r["outputs"]]
        self.log = r["uart"]["usart1"].splitlines()
        self.leds = [round(x["t"] * 1000) for x in r["leds"]]
        print(*self.changes, *self.log, f"LED {self.leds}", sep="\n")        # pytest -s, or when a test fails

    def at(self, net, high):
        """The one time that this net went to that level, in ms."""
        times = [t for n, v, t in self.changes if (n, v) == (net, high)]
        assert len(times) == 1, (net, high, self.changes)
        return times[0]

    def on(self):
        """The nets that are high at the end."""
        return {n for n, v in {n: v for n, v, _ in self.changes}.items() if v}

    def ever_on(self):
        return {n for n, v, _ in self.changes if v}

    def blinks(self, first, last):
        """How often the LED came on between two times in ms (it was off before)."""
        return len([t for t in self.leds[::2] if first <= t < last])


def test_normal_start(tmp_path):
    r = Run(tmp_path, [*GOOD, {"at": .06, "read": 0x48000000}, {"at": .15, "uart": "usart1", "text": "?"}], seconds=0.25)
    on = [r.at(n, 1) for n in (*RAILS, "CRESET")]
    assert on[0] < 30 < on[1] < 40 < on[2] < 50 < on[3] < 60        # each after the voltage of the one before
    assert all(90 <= r.at(n, 1) < 95 for n in (*EXTRAS, "HOST_EN"))
    assert r.on() == {*RAILS, "CRESET", *EXTRAS, "HOST_EN"} and len(r.changes) == 9        # nothing went off again
    assert r.log[:5] == ["5V 4998 mV", "source 1500 mA", "1V2 ok 1203 mV", "3V3A ok 3300 mV", "3V3 ok 3310 mV"]
    assert r.log[5].startswith("FPGA ok ") and r.log[6:7] == ["host 5V on, source 1500 mA"]
    assert r.log[7:] == r.log[:7]                                   # the FPGA asked for the log
    moder = next(e["value"] for e in r.result["inputs"] if "read" in e)
    assert moder & 0xFFFF == 0xFFFF                                 # PA4 to PA7 analog while the FPGA reads its flash
    assert len(r.leds) == 1                                         # on, and steady


def test_1v2_missing(tmp_path):
    r = Run(tmp_path, [V3V3, V3V3A, CDONE], seconds=2)
    assert r.ever_on() == {"EN_1V2"} and r.on() == set()
    assert 18 < r.at("EN_1V2", 0) - r.at("EN_1V2", 1) < 25
    assert r.log[2:] == ["1V2 fail 0 mV"]
    assert r.blinks(200, 1600) == 1                                 # once every 7 x 200 ms


def test_3v3_low(tmp_path):
    r = Run(tmp_path, [V1V2, volts(.045, "PA1", 3.05 / 2), V3V3A, CDONE], seconds=3)
    assert r.ever_on() == set(RAILS) and r.on() == set()
    assert r.at("EN_3V3", 0) <= r.at("EN_3V3A", 0) <= r.at("EN_1V2", 0) < 80
    assert r.log[4:] == ["3V3 fail 3048 mV"]
    assert r.blinks(600, 2800) == 3                                 # three times every 11 x 200 ms


def test_cdone_never(tmp_path):
    r = Run(tmp_path, [V1V2, V3V3, V3V3A], seconds=1.2)
    assert 995 < r.at("CRESET", 0) - r.at("CRESET", 1) < 1005
    assert r.on() == set(RAILS) and not r.ever_on() & {*EXTRAS, "HOST_EN"}
    assert r.log[5:] == ["FPGA fail, no CDONE in 1000 ms"]


def test_source_of_500_ma(tmp_path):
    r = Run(tmp_path, GOOD, cc=USB_500MA)
    assert r.on() == {*RAILS, "CRESET", *EXTRAS} and "HOST_EN" not in r.ever_on()
    assert r.log[1] == "source 500 mA" and len(r.log) == 6


def test_a_weak_supply_gets_no_host_port(tmp_path):
    """1.5 A on offer, but 4.6 V at the board: a device would get less than 4.4 V. It comes on once the supply is up,
    and the dip of its own switching on doesn't switch it off."""
    r = Run(tmp_path, [volts(.001, "PA0", 2.3), *GOOD, volts(.12, "PA0", 2.4), volts(.125, "PA0", 2.25)])
    assert 120 <= r.at("HOST_EN", 1) < 123 and "HOST_EN" in r.on()


def test_source_changes_its_current(tmp_path):
    """Down to 500 mA and up to 3 A, on the other CC pin; a dip shorter than SOURCE_MS changes nothing."""
    r = Run(tmp_path, [*GOOD, volts(.12, "PA3", 0), volts(.13, "PA3", USB_1A5), volts(.16, "PA3", USB_500MA), volts(.2, "PA3", 0), volts(.2, "PB0", USB_3A)],
            seconds=0.25)
    assert [(v, t) for n, v, t in r.changes if n == "HOST_EN"][1:] == [(0, pytest.approx(180, abs=2.5)), (1, pytest.approx(220, abs=2.5))]
    assert r.log[7:] == ["source 500 mA", "host 5V off, source 500 mA", "source 3000 mA", "host 5V on, source 3000 mA"]


def test_host_fault(tmp_path):
    r = Run(tmp_path, [*GOOD, level(.12, "PB13", 0), level(.13, "PB13", 1)])
    assert 120 <= r.at("HOST_EN", 0) < 122
    assert r.on() == {*RAILS, "CRESET", *EXTRAS}                    # stays off when the fault ends, the rest runs
    assert r.log[7:] == ["host 5V off, fault 5"]


@pytest.mark.parametrize("pin, v, rail, mv", [("PA2", 1.10, "1V2", 1100), ("PA1", 3.6 / 2, "3V3", 3600), ("PB1", 3.0 / 2, "3V3A", 3000)])
def test_a_rail_leaves_its_limits(tmp_path, pin, v, rail, mv):
    r = Run(tmp_path, [*GOOD, volts(.12, pin, v)])
    off = [r.at(n, 0) for n in ("HOST_EN", "CRESET", *reversed(RAILS))]
    assert 122 <= off[0] < 125 and off == sorted(off) and off[-1] < 140 and r.on() == set()
    assert len(r.log) == 8 and r.log[7].startswith(f"{rail} fail ")
    assert int(r.log[7].split()[2]) == pytest.approx(mv, abs=2)     # the ADC's steps: 0.8 mV, doubled by a divider


class Simulated:
    """The chip in Renode with a 16 MB SPI flash on PA4 to PA7, empty as a new one is; memory as a debug probe sees it."""
    def __init__(self, where):
        from kicad_mcp.sim import renode_session, renode_tools
        self.tools = renode_tools
        run_firmware(BOARD, str(HERE), seconds=0.001, out_dir=str(where / "build"))        # builds it
        self.id = renode_tools.renode_open(elf=str(HERE / "build/firmware.elf"), platform=BOARD, firmware=str(HERE / "pins.json"))["id"]
        self.s = renode_session._SESSIONS[self.id]
        more = where / "flash.repl"
        more.write_text("cells: Memory.MappedMemory { size: 0x1000000 }\n\nw25q: SPI.GenericSpiFlash @ spi1\n    underlyingMemory: cells\n"
                        "    manufacturerId: 0xEF\n    memoryType: 0x40\n    capacityCode: 0x18\n\ngpioPortA:\n    4 -> w25q@0\n")
        self.s.cmd(f"machine LoadPlatformDescription @{more}")

    def volts(self, channel, v):
        self.s.py("from Antmicro.Renode.Peripherals.Sensor import IADCExtensions; "
                  f"IADCExtensions.SetVoltage(monitor.Machine['sysbus.adc'], {int(v * 1e6)}, {channel})")

    def run(self, seconds=0.0015):
        self.tools.renode_run(self.id, seconds)

    def read(self, address, n):
        return self.s.read("chip", address, n)

    def write(self, address, data):
        self.tools.renode_memory(self.id, hex(address), len(data), write=data.hex())


def test_the_fpgas_design_gets_into_an_empty_flash(tmp_path):
    """A new board stops at fault 4; load_flash.py fills the flash through the firmware, reads it back and starts the board again."""
    import load_flash
    chip = Simulated(tmp_path)
    for channel, v in ((0, 2.5), (3, USB_1A5), (2, 1.2), (9, 1.65), (1, 1.65)):     # 5 V, CC1, and the three supplies already there
        chip.volts(channel, v)
    chip.run(1.3)
    part = bytes(i * 7 % 251 for i in range(700))
    image = part + bytes([255]) * 65000 + part              # into a second 64 kB sector, and no whole number of pages
    said = []
    assert chip.s.read("chip", load_flash.symbol("fault"), 4)[0] == 4       # empty: the FPGA doesn't start
    load_flash.load(chip, load_flash.symbol("job"), image, wait=chip.run, say=said.append)
    chip.run(0.005)
    assert said[1:] == ["wrote 66400 bytes", "read back: the same. Starting the board again"]
    assert chip.s.read("chip", load_flash.symbol("loading"), 1) == b"\0"      # it did start again


def test_a_load_that_breaks_off_starts_nothing(tmp_path):
    """Pages went in from the first on, so a load that broke off, or read back wrong, left half a design behind a good start."""
    import pytest
    import load_flash
    flash = bytearray(b"\xff" * 131072)

    class Memory:
        """The mailbox and a flash whose byte 0x500 doesn't take."""
        box = bytearray(12 + 256)

        def read(self, address, n):
            return bytes(self.box[address:address + n])

        def write(self, address, data):
            self.box[address:address + len(data)] = data
            ask, at, n = (int.from_bytes(self.box[i:i + 4], "little") for i in (0, 4, 8))
            if address or not ask:
                return
            if ask == load_flash.ERASE:
                flash[at:at + 65536] = b"\xff" * 65536
            if ask == load_flash.WRITE:
                flash[at:at + n] = self.box[12:12 + n]
                flash[0x500] = 0xFF
            if ask == load_flash.READ:
                self.box[12:12 + n] = flash[at:at + n]
            self.box[:4] = bytes(4)
    with pytest.raises(SystemExit, match="first at 0x500"):
        load_flash.load(Memory(), 0, bytes(range(1, 251)) * 20, wait=lambda: None, say=lambda x: None)
    assert flash[:256] == b"\xff" * 256
