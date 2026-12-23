# Audit of the repairs to round 12 (HEAD 98ba2f7)

Scratch: `/tmp/claude-0/s/788662904895/scratchpad/swarm/cp12/run/` (`ex.py`, `last.py`, `rep.py`, `f.py`, `off.py`). Nothing in the repo was changed.

## Closed (round 12 cases rerun)
1. **Port moved to another pin.** Whole layout with EN on R1.1 and R3.1 and either flag judged bad: the net {R1.1, R3.1} stays, with two EN labels. The direct case with BUS on three pins also keeps all three. The price: a bad flag whose name is repeated is not repaired; the check still reports it.
2. **Port lost.** With `refuse_label_on_label` forced to raise, the file is byte for byte as before.
3. **Exceptions.** ValueError, KeyError, IndexError, AssertionError and RuntimeError in the second variant, and an error in the scoring: the first variant is kept. The same five in the first variant: the original file is back.
4. **Flag size and power symbols, as far as you took them.**
   - The flag boxes now match the plot within 0.05 mm on the eight I printed. "C51 Value on DRV_nSLEEP" is reported on the old motor sheet.
   - A GND symbol in R1, and a +3V3 symbol under a GND symbol, are reported.
   - `tests/test_layout_variants.py`: 6 passed.

## Still open
- **Must-fix by the user's hard rule: the final NodeX sheets still have 8 overlaps**, all reported by the check. Before it was 32.

| sheet | before | final |
|---|---|---|
| mcu | 10 | 6 |
| usb_can | 4 | 1 (USB_DM_CONN crossed by a wire) |
| analog | 5 | 1 (C37 on a power symbol) |
| power, motor, io | 1, 6, 6 | 0 |

  On mcu, pins 26 to 31 of U1 cannot be read. The AIN_B_BUF flag, a vertical SPI_SCK and two FL_CS labels lie on top of each other, and SPI_MISO runs into R9. R9 (pull-up on FL_CS) stands in front of these pins, joined only by a label.
- The parts of finding 4 you list as not done, and should-fix 5 to 10. So a pass still does not prove "no overlap".

## New
1. **Should-fix: `shift_sheet` leaves some items behind without a word.** `_MOVES` has no `bezier` and no `table`. After a shift of 10.16 mm both were still at their old place. Connections are not affected. Fix: move every top-level block that has coordinates except `lib_symbols`, or refuse an unknown one.
2. **Should-fix: `shift_sheet` rewrites text that looks like a coordinate.** A note saying "(start 41 42)" became "(start 51.16 42)", because the pattern also runs inside quoted strings. This is rare, but it changes content silently.
3. **Note: `shift_sheet` refuses many real sheets.** One grid step down was refused on 19 of 41 demo sheets. Every point counts, those already outside the frame and hidden fields included. In the other direction, it tests anchor points only, so a long text or a body may stick out. Nothing is written on a refusal.

## No fault found
- **EDGE:** flags 2.54 mm apart pass, and so do flags 2.50 mm apart (0.04 mm overlap, not visible). At 2.45 mm and closer they are reported.
- **Power symbol on its own pin's part:** I put a symbol straight on every pin of ten library parts; none was flagged against its part. The crystal gave one finding between the symbols of pins 2 and 4, not against the crystal. I did not look further into it.
- **Gamepad:** 52 nets, names and pins identical before and after. The two files differ only in numbers: every placed coordinate moved by exactly (0, -20.32), the library drawings by nothing. `in_title_block` is gone; `cap_far_from_pin` and `text_too_close` remain, as before.
- **NodeX as a whole:** 122 groups before and after with the same pins. Seven nets changed name because a label came or went, for example `/mcu/LED_OK_A` is now `Net-(D11-A)`. Anything that uses these names (board, rules, firmware) must follow.

## What a reader still sees on `nodex_after_mcu.png` that the check does not report
- The wire of PH1 runs 0.25 mm under Y1's outline and looks like part of it. The wire down from C20 passes its plates just as closely.
- "C25" stands left of its capacitor and "C24" right of its own, between the two: it takes a moment to see which is which.
- R9's value "10k" stands apart from R9, beside D9's wire.
- C26 (on NRST) is reached by a long wire round R7; the check reports its distance only.

## Not checked
- The other pictures, the full test suite, and the board of `nx_final2`.
- Whether `ports_without_room` names AIN_B_BUF in the real run.
- Sheets with sub-sheets or buses in `shift_sheet`.
