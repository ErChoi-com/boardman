# Nordic's radio chips: result

Question: can a chip with a Bluetooth radio be made like the other generated models, as data with its behaviour apart, well enough that unmodified Bluetooth programs run and
talk to each other? Yes, on three chips of two families. The rules were written first ([PLAN.md](../nrf/PLAN.md)); each gate below is one of them.

| gate | result |
|---|---|
| 1. registers against Nordic's C headers | every offset and field agrees: 6000 on the nRF52840, 5434 on the nRF52833, 9240 on the nRF54L15; the SVD and the header differ in a few places, which are named |
| 2. tests written from the manual by someone who hadn't seen the models | radio and its helpers: 816 of 849 on the first run, all 873 now. The other parts: 582 of 611 on the first run, all 620 now. Renode's own nRF52840 passes 322 of the 745 that existed then |
| 4. time step | the same words at 1, 10 and 20 us |
| 5. the air | the Bluetooth specification's sample packets, keys and check values bit for bit; 150 us between packets |
| 6. firmware by others, unmodified | Zephyr 4.5.1's and NimBLE 1.11's link layers connect, pair, encrypt, keep the pairing and exchange reports, with themselves and with each other; 30 of 100 packets lost are made up for. Two of them held their link for 530 simulated seconds, past the 512 s at which the 32 kHz clock's counter starts again |
| 7. a second opinion on time | BabbleSim's models, by other authors: 579 event times and values agree, none differs (`compare_bsim.py` lists what isn't compared and why) |
| 8. planted faults | 12 of 12 are noticed (`run_tests.py faults`) |
| 9. held-out chips | nRF52833: no new C#, 17 lines of recipe. nRF54L15: about 1000 lines of C# for its new kinds of block. The generator covers a chip by data alone only within a family |

With the nRF52840's tests on the nRF52833, 1484 pass and 9 fail; all nine are real differences of the chips (512 KB of flash, its own IDs, no regulator for high voltage). The
nRF54L15 has no tests of its own from its manual: it is proven by firmware only.

Zephyr's own test programs for the nRF52840 board: 64 of those in its list need nothing outside the chip, and all of their tests pass, about 550. At first six programs failed. They
showed three faults that the manual's tests had missed: no flow control on the serial port, a second HFCLKSTART that began the crystal's start anew, and no RXSTARTED after FLUSHRX.

## Firmware of a real design

The program of the pocket gamepad (an E73 module with an nRF52840, Zephyr 4.2.0), as it is built for the real board, runs on that board's schematic: it pairs with the simulated
computer, a button pressed at 4.000 s is in a report at 4.016 s, sticks, triggers and battery follow the volts on their pins, a rumble report turns both PWM outputs, and with the
USB cable in it ends Bluetooth and enumerates.

## Known to be wrong or missing

- Two Zephyr 4.5.1 programs don't connect on coded PHY (long range) on any of the chips. The radio's event links are set up twice for it (`radio_nrf5_ppi.h`), which reads like a
  fault in Zephyr; no real chip was at hand to confirm it. Coded packets themselves pass the manual's tests.
- SPI and I2C as a slave, QDEC, the QSPI flash part, NFC, COMP, isochronous USB, encryption of classic Bluetooth, and the nRF54L15's ADC.
- The processor doesn't count real cycles: two instructions take three, always. What depends on single instructions, such as the current over time, isn't to be had here.
- The delays inside the radio that Nordic doesn't publish are Zephyr's measured ones. NimBLE measured them differently; only the sum is agreed.

## What only real hardware shows

Range, the antenna, interference, the crystal's error, battery life, radio approval, and how a given phone or computer behaves: the simulated one follows the specifications, and
each system has its own ways.
