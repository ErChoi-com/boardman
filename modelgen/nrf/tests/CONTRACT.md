# How a register-level test for an nRF chip looks

One C file per block, `<block>.c`, plus `<block>.expected.json`. Written from the maker's manual, with Nordic's own register names (`nrf52840.h`, `nrf52840_bitfields.h`)
only through your own `#define`s, so the file compiles alone. The firmware would run unchanged on a real nRF52840.

- Include `nrf_test.h`. It brings the vector table (flash at 0, RAM at 0x20000000), `main` as the entry, `IRQ<n>_Handler` as weak handlers to define, and the result words.
- `WORDS(X)` names every result word in order; `W(NAME) = value;` stores one. The runner reads the names out of the C file, and adds `DONE` itself: call `done()` last.
- Every wait has a limit: `WAIT(condition)` gives up after about 200 ms of simulated time and counts it in the word `TIMEOUTS`.
- Measure time with the chip's own means: a TIMER at 16 MHz and events captured over PPI, never by counting CPU instructions. RADIO tests start the crystal first.
- In `expected.json`:
```
{"chip": "nRF52840", "manual": "nRF52840 PS v1.11",
 "results": {"NAME": {"expect": 5, "source": "PS 6.30 CC[n]"},
             "OTHER": {"expect": {"min": 39, "max": 41}, "source": "..."},
             "THIRD": {"expect": "not known", "source": "why the manual doesn't settle it"}},
 "send":  [{"at_us": 1000, "mhz": 2402, "mode": "ble_1m", "bytes": "d6be898e..."},
           {"after": {"heard": 0, "us": 150}, "mhz": 2402, "mode": "ble_1m", "bytes": "..."}],
 "heard": [{"mhz": 2402, "mode": "ble_1m", "bytes": "...", "at_us": {"min": 990, "max": 1010}, "source": "..."},
           {"after": {"sent": 1, "us": {"min": 148, "max": 152}}, "mhz": 2402, "bytes": "...", "source": "..."}]}
```
- `send` and `heard` are for the radio: what a test partner puts on the air and what it must hear. `bytes` are the octets after the preamble in the order they go out,
  each least significant bit first: access address, whitened header, payload and CRC. `at_us` counts from power-up to the first bit of the preamble; `after` counts from
  the last bit of the packet named (by its index in the other list, or `"heard"`/`"sent"`) to the first bit of the preamble. `mode` is `ble_1m`, `ble_2m`, `ble_lr125k`, `ble_lr500k`, `nrf_1m`, `nrf_2m`.
  A packet from `send` may also have `"dbm": -60`.
- `inputs`, for blocks with pins: `[{"at_us": 1000, "pin": "P0.11", "level": 0}, {"at_us": 0, "pin": "P0.02", "volts": 1.5}]`; levels and waveforms to check on a pin:
  `"pins": {"P0.13": {"freq_hz": {"min":..,"max":..}, "duty": {"min":..,"max":..}, "from_us":.., "to_us":.., "source": "..."}}`.
- For each block test: the normal path, every way a flag clears, the reset state, each shortcut, each interrupt bit, a task in the wrong state, and things that must not
  happen, each beside a check that shows the same set-up does work. What the manual doesn't settle is "not known", with the reason.

## USB partner
`"usb": [...]` is the script of a full-speed host on the chip's USB pins, worked through from top to bottom; each step starts when the one before is over. VBUS is a separate
matter (`inputs`, `{"at_us": 0, "vbus": 5.0}`). Any step may have a `source`.

