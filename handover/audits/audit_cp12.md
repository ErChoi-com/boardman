# Audit round 12: the drawing piece (HEAD 6ec4ee2)

Scratch: `/tmp/claude-0/s/788662904895/scratchpad/swarm/cp12/run/` (scripts and SVG plots). Nothing in the repo was changed.

## Must-fix

**1. `_replace_port_if_bad` can take a port off one pin and put it on another. The net changes silently.**
It looks for the first flag with the port's *name* and does not check that the flag belongs to `pin`. The flag is then attached to `pin` again. With one port name on two pins, one pin loses its port and the other gets two.
- Reproduced through the whole `auto_layout_schematic` (`last.py`): EN on R1.1 and R3.1. I made the second end-of-layout test judge its flag bad once. Before: net {R1.1, R3.1}. After: that net is gone, and there are still two EN labels, so counting labels does not show it.
- The bad verdict was forced. In 10 random crowded sheets (136 calls) no flag was judged bad, so I have no natural case. None of the four NodeX sheets repeats a port name.
- Fix: find the flag that is connected to `pin`, and compare the sheet's nets before and after.

**2. The same function can lose the port altogether.** It saves the sheet without the label and only then calls `_reattach_port`. If that raises (`refuse_label_on_label`), the label is gone: ports went from PORT_IN, PORT_OUT to PORT_OUT (`ex.py`, refusal forced). Fix: work on the text in memory, or put the old text back on any exception.

**3. `auto_layout_schematic` leaves the sheet in an unfinished state on an exception** (`ex.py`, exceptions injected late in a variant).

| what fails | result |
|---|---|
| second variant: ValueError or KeyError | first variant restored, correct |
| second variant: IndexError, AssertionError, RuntimeError | raises; the half-finished second variant stays on disk, the good first one is lost |
| the drawing check, on the second variant | raises; `_drawing_cost` is outside the `try` |
| first variant, any exception | raises; the original sheet is not put back, although it is held in `original` |

Fix: one `try` round the loop that writes back the best result so far, or the original, on any exception.

**4. "No overlap" misses overlaps a reader sees.** This is the hard rule, so a pass is not yet a proof. Besides the gaps you listed:
- **Flags are drawn larger than the check thinks.** KiCad draws a global label's flag 2.54 mm high and 11-16 mm long; the check uses 1.8 mm and about 1 mm less length. On `nx1_p6/motor` the top edge of the DRV_nSLEEP flag runs through C51's value "10n 25V", and nothing is reported. The DRV_nFAULT flag's tip also touches pin number 8.
- **Power symbols against bodies.** `parts_overlap` leaves out every `#` reference. A GND and a +3V3 symbol 2.54 mm apart give no finding. A GND symbol inside R1's body is found only through its text.
- **Pins against bodies and wires.** R1's body on U1's output pin: nothing. A wire across all four pin lines of J1: only its value text is named.
- **A part's own text on its own body:** nothing (R1's value across R1).
- **Other visible fields** (footprint, part number): not read at all.

## Should-fix

**5. Five of the seven switches do not change how a sheet is drawn.** `drawing_rules.py` says that with a rule off "the layout then stops drawing to it".
- Only `few_crossings` and `long_wires_become_labels` do that. `spacing`, `parts_with_their_circuit`, `decoupling_at_its_pin`, `ground_points_down` and `signal_flow` only leave the score that picks one of the two variants, and the check's verdict.
- `long_wires_become_labels` and `few_crossings` act in `auto_layout_schematic` only, although the table also names `route_schematic`.
- `needs` is set by no rule, so `notes` is always empty.
- Say this in the table, or connect them.

**6. `check_board` does not say which rules are off.** `design_check.py` copies only the issues and drops `off` and `notes`. A sheet with every switchable rule off can pass there without a word.

**7. `stands_alone` misses islands.** R1 and D1 wired to each other, about 150 mm from the chip they serve and joined to it by a label: no finding. Any wire to any other part counts, a ground wire too. Judge the wired group, not the part.

**8. `stands_alone` false alarms.** 49 findings on 105 demo sheets.
- Plainly wrong: sources and loads whose reference is a word (Vin1, Vp1, Vp2, RLoad2, Battery1, Solarpower1).
- Most of the rest are pull-ups and USB CC resistors drawn as a labelled group, which is a common style. The switch covers those.

**9. The new layout made one NodeX sheet worse in this rule.** On `motor`, C51 (charge pump, VCP to +9V) was wired to U11 before. It now stands apart on a DRV_VCP label. The check does report it.

**10. A wire 0.25 mm from the crystal's outline passes** (SenseNode after, (280.67, 91.44)-(285.75, 91.44) under Y1). In the picture it lies on the outline. No rule covers a wire's distance to a body.

## Notes
- **Netlists are unchanged.** SenseNode: 22 groups before and after. NodeX: io 26, motor 19, usb_can 19 and analog 30 nets, same pins, same ports. One net got a name (`Net-(U11-VCP)` is now `/DRV_VCP`). The four sheets were compared one by one.
- **The last-resort flag on the pin's end is acceptable.** With no place allowed, the port and the nets were kept. But the result does not say it happened, and with gap 4 open the check may not report it (in my case it reported nothing). Return the names of such ports.
- **Findings on the sheets after:** SenseNode 0 (5 before), io 0, motor 6, usb_can 3, analog 7. All `text_overlap` findings I looked at on motor and usb_can are real: DRV_nSLEEP crossed by a wire, USB_DM_CONN crossed by a wire.
- **SenseNode after, by eye:** clear title block and R10 beside D1 are real gains. R4 and its value "22" are apart, and "22" stands next to "R5". C8 and Y1's reference stand together. Neither is an overlap.
- **`_merge_caps`** now also merges a group with an inductor (L1+C4+C5) into a far chip's group, at any distance. The wires it leads to stay limited in length, and each piece left over gets its own power symbol, so I see no harm. That is from reading; I tested the function alone. For `_attach`'s chain-first rule, C51 above is the only worse case I found.
- **`wires_overlap`:** no finding on 105 demo sheets, and it found the built case. Two wires that share an end are left out on purpose; they are one net.
- **Switches cannot hide an overlap.** Overlap and connection findings have no switch, and unknown names are refused. An off rule does leave the verdict of `check_drawing`, and so of `check_board`. Moving nearness to `text_too_close` means `spacing` off also silences a text just beside a wire, which fits the rule as written.
- **Tests:** I found none loosened in the drawing files. The nearness test asserts the same case under the new name and also that `text_overlap` is empty. `test_drawing_rules.py` and `test_drawing_page_text.py` pass (11 passed). The `_sheet` stub in the switch test proves the filter, not the layout. One test elsewhere, `test_a_four_layer_board_says_its_fab_limits_were_not_checked`, left `test_order_matches_schematic.py` in commit 6a296ac; that is outside this piece and I did not look into it.

## Not checked
- Whether findings 1 to 3 have ever happened on a real sheet: all were forced.
- The full test suite, and the changes to `test_sch_tidy.py` and `test_tidy_silkscreen.py` beyond their removed lines.
- mcu and power of NodeX after the change: they were not laid out yet in `nx1_p6`.
- Round 11's own list (fields with mirrored justification, bold and italic, label flags at 90/270 in larger sizes) and its rerun of the vme-wren cases.
- Bus wires, text boxes, pictures, and sheets with their own drawing sheet.
