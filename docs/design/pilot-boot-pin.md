# Pilot: a chip fact that catches a dead board

**The fault.** On the STM32G431, pin PB8 is an I2C clock pin and also the boot pin. An I2C clock line needs a pull-up.
If the chip reads PB8 at reset, the pull-up makes it start something other than the user's firmware.
KiCad's symbol calls the pin only "PB8" (pin 31 on the STM32G431KB), so nothing on the drawing warns anyone.

**Why this one.** It is small, it does real harm, and it needs both halves: a sourced fact, and a check that uses it.

## The facts

| # | Fact | Source | State |
|---|---|---|---|
| 1 | Option bit nSWBOOT0 = 1: boot choice comes from pin PB8. 0: it comes from option bit nBOOT0 | ST's driver, `stm32g4xx_hal_flash.h`, `OB_BOOT0_FROM_PIN` / `OB_BOOT0_FROM_OB` | Known |
| 2 | Boot choice 1: the chip starts from system memory or SRAM, not the user's firmware | Same file, `OB_BOOT1_SYSTEM` / `OB_BOOT1_SRAM` | Known |
| 3 | PB8 can be I2C1_SCL | KiCad 10.0.9 symbol STM32G431KBTx | Known |
| 4 | nSWBOOT0 as the chip leaves the factory | See below | **Unknown** |
| 5 | Which nBOOT0 value starts the user's firmware when nSWBOOT0 = 0 | See below | **Unknown** |
| 6 | The voltages PB8 reads as low and high, and any pull inside the chip at reset | See below | **Unknown** |

Header read from ST's public GitHub repository, branch master, on 2026-12-22; SHA-256 starts `7bcce9a12e02de94`.
Pin the exact commit when the fact is entered.

**What may fill 4 and 5:** ST's reference manual RM0440, in the description of the flash option register
(FLASH_OPTR) and the boot configuration table. Record the revision, the page and the exact words.
**What may fill 6:** the STM32G431 datasheet, electrical characteristics, recorded the same way.
A reading from an unused chip may support fact 4, but not replace the manual.

**What may not:** forum posts, search extracts, memory, or another chip's manual. Search extracts say the factory
setting is "read the pin", and we expect that to be right, but it isn't a source.

**A trap for modelgen:** ST's register file (SVD) has no reset value for FLASH_OPTR. It has only a file-wide default of
0, which would read as "nSWBOOT0 = 0, pin ignored": the opposite of what the extracts say. An inherited default is
"unknown", never a fact.

## The check

For each chip with a boot-pin fact, find what holds the pin at reset, from the netlist:

| What is on PB8 | Level |
|---|---|
| Resistors to a supply only | High |
| Tied to ground, or resistors to ground only | Low |
| Resistors to both, another chip's output, a connector, or nothing | Can't tell |

Then:

| Level | Boot setting | Answer |
|---|---|---|
| Low | any | Passed |
| High | Fact 4 sourced as "reads the pin" | **Failed** |
| High | Fact 4 unknown | **Not checked**, shown as a likely problem |
| Can't tell | any | Not checked; says what is on the pin |
| any | The user's intent file says the option bits are set to ignore the pin and start the firmware | Passed, and every result repeats that the board relies on it |
| Chip without a boot-pin fact | | Not checked: "no boot-pin fact for this chip" |

The last answer appears once per microcontroller, not once per pin. The intent file route needs fact 5; until that is
sourced, it is "not checked" too.

**What the user reads:**

> U1 (STM32G431KB) may not start your firmware. PB8 is also its boot pin, and R4 pulls it up to +3V3. Move the I2C clock
> to another pin, or set the chip's option bits to ignore PB8 when you program it. Source: RM0440 rev …, page ….

## Done when

| # | Board | Expected |
|---|---|---|
| 1 | G431, I2C clock on PB8, 4.7 kΩ to +3V3 | Failed; names U1, PB8, the resistor and the source |
| 2 | The same, with I2C on other pins and PB8 tied low through 10 kΩ | Passed |
| 3 | The same, with I2C on other pins and PB8 unconnected | Not checked: nothing holds the pin. Not a failure |
| 4 | Board 1 with fact 4 removed | Not checked, with the likely problem. Never passed |
| 5 | Board 1 with the option bits stated in the intent file | Passed; the reliance is repeated |
| 6 | A chip we have no fact for | Not checked, once |
| 7 | Board 1 with the net renamed and the resistor's number changed | Same as 1: nothing depends on names |
| 8 | A board with no microcontroller | Nothing said about boot pins |

Board 1 can only reach "failed" once RM0440 has been read. Until then the pilot ships with answer 4, and that is a
correct result, not a gap to paper over.

## What we want to learn

- How long one sourced fact takes, from opening the manual to a check that uses it.
- Whether the same entry can also set the simulator's boot choice: the second user of the data.
- What the chip description needs to hold. Add only fields this pilot uses: value, source, page, state, which chips.

Leave out: other option bits, other chips, and a general boot model.
