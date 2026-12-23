# Independent audit (2026-12-22)

Opened by me: fresh clones of renode-infrastructure 307cda7, renode 93cc240, stm32-data f7bb8a1, tlib; raw files from ST's HAL/CMSIS repos, embassy, QEMU, Zephyr, Espressif docs, lcgamboa/qemu, GD32 and PY32 vendor headers.
Blocked, not worked around: st.com (so NO reference manual was read), esp32.com, antmicro.com, hackaday.com, codeberg.org, github.com pages for espressif/qemu.
"Behaviour" below therefore rests on ST's own HAL code and embassy driver code, not on manuals. Nothing was executed.

## VERDICTS
### Claims A-F
| id | verdict | note |
|---|---|---|
| A | VERIFIED in substance | 19 layout files reduce to 4 register interfaces, 3 without the WB0 parts. "Mostly settings" holds inside each. Slice 1's conclusion (C1.13 "not supported") is too harsh. |
| B | VERIFIED in part | Each block is 1-3 designs, not dozens. But USART, I2C and SPI each have one real rewrite, DMA has three designs. |
| C | VERIFIED | Cortex-M is one class + cpuType. RISC-V: generic class + ISA string, plus thin subclasses for some third-party cores. No AVR. |
| D | VERIFIED for the GD32 and PY32 samples; WCH not checked at register level | Clones reuse ST layouts but MIX generations. |
| E | VERIFIED: both patterns occur | Renode reuses far more than slice 5 suggests (see Answer 2). |
| F | CONTRADICTED as worded | nRF52840 BLE runs in Renode with a CI-listed test. ESP32 WiFi IS emulated in an open QEMU fork. STM32WB: nothing found. |

### Slice 1
| id | verdict | note |
|---|---|---|
| C1.1 | VERIFIED count, misleading conclusion | 19 + 3 files. They are filename variants, not 19 designs. |
| C1.2 | VERIFIED | perimap.yaml. |
| C1.3 | VERIFIED | RES, OVSR, SWSTART positions checked. |
| C1.4 | VERIFIED facts, WEAK conclusion | Mask vs sequence is real, but Renode handles both in one class with hasChannelSelect / hasChannelSequence. So "goes beyond a setting" is CONTRADICTED by working code. In v3_u5 CHSELR belongs to the ADC4 block only. F4 has 3 SQR registers, L1 has 5, not "SQR1 to SQR4". |
| C1.5, C1.6 | VERIFIED fields | v3_n6 indeed has no ADVREGEN in the file. |
| C1.7 | VERIFIED fields | F1 RSTCAL then CAL confirmed in ST's HAL. |
| C1.8 | CONTRADICTED in a detail | H7's main ADC has a 3-bit RES field. |
| C1.9 | VERIFIED | v2_wb1 has no oversampling fields. |
| C1.10, C1.11 | VERIFIED as comments in perimap | Manual not read. |
| C1.12 | VERIFIED | WB0/WB07 share nothing with the others. "Delta-sigma" is inferred from names: WEAK. |
| C1.13 | WEAK | See A. |

### Slice 2
| id | verdict | note |
|---|---|---|
| C2.1 | CONTRADICTED conclusion | v1 to v3: 235 items identical, 3 moved. v1 to v2: 226 identical, 10 moved, rest additions (dithering, encoder index). One design with options. |
| C2.2 | VERIFIED | v1/v2: only OVER8 and ONEBIT added. v2 to v3 a rewrite. v3 to v4: nothing moved, additions only. So 2 designs. |
| C2.3 | VERIFIED facts, count too high | v3 = v2 plus fields, nothing moved. So 2 designs, not 3. |
| C2.4 | CONTRADICTED in a detail | v5 vs v4 is 5 items removed, 4 added, 1 resized, not "one field fewer". Overall 2 designs (v1-v3, v4-v6). |
| C2.5 | VERIFIED | Three designs: stream, channel, linked-list GPDMA/LPDMA. "Refuted" is right only between these. |
| C2.6 | CONTRADICTED conclusion | "Many designs" is wrong. I compared all 13: see Answer 1. |
| C2.7 | WEAK | "Layout changes are the common case" is not what the diffs show. |
| Gap: DCR/DMAR 988/992 | OPEN | Present in the current file; not checkable without a manual. |

Family tallies re-run on 1,778 chip files: match, except F1 USART v1/v2 and similar splits remain unexplained.

