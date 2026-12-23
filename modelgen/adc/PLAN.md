# ADC proof: one ADC module built from sections, configured per chip by a recipe

Written 2026-12-22, before any module code or result. The limits in "Stop rules" are fixed by this commit
and are not moved afterwards; any later change to them is a new commit that says so, and the report counts
the result against the limits as written here.

## Question

Can one ADC module, made of sections whose versions and parameters come from a per-chip recipe, model the
STM32 ADCs at least as well as today's generator (which picks one of Renode's ADC classes by register-name
likeness), with new chips needing a recipe but no new module code?

## Design

- **Sections** of the ADC, each with a few versions, each version with parameters (offsets, bit positions,
  widths, counts). Starting list, from the audited research note (to be checked against the registers):
  - register front end: old (SR/CR1/CR2, F1/F4/L1) | new (ISR/IER/CR/CFGR);
  - power-up: none | regulator | regulator + LDORDY | deep-power-down exit + regulator;
  - calibration: none | RSTCAL then CAL | ADCAL | ADCAL + linearity;
  - ready: fixed wait | ADONS | ADRDY (with the auto-off trap: ADRDY never sets);
  - start and trigger: SWSTART | ADSTART; external trigger select and edge;
  - channel choice: sequence (SQRx) | mask (CHSELR) | mask or short sequence (CHSELRMOD) with CCRDY;
  - sample time, result and resolution (bit positions move with the channel-choice version), alignment;
  - flags and how they clear (write 0, write 1, read of DR), overrun;
  - DMA and interrupt; oversampling; the common block (CCR).
- **A recipe** per chip names each section's version and its parameter values, each with its source
  (manual and page, or register data file). Anything not found is "not known" and stays so.
- **Who picks.** An agent writes the recipe from the maker's register data and manual, following a short
  written procedure (`PROCEDURE.md`, written before the held-out chips). The script picks nothing: it builds
  the chip from the recipe and checks it (every field named exists at that place in the register data, no
  register of the block is unmentioned, the combination is allowed, every choice has a source) and reports
  what does not fit in plain words. It never fills in a nearest match.
- **Behaviour is not in the register data.** A behaviour table (layout version + chip family -> behaviour)
  gives each entry with its reference manual and page. ST's manuals from www.st.com are the source. ST's
  HAL/LL or embassy stand in only where a manual cannot be had, marked as such. No entry means "not known",
  reported.
- Renode's own ADC base is used where it is right. What already works stays until its replacement is at
  least as good.

## Chips

- **Built on (module code may change):** STM32F103 (RM0008), STM32F407 (RM0090), STM32G431 (RM0440),
  STM32C011 (RM0490).
- **Held out (recipes and settings may be added, module code not):** STM32L151 (RM0038), STM32L0x3 (RM0377),
  STM32U575 (RM0456), and PY32F030 (Puya's manual). The module code is frozen before the first held-out
  recipe; the commit is named in the report.
- **Comparison:** today's generator on the same eight chips, with the same tests.

## Tests

- **Expected results first.** They are written from the manuals before the module, by a separate agent that
  does not write the module.
- **Per section version**, plus each combination a real chip uses, plus the whole sequence:
  - calibrate, enable, convert several channels, read by DMA, overrun, stop.
- **Dependencies to cover:**
  - the resolution bits move with the channel-choice version;
  - clearing EOC or reading DR starts the next conversion where the manual says so;
  - F0/C0-type parts ignore an enable right after calibration (ES0233);
  - G0-type parts take the calibration value only while enabled.
- **A foreign driver,** ST's HAL or LL unmodified, run next to our own firmware test.
- **Planted faults** in the module: a flag not cleared, calibration that never ends, wrong channel order,
  conversion while off. Each must be caught.

## Counted, per held-out chip

- new module lines (expected 0);
- manual look-ups (pages cited in the recipe);
- agent time and tokens per recipe;
- wrong picks caught by the recipe check;
- wrong picks the check did not catch (found by the firmware test);
- wrong behaviour that passed unreported.

## Stop rules (fixed)

Stop and report, without further work on the proof, if any of these holds:
1. More than 1 of the 4 held-out chips needs new module code.
2. Any wrong behaviour passes unreported: a wrong pick that neither the recipe check nor a test catches
   counts as this.
3. It is not clearly less work than today's generator. Measured per held-out chip as the lines a person or
   agent must write to get a model that passes that chip's ADC tests:
   - recipe route: recipe lines + new module lines;
   - today's route: 0 lines where the class it picks already passes, otherwise the lines of a new or changed
     Renode C# class that passes.

   "Clearly less" means: the recipe route's total over the 4 held-out chips is at most half of today's
   route's total, and no held-out chip needs new module code.

## Report

`modelgen/reports/adc_proof.md`:
- how many section versions cover the ADC layouts;
- how many layouts come out as recipes without new code;
- what does not fit, with the example;
- the counts above;
- where a single module gets awkward.
