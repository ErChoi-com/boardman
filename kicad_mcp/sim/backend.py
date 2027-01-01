"""What the bench needs of a firmware simulator: a Backend, and the Snapshot it hands back.

bench.Bench holds the plan of the board, its inputs, the session and what a user sees; a backend runs the chip.
backend_renode.RenodeBackend is one, bench_worker.WorkerBackend the other. A backend owns simulated time: it only
moves in advance(), by exactly the seconds asked for, and every pin, volt and byte given before it counts from its
start. What a backend can't do, it declares in `cannot`; a BackendError means the simulator is gone, and only
start() goes on from there.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field


class BackendError(RuntimeError):
    """The simulator failed, stopped answering or refused a command."""


@dataclass
class Snapshot:
    """The chip after a step, with what happened during it."""
    t: float                                        # seconds since start()
    pins: dict                                      # pin -> {mode: in|out|af|analog, level, pull, ...}, wired pins only
    leds: dict                                      # LED id -> {on, duty?}
    uart: dict = field(default_factory=dict)        # serial port -> the text it sent
    led_events: list = field(default_factory=list)  # [{t, led, on}]
    usb: list = field(default_factory=list)         # what the simulated USB host saw
    errors: list = field(default_factory=list)      # what went wrong: the firmware's fault or the simulator's
    notes: list = field(default_factory=list)       # what the firmware used that isn't simulated
    regs: dict = field(default_factory=dict)        # port or timer -> {register: value}, if the pins are read that way
    peer: str = ""                                  # the lines that the second device beside the board printed (peers.py)
    screens: dict = field(default_factory=dict)     # display -> what it shows, for those that changed


class Backend(abc.ABC):
    """One chip with its firmware. The plan is the bench's; the backend only reads it."""
    # what tests/test_backends.py asks of every backend and this one can't do: {item: what to tell the user}
    cannot: dict = {}
    wall_s = 60.0               # wall seconds a command may take before the simulator counts as hung
    analog_levels = False       # an analog input can be held at a logic level, and a digital read of it sees its volts

    @abc.abstractmethod
    def start(self) -> None:
        """A fresh chip with the firmware ELF as it is on disk now, at time 0. Every input has to be set again."""

    @abc.abstractmethod
    def stop(self) -> None:
        """End the simulator; harmless when it isn't running."""

    # After a failed start, or stop(), every method below raises BackendError until the next start().
    @property
    @abc.abstractmethod
    def process(self):
        """The simulator's subprocess.Popen, or None while it isn't running."""

    @abc.abstractmethod
    def set_inputs(self, pins: dict, volts: dict, driven: frozenset = frozenset()) -> list:
        """What the board does to the chip from now on, complete each time. pins: {pin: 0, 1 or None}, None where only
        pulls act. volts: {analog pin: V}, as the ADC sees them; for those in `driven` something on the board really
        makes that voltage, so a digital read sees it too. Returns what the simulator refused, as text."""

    @abc.abstractmethod
    def advance(self, seconds: float) -> Snapshot:
        """Run for exactly this long."""

    @abc.abstractmethod
    def snapshot(self) -> Snapshot:
        """The chip as it is, without running it."""

    @abc.abstractmethod
    def uart_write(self, uart: str, codes: list) -> None:
        """Bytes into a serial port."""

    @abc.abstractmethod
    def read_memory(self, address: int, n: int) -> bytes:
        """Bytes of the chip's memory or registers, without the read's side effects where the simulator can."""

    @abc.abstractmethod
    def write_memory(self, address: int, data: bytes) -> None:
        """Bytes into the chip's memory or registers."""

    def read_many(self, places: list) -> list:
        """The bytes at each (address, n), in one go where the simulator can."""
        return [self.read_memory(at, n) for at, n in places]

    def part_values(self, path: str) -> dict:
        """{name: number} of what can be set on a simulated part of the board: a sensor's reading."""
        return {}

    def set_part(self, path: str, name: str, value: float) -> None:
        raise ValueError("this simulator has no parts on the board")

    def set_supply(self, vcc: float, avcc: float | None = None, aref: float | None = None) -> None:
        """The chip's supply, its ADC's supply and its AREF pin (None: as planned), as the circuit has them now."""
        raise ValueError("this simulator has no supply voltage")

    def set_speed(self, mips: float) -> None:
        raise ValueError("this simulator runs the chip at its own clock")

    def systick_load(self) -> int | None:
        """SysTick's reload value, when the chip has one and the firmware set it."""
        return None

    def peer_say(self, line: str) -> None:
        """Type a line into the second device beside the board."""
        raise ValueError("no second device stands beside this board: give `peer` when it is opened")

    def cable(self, plugged: bool) -> None:
        """Plug the USB cable in or pull it out."""
        raise ValueError("the USB cable can't be pulled out here: there is no simulated USB host, or the model of this chip doesn't feel the cable's 5 V")

    # a simulated USB host; plan["usb"] says whether there is one
    def usb_report(self, report: str) -> None:
        raise ValueError("this simulator has no USB host")

    def usbip(self, port: int) -> int:
        raise ValueError("this simulator has no USB")

    def usbip_status(self) -> str:
        raise ValueError("this simulator has no USB")
