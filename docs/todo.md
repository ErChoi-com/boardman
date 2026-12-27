# To do: firmware simulation

Rule: reuse what exists first. Only model what is really different on each chip.
Faults already found are in [known-faults.md](known-faults.md); where everything stands is in [status.md](status.md).

## First

- [x] Merge PR 18 (27 December).
- [x] Finish the audit of the simulation code. The repairs are in a pull request of their own; what is left is in known-faults.md.
- [x] Test PR 19 (chip models) on top of it, then merge that (27 December, as PR 27).

## Then, in this order

1. [ ] **I2C and SPI parts on Arduino chips and the Pico.** Today no sensor or screen answers there. Try the register
   tables already used for STM32 before writing anything new.
2. [ ] **USB on more chips, without a USB model for each.** Build the firmware with our own chip layer for a shared USB
   library (TinyUSB), connected to Linux's own drivers over USB/IP.
   - Not tried yet: start with a small test on one chip.
   - Needs the firmware's source, and does not test the chip's own USB code.
   - Keep the two USB models there are (STM32F042/F072 and RP2040). They run the unchanged firmware file. Don't build a third.
3. [ ] **Arduino Mega, Leonardo and Micro.** Same family as the Uno's chip.
4. [ ] **Newer STM32s** (G0, G4, L4, H5, U5), with the model generator.
   - One chip of each now passes firmware tests of its ADC and interrupts, H5 and U5 of their DMA too. What is still
     missing, first of all U5's I2C:
     [newer_stm32.md](../modelgen/reports/newer_stm32.md).
5. [ ] **ESP32.** Hardest. Code and serial look realistic; pins are doubtful, and no simulator we looked at has its Wi-Fi.
   Test on a real board until then. See [firmware-simulators.md](firmware-simulators.md).
6. [ ] **Pico 2** (RP2350).

## On real hardware

- [ ] Make one small, cheap board with boardman and check it against what the simulation said.
- [ ] Do the final USB check of any design on a real board.

## Not planned

- Wi-Fi and Bluetooth simulation.
- USB certification: that takes a test lab.
