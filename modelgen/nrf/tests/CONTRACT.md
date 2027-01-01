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