### Slice 3
| id | verdict | note |
|---|---|---|
| C3.1 | VERIFIED | 65 CPU.CortexM uses in platforms, 10 cpuType strings, m0 to m85. |
| C3.1 gap ("table not found") | CONTRADICTED | It is in tlib arch/arm/helper.c lines 679-691. |
| C3.3, C3.4 | VERIFIED | PicoRV32, Ibex, Ri5cy, Minerva, CV32E40P, VeeR_EL2 all derive from RiscV32. |
| C3.5 | VERIFIED | No avr/atmega path in either Renode repo; README lists no AVR. |
| C3.8 | VERIFIED | QEMU's ATmega model covers only USART and 16-bit timer, by its own docs. |
| C3.10 | VERIFIED | 7 names; no m23, no m0+. |
| C3.2, C3.6, C3.7, C3.9, C3.11 | mostly not re-checked | C3.7 MSP430X class exists. |

### Slice 4
| id | verdict | note |
|---|---|---|
| C4.1, C4.4, C4.6 | VERIFIED | Saved copies read. One driver plus a vendor data table is itself evidence FOR one module with options. |
| C4.7 | CONTRADICTED | "Naming and layout therefore differ": names differ, the layout does not (Answer 5). It also compared GD32's old-style I2C with ST's I2C v2, the wrong counterpart. |
| C4.8 | CONTRADICTED in part | The GD32 UART driver exists: drivers/serial/usart_gd32.c. |
| C4.9 | VERIFIED | README text. No register comparison. |
| C4.2, C4.3, C4.5, C4.10-C4.13 | not re-checked | Binding names alone do not prove cross-chip reuse. |

### Slice 5
| id | verdict | note |
|---|---|---|
| C5.1, C5.2 | VERIFIED | 18 feature options (not "about 20"). |
| C5.3 | VERIFIED classes; "by feature, not version" CONTRADICTED | It is by version: STM32_UART on F1/F4/L1 (old layout), STM32F7_USART on F0/F7/G0/H7/L0/L5/WBA/C5 (new layout). |
| C5.4 | VERIFIED | |
| C5.5, C5.7 | VERIFIED | |
| C5.6 | VERIFIED but omits the key fact | STM32F4_EXTI alone serves 9 platform files: F0, F1, F4, F746, F777, G0, L0, L1, L5. |
| C5.8 | VERIFIED, incomplete | STM32G0DMA is used for F0, F1, G0 and L0, so not really per family. |
| C5.9 | VERIFIED, omits | The F7 I2C class serves F0, F412, F7, G0, H7, L0, L5, WBA, C5. |
| C5.10-C5.12 | VERIFIED | Checked in QEMU master. |
| C5.13, C5.15 | VERIFIED | 3300/3090 lines, 185/135 conditionals reproduced. |
| C5.14 | VERIFIED | Counts. |
| C5.16 | VERIFIED | |

### Slice 6
| id | verdict | note |
|---|---|---|
| C6.1 | nRF52 part VERIFIED; ESP32 part CONTRADICTED | See Answer 4. |
| C6.2, C6.3 | VERIFIED | More gaps than listed: see Answer 4. |
| C6.4 | VERIFIED in part | WirelessMedium code: default is SimpleMediumFunction, positions and channel are compared. |
| C6.5 | VERIFIED, upgrade to high | Test found in the repo. |
| C6.6 | VERIFIED | Zephyr doc source. |
| C6.7 | VERIFIED, upgrade to high | Espressif's table marks Wi-Fi and Bluetooth unsupported on all three chip columns. |
| C6.9 | VERIFIED (README) | Third-party licensing origin: UNSUPPORTED. |
| C6.10 | WEAK | Absence by search only; the 2023 plan page was blocked. No WB platform in Renode; only WBA52, and it has no radio class. |
| C6.8, C6.12 | not checked | |

## ANSWERS
### 1. Are 19 ADC layouts and 13 EXTI variants really different designs?
No. Mostly the same designs with fields added.

**ADC: 4 groups**
| group | files | how firmware sees it |
|---|---|---|
| Old | v1_f1, v1_f4, v1_l1 | SR/CR1/CR2. Power on with ADON, wait a fixed time, start with SWSTART. No ADRDY. |
| New, mask channels | v2_* (5 files), U5's ADC4 | ISR/CR. ADEN, wait ADRDY, start with ADSTART. Channels by bit mask. |
| New, sequence channels | v3_* (9 files) | Same ISR/CR core bits as above. Channels by SQR list. Injected channels. |
| WB0 | wb0, wb07 | Unrelated registers. |

