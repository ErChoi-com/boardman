# Result: the false-OK branch

A later version is in the [second test](results-2026-12-22-false-ok-2.md).

Tested `bugfix-false-ok` at 51b4938 (draft PR 21) with KiCad 10.0.9, on a freshly built SenseNode board and on the
gamepad. The gamepad runs had `waive=['unsourced']` for its thumbstick footprint. **Not ready to merge: 4 fixes needed.**

| Case | SenseNode | Gamepad |
|---|---|---|
| F1 part deleted from the board | Refused, names C5 | Refused, names C11 |
| F2 value changed in the schematic | Refused, names R10 | Refused, names R3 |
| F3 two nets swapped in the schematic | Refused, names both pins | Refused, names both pins |
| F4 schematic missing | Refused, says why | Refused, says why |
| F5 `HL1` without a number | In both files, and named | In both files, and named |
| F6 number removed | Written, names R10 | Written, names R3 |
| F7 `check_board` not run, or run before a change | **Fails: says nothing** | **Fails: says nothing** |
| F8 no fault | Written, no false warning | Written, no false warning |
| F9 every section skipped, empty project | Not checked, each with a reason | |
| F10 wrong chip | Not started | |

For F5 and F8 on SenseNode, the files were compared with KiCad's own parts list: 30 parts in each, same part numbers.
A mismatch the user accepts (F1, gamepad) is written and stays in the result and the package's record file.

## Must be fixed before merging

1. **F7.** `fab_package` never mentions `check_board`. SenseNode failed `check_board` with 17 problems; the package was
   then written with no word about it.
2. **The overall answer says "passed" when most was not checked.** Three connected parts and no board: 6 of 10 sections
   not checked, yet the top line is `status: passed` with no reason. The same with 9 of 10 skipped. The list is there, but
   the first thing the user reads is wrong.
3. **Voltages and signals still pass with nothing to judge.** In that same project no net has a known voltage and there
   is no chip. Both sections say "passed", with no warning.
4. **An old package stays after a refusal.** Make a package, break the board, ask again: refused with "Nothing was
   exported", while the old zip is still in `fab/`. The result doesn't mention it, so the user may upload it.

## Wording in verdict.py

The three words are right, and so is giving a reason every time. Two changes:

- When nothing failed but something was not checked, the overall status is **"partly checked"**, `passed` is None, and
  one sentence says it: "No problems found in ERC and drawing. Not checked: voltages, stress, …". The exported test
  script may still exit 0 then, as long as it prints that sentence.
- "left out by skip" becomes "you asked to skip it".
