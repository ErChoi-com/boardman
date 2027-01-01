# Bluetooth LE on the nRF52840 with Apache NimBLE

NimBLE's host and NimBLE's own open link layer, on FreeRTOS, without Mynewt and without anything closed. Three programs:

| program | what it does |
|---|---|
| `peripheral` | advertises as "NimBLE Counter"; one service with a counter that notifies once a second; pairing accepted, not needed |
| `gamepad` | "NimBLE Gamepad": HID over GATT with one stick, one hat, 12 buttons and a rumble report; battery and device information (PnP ID); LE Secure Connections, Just Works; bonds kept in flash; the nRF52840 DK's four buttons (P0.11, P0.12, P0.24, P0.25) drive it |
| `central` | finds a peripheral by name, connects, pairs, lists the characteristics, subscribes to all that notify, prints each notification in hex, writes the HID output report once |

`<name>_2m_dle` is the same program with LE 2M and 251-byte packets; the others use LE 1M and 27-byte packets only.
`central` looks for the gamepad, `central_counter` for the counter; `central_counter_open` does not pair.

## Build
Needs Python 3.8+, CMake 3.16+, Ninja or Make, and `arm-none-eabi-gcc` with newlib (tried: 13.2.1). The same on Windows and Linux.

    python fetch.py
    cmake -B build -G Ninja
    cmake --build build

If the compiler isn't on the PATH, add `-DARM_GCC_BIN=<its bin folder>` to the second line. One program only: `cmake --build build --target gamepad`.
NimBLE's messages: `-DCMAKE_C_FLAGS=-DMYNEWT_VAL_BLE_HS_LOG_LVL=0` (everything, keys included; don't ship that).
Flash `build/<name>.hex`. Text comes out at 115200 baud on P0.06, the DK's USB serial port.

## What is where
- `fetch.py` gets the third-party sources at pinned commits and checks each tree's SHA-256. Nothing is patched.
- `src/` the three programs. All their code runs in one task, so it needs no locks.
- `port/` what joins NimBLE to the chip: clocks, tick, interrupts and heap (`board.c`), start-up of the tasks (`main.c`), console, bonds in flash (`bond_store.c`), and settings: `syscfg/syscfg.h` for NimBLE, `FreeRTOSConfig.h`, `app_mbedtls_config.h`.
- `tools/gen_ll_defaults.py` is needed only after moving to another NimBLE commit.

## Changes to NimBLE
**None: host, link layer and radio driver are compiled as fetched.** What Mynewt or NimBLE's FreeRTOS layer leaves to the port is in `port/`:
- `npl_freertos_hw_set_isr()`, which the FreeRTOS layer declares and doesn't define.
- `ble_store_config_persist_*()`, in place of `ble_store_config_conf.c`, which needs Mynewt's sys/config.
- `nimble/nimble_npl_os_log.h` is found before NimBLE's file of that name, which prints every message whatever the log level is.
- FreeRTOS's `port.c` is built without assertions: NimBLE's layer calls `vPortEnterCritical()` from interrupts, and port.c asserts against that. It is sound here (see `FreeRTOSConfig.h`). All other FreeRTOS assertions are on.
- `FREERTOS` must be defined, or NimBLE puts the radio interrupt at priority 0, where it may not call FreeRTOS.

## Hardware used (read from the source)
| block | by | for |
|---|---|---|
| RADIO, interrupt priority 5 | link layer | fast ramp-up; shorts READY_START, END_DISABLE, ADDRESS_BCSTART, ADDRESS_RSSISTART, DISABLED_RSSISTOP; interrupts on ADDRESS and DISABLED; device address match |
| TIMER0, CC 0-3 | link layer | 1 MHz; start of each packet, captures of ADDRESS and END, receive timeout. Also TASKS_SHUTDOWN |
| RTC0, CC 0 and 2, priority 7 | link layer | 32768 Hz clock; interrupts COMPARE2, TICK, OVRFLW; COMPARE0 starts TIMER0 by PPI |
| PPI 4, 5 (set up), 20, 21, 23, 25, 26, 27, 31 (fixed) | link layer | no channel groups |
| CCM | link layer | encrypted packets; short ENDKSGEN_CRYPT, CRYPT through PPI 25 on receive; 8-bit length, 1M and 2M |
| AAR, ECB, RNG (priority 7) | link layer | private addresses of bonded phones; session key; random numbers, bias correction on |
| CLOCK | `board.c`, link layer | 32768 Hz crystal at start; 32 MHz crystal on 1.5 ms before radio events and off after |
| FICR | link layer | DEVICEADDR, DEVICEADDRTYPE: **two simulated chips need different ones** |
| RTC1, priority 7 | `board.c` | FreeRTOS tick, 1024 Hz, by EVENTS_TICK. INTENSET is written before TASKS_START |
| UARTE0 | `console.c` | EasyDMA, polled: ENDTX, then STOPTX and TXSTOPPED |
| NVMC and flash 0xFE000-0xFFFFF | `bond_store.c` (gamepad, central) | word writes; ERASEPAGE at start-up, ERASEPAGEPARTIAL in 1 ms slices once the radio runs |
| GPIO P0 | `gamepad` | read every 8 ms, no GPIOTE |

Not used: SysTick, EGU/SWI, GPIOTE, TIMER1-4, RTC2, CryptoCell. P-256 and the pairing's AES run in software (Mbed TLS).
Nordic's `SystemInit()` also reads FICR and writes errata and debug-port registers before `main`.

## Before it becomes a product
- The PnP ID uses pid.codes' test numbers (0x1209:0x0001). Get your own.
- Only hosts with LE Secure Connections (Bluetooth 4.2, 2014) can pair. `BLE_SM_LEGACY 1` lets older ones in.
- Just Works protects against listeners, not against someone in the middle at pairing time.
- Keys lie in flash unencrypted.
- The battery level is a constant.
- NimBLE's commit is after release 1.11.0, not a release.
- Selling a Bluetooth product needs a listing with the Bluetooth SIG, whatever the stack.

## Licences
This folder: Apache-2.0. Apache NimBLE: Apache-2.0 (keep its NOTICE). FreeRTOS: MIT. nrfx: BSD-3-Clause, two start-up files in it Apache-2.0, and the linker
script `nrf_common.ld` under CodeSourcery's permissive notice. CMSIS 6: Apache-2.0. Mbed TLS: Apache-2.0 or GPL-2.0-or-later, used here under Apache-2.0.