| Step | What the host does |
|---|---|
| `{"wait": "pullup", "until_us": n}` | waits until the device's pull-up on D+ is on (`"no_pullup"`: off); after `until_us` the step has failed |
| `{"reset_us": n}` | holds a bus reset (SE0) that long |
| `{"sof": true, "frame": n}` | from now on sends a start of frame every 1000 us, numbered from `n` (11 bits); pauses by itself during a reset, an `idle_us` and a `resume_us`, then goes on |
| `{"delay_us": n}` | sends nothing but SOFs for that long |
| `{"idle_us": n}` | sends nothing at all, SOFs included: the bus is suspended |
| `{"resume_us": n}` | resume signalling (K) for that long, then SOFs again |
| `{"setup": "8006000100001200", "addr": 0, "answer": "ack"}` | SETUP token to endpoint 0 and a DATA0 packet with these 8 bytes in the order they go out |
| `{"in": 1, "addr": 5, "answer": "data", "pid": "DATA1", "hex": "0102"}` | IN token to that endpoint; the device must send this packet (`""`: of length 0), which the host acknowledges |
| `{"out": 1, "addr": 5, "pid": "DATA0", "hex": "0102", "answer": "ack"}` | OUT token and this data packet |

`answer` is `data` (IN only), `ack` (SETUP and OUT only), `nak`, `stall` or `none` (no reply at all). With `until_us` a NAK isn't the answer yet: the host repeats the token
20 us later until another reply comes or the time is up. Without it the first reply is the answer. A packet takes its real time at 12 Mbit/s (sync, PID, CRC and bit stuffing
may be rounded to 8 bytes), and at least 2 bit times lie between packets; a token never overlaps a SOF. Data of an OUT that was NAKed is gone, as on a real bus.
A wrong answer makes that step fail and is listed with its index; the script goes on. In `usbd`, a vendor request `40 <step> ...` tells the firmware what to set up, and
the firmware does it before it lets the status stage through, so the tokens after it need no waiting.

## Keys that nvmc, saadc, pwm, twim, spim, uarte, power and usbd add
- `"supply": {"vdd": 3.0, "vddh": 3.0}`: volts at VDD and VDDH.
- `inputs`: `{"at_us": .., "vbus": 5.0}` (0 means absent) and `{"at_us": .., "uart": 0, "hex": "..", "baud": 115200}`: bytes back to back on that UARTE's RXD, 8N1, 115200 unless `baud` says otherwise.
- `"uart0": {"hex": ".."}`: every byte UARTE0 sends, in order, whatever the baud rate. `"spim0": {"mosi_starts": ".."}`: the first bytes on SPIM0's MOSI, in order.
- `"i2c": [{"twim": 0, "addr": 72, "kind": "lm75", "registers": {"0": "1900"}, "writable": [3]}]`: partners on a TWIM's bus (`addr` is 7 bits). The first byte of a write picks the
  register, two more set it if it is writable; a read gives the picked register, high byte first. An address not listed is not acknowledged.
- In a result: `"formula"`, the exact number by the manual's formula where `expect` is widened by the chip's tolerances. A model without noise should come within one count of it.
- `"not_tested"`, `"note"`: for people.
- `TIMEOUTS` must be 0 in all eight.

## Air extras
Used by radio_tx, radio_rx, radio_tifs, radio_coded, ccm and aar. Their JSON files are written by `make_air.py`; `check_air.py` checks names, warnings and register offsets without a simulator.
- `"heard_nothing_else": true`: `heard` lists every packet the chip sends, on any frequency, in order. One more or one fewer is a failure. The partner listens everywhere at once.
- A `heard` entry without `at_us` and `after` may come at any time, in its place in the order. `after` in `heard` may name `"heard"` too: the gap between two packets of the chip.
- `"sent_bits": {"min":..,"max":..}` in a `heard` entry: the chip breaks this packet off. `bytes` is the whole packet; only so many bits after the preamble go out, and they must match.
- In `send`, `after` names the chip's packet by its place in `heard`; two entries may name the same one. A packet without `dbm` is strong (say -50).
- A packet whose whitening, CRC, address or mode is wrong on purpose is written out as it goes over the air; the partner needs to know nothing.
- `bytes` with a modified packet format (`nrf_*`, 2 to 5 octets of address, CRC of 0 to 3 octets, big endian) are still just the octets after the preamble, each least significant bit first.
- `ble_lr125k`, `ble_lr500k`: `bytes` are access address, whitened PDU and CRC before coding. CI, TERM1 and TERM2 are left out; the mode says what they are.
- A packet of the partner may begin while the chip isn't listening, or is listening to something else. That is part of the test, not an error of the runner.