Groups 2 and 3 share ADEN, ADDIS, ADSTART, ADSTP, ADCAL and the ISR bits ADRDY to OVR at identical positions. Renode serves both from one class. So: 3 interfaces, or 2 without WB0.

Differences firmware can notice, each expressible as a named option:
- Power-up: none (F0) / regulator / regulator + LDORDY / deep-power-down exit + regulator / F3's two-step regulator field.
- Calibration: none (F4, L1) / RSTCAL then CAL (F1) / ADCAL / plus linearity (H7, U5).
- Ready: fixed wait (F1, F4) / ADONS (L1) / ADRDY.
- Channel choice: mask / mask or short sequence (CHSELRMOD) / full sequence; CCRDY handshake on G0-type and WB1.
- Flag clearing: write-1-to-clear in the new groups; the old group uses a different status register and scheme.
- Trap: with auto-off on, ADRDY never sets (stated in ST's F0 HAL and embassy).

Judgement: one module can cover all but WB0, but the clean form is two register front ends (old/new) over one shared conversion core. For: Renode does this for the new group; embassy has v1/v2/v3 files using version switches inside. Against: Renode keeps the old group as a separate class, and embassy keeps three files plus a fourth for one H7 ADC.

**EXTI: 13 files, 3 layouts, 2 behaviours**
| group | files |
|---|---|
| One pending register, old offsets | v1 (11 family names, F0 to L4+) |
| One pending register, new offsets | w, wle, h7, h7rm0399 |
| Separate rising/falling pending | c0, g0, u0, h5, h50, u3, u5, mp1 |

The rest is additions: port-select registers moved in, security/privilege/lock, a second CPU's masks, H7's D3 registers. Options: offset map, pending style, line counts, port select inside or not, security, CPU count. One module is realistic. Renode already has a shared core with a separateConfigs switch.

**Others:** timers 1 design + options; USART 2; SPI 2; I2C 2; DMA 3 (stream, channel, linked list).

**I2C v1 vs v2: the real counter-example.** ST's HAL shows it. v1: software handles start, address flag, each byte and stop itself. v2: software writes address, byte count and AUTOEND once; hardware sends the stop. Only 5 of the register/field items keep name and position. This is a different state machine, not a setting. One module with a "generation" switch is possible, but inside it is two implementations sharing only the bus side. Renode uses two classes, and those two cover every STM32 platform it has with I2C.

### 2. Renode's ADC and SPI
**ADC** (STM32_ADC_Common, 18 options): watchdog count, calibration registers, channel count, prescaler, VBAT, channel sequence, power register, channel select, offset, differential, sampling-time style, dual mode, linearity calibration, injected channels, separate thresholds, resolution range, preselection, scan direction.
- Presets: F0, F3, G0, H7, L5, WBA. Wired up in platform files for F0, G0, H7, L5, WBA; no platform uses the F3 preset.
- Not covered: the F1/F4/L1 style. That is the older class STM32_ADC, wired up for F777 and also L071, although L0 belongs to the new group, so that looks like a mismatch. The F4, F103, F746 and L151 platform files have no ADC model; C5 has only address tags.
- Simplified: ADRDY sets at once, ADCAL always reads finished, deep power-down bit is reserved, sampling times, offsets and differential are stored but ignored, dual mode is a mock.
- CCRDY is missing. Drivers that wait for it on G0 (embassy does) should hang. Inferred from code, not run.

**SPI** (STM32SPI): one option, the series. F0/F7/G0/L5 get the FIFO layout, F1/F4/L0/L1 the older one; others are refused. CRC, I2S, bidirectional and receive-only mode are placeholders. H7/C5 use STM32H7_SPI, WBA uses STM32WBA_SPI, although stm32-data shows those two layouts as nearly identical (90 items same, 0 moved between v5 and v6).

### 3. Processors
- Yes: in Renode every Cortex-M is one class with a cpuType setting, plus options for FPU interrupt, MPU regions, TrustZone and security regions.
- The settings are not perfect: tlib gives "cortex-m4f" the M7's ID and "cortex-m1" the M3's, with a TODO about M4F.
- STM32 therefore needs one core model. Interrupts on Cortex-M also use one NVIC class.
- AVR: absent from Renode. QEMU has it, with very few peripherals.

### 4. Radio
**nRF52840: yes, real BLE firmware runs.** tests/platforms/NRF52840.robot (listed in tests.yaml):
- "Should Run Bluetooth sample": Zephyr heart-rate central and peripheral connect, subscribe and exchange notifications.
- "Should Run Bluetooth Hci Uart Sample": the same with separate host and controller chips (Zephyr 3.6.0).
- These are ELF binaries for the chip. I read the tests, I did not run them.

Missing in the model: CRC always reported good, whitening ignored, fixed RSSI, timing for 1 Mbit/s only, no ramp-up time, several shortcuts only logged, and no other channel effects beyond position/channel checks. Nordic's closed SoftDevice: no test found.

**ESP32:**
- Espressif's QEMU: no Wi-Fi, no Bluetooth (its own table).
- But "nothing open" is WRONG for Wi-Fi: lcgamboa/qemu (from a159x36/qemu) documents Wi-Fi station and access-point mode and ESP-NOW for ESP32 and ESP32-C3. Source files exist. It is network-level: hard-coded network names, no password.
- qemu-esp32-wireless (Codeberg, announced July 2026) reportedly runs the complete wireless stack with Espressif's own binaries and is unmaintained. Known to me from search summaries only; both pages were blocked. UNVERIFIED, but it bears directly on claim F.
- Replacing the closed libraries: esp32-open-mac, esp-wifi-hal and FoA send/receive Wi-Fi with open code, but still need closed code for radio start-up; no WPA2 in esp32-open-mac's list. Bluetooth: a 39C3 reverse-engineering talk exists (search only); no finished open controller found.

**STM32WB:** no open radio simulation found. Absence by search and by Renode's file list, so medium confidence.

Better wording for F: "possible where the radio is documented or reverse-engineered; costly, chip-specific, and packet-level rather than true radio".

### 5. GD32 and PY32
**GD32 ADC (F10x) vs STM32F1:** same offsets for all registers (0x00-0x4C) and the same positions for the status, start, calibration and trigger bits I compared. Names differ. GD adds a resolution field (bits 24-25); F30x also adds oversampling at 0x80. GD32 I2C (F30x) likewise matches ST v1, plus one extra register at 0x90. GD32F3x0 mixes: F1-style ADC and I2C, new-style USART.

**PY32F030 vs ST headers (scripted comparison):**
| block | closest ST design |
|---|---|
| I2C | F1: all 9 registers and all 47 PY32 bit positions match |
| USART | F1 layout, plus auto-baud and OVER8 in CR3 |
| ADC | F0 layout, but no ADRDY and no ADDIS, extra calibration register, clock field moved |
| EXTI | newer offsets, single pending register, port select inside |

So a clone is mostly a different mix of existing ST modules plus a few options. Behaviour (timing, undocumented quirks) was not tested.

## CROSS-SLICE ISSUES
- Slices 1 and 2 counted files and called them designs. Slice 5 repeated the counts. This is one source used three times, not three confirmations.
- Slice 2 treats any moved field as "refuted"; slice 5's Renode evidence shows field maps and options handle this.
- Slices 1 and 2 (register view) conflict with Renode practice. Practice should win for "can one module do it".
- Slice 4 compared different generations across makers.
- Slice 6 took "blocked" as "does not exist" for ESP32.
- Incomplete models: a configurable module that exists is not proof that it is complete.

## COVERAGE GAPS
- No ST, GD or Puya manual read. Exact flag-clearing rules and timing unconfirmed.
- WCH: no register comparison. Nordic, NXP, Microchip, Espressif reuse across their own chips: only binding names.
- Interrupt differences between processor families (NVIC vs RISC-V vs AVR) were not researched, though the user asked.
- modm and libopencm3 unread.
- Nothing was run.

## REDISPATCH
1. qemu-esp32-wireless: what does it really run (Wi-Fi, BLE)? Needs codeberg.org or esp32.com allowed.
2. Manual check of ADC and I2C flag-clearing for F1, F4, G0, H7. Needs st.com allowed.
3. WCH CH32V003/V203 against STM32F1 headers, same scripted comparison.
Optional; none blocks a report that states these limits.

## OVERALL CONFIDENCE
High: ADC/EXTI grouping at register level, Renode structure, Cortex-M, no AVR in Renode, nRF52840 tests exist, ESP32 Wi-Fi fork exists, GD32/PY32 header match.
Medium: that every ADC difference fits an option (from driver code, not manuals); STM32WB absence.
Low: ESP32 Bluetooth emulation status.
Net: the user's intuition is mostly right for STM32 and close clones. Expect about 1-3 modules per block type, not one per chip and not always exactly one.
