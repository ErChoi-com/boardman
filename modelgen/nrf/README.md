# Nordic's radio chips as generated models

A chip with its Bluetooth radio, made the way `../adc` makes an ADC: registers out of the maker's own data, what that data leaves out in a recipe with its
sources, behaviour in C# written against names. [PLAN.md](PLAN.md) has the rules it was built by, [../reports/nordic_radio.md](../reports/nordic_radio.md) what came out.

| chip | recipe | blocks |
|---|---|---|
| nRF52840 | `recipes/nrf52840.json` | 50 |
| nRF52833 | `recipes/nrf52833.json`: 20 lines that say where it differs | 49 |
| nRF54L15 | `recipes/nrf54l15.json`: another family, whose own block kinds are in `BoardmanNrfSeries54.cs` | 59 |

Modelled: the radio (1, 2 Mbit/s and coded) with every bit, CRC and whitening on a shared air, encryption (CCM, AAR, ECB), event links (PPI, DPPI, PPIB, EGU), TIMER, RTC,
GRTC, clocks, power, RNG, TEMP, WDT, flash or RRAM with their times, GPIO with GPIOTE, PWM, TWIM and TWI, SPIM and SPI, UARTE and UART with flow control, and on the
nRF52 SAADC and USB. Not modelled: SPI and I2C as a slave, QDEC, I2S (Renode's own), the QSPI flash part, NFC, COMP, isochronous USB, encryption of classic Bluetooth, the nRF54L15's SAADC.
What a program does at a block that isn't there is told in `not_modelled`.

## Use

On a board, nothing but the schematic and the ELF: `run_firmware(..., peer="ble_hid_host")` puts a simulated computer beside it that pairs with a Bluetooth gamepad, keyboard or mouse and
takes its reports; `peer={"elf": ..., "chip": "nRF54L15"}` any other program. The test bench and `cosimulate` take `peer` too, and `renode` sessions a link of type `ble` between two machines.

By hand:

```
export RENODE=<folder>
python3 -I build.py <nrfx>/bsp/stable/mdk                       # SVD and recipes -> kicad_mcp/data/renode/chips/
python3 -I run_tests.py [name ...] [chip=nrf52833] [on=renode]  # the tests from Nordic's manual
python3 -I run_tests.py faults                                  # each fault of faults.json has to be noticed
python3 -I run_pair.py 5 <elf> <elf> [loss=30]                  # two chips on one air
python3 -I compare_bsim.py                                      # event times against BabbleSim's models
```

nrfx is https://github.com/NordicSemiconductor/nrfx at 5822caf. Firmware to run: `firmware/zephyr/build.sh` and `firmware/nimble`, each from pinned commits.

## Another chip

1. Copy the recipe of the nearest chip, or write `"like": "nrf52840"` and only the differences, each with the page of the manual it is from.
2. `build.py`. It stops at a register the recipe names and the SVD hasn't got.
3. `run_tests.py chip=<new>`: what fails is a difference of the chips (say which page), or a fault.
4. A pair of programs built for it, `run_pair.py`, with itself and with an older one.

The maker's SVD is enough where the chip's blocks are of kinds that are here. A block of a new kind needs C#; the nRF54L15 needed about 1000 lines.

## Time

A chip is exact to its own 16 MHz steps, whatever Renode's time step: events wait in one queue per chip. Two chips on one air need a step of 10 us at most and take turns
(`emulation SetGlobalSerialExecution true`); boardman sets both. The processor does two instructions in three clock cycles on average, so a waiting loop takes the time that
Nordic wrote it for, but single instructions don't take their real number of cycles.
