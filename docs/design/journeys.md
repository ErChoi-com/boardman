# Who this is for, and what it must do

**For:** someone designing a board in KiCad with an AI assistant. They want a board that works the first time
they order it, and firmware that has been tried before the board arrives.

**The promise:** when the tools say something is fine, it is. When they don't know, they say so.
A wrong "OK" costs the user a board, some weeks, and their trust. An honest "not checked" costs a minute.

## The four journeys

### 1. From an idea to files I can order
Start: an empty folder and a sentence. End: a zip, a parts list and a placement file for the fab.

Good means:
- It finishes using only the tools: no hand-edited files, no scripts.
- The order package matches the schematic: every part, value and connection.
- KiCad's own checks give 0 errors and 0 unrouted connections.
- Every part has an order number, or the result names the ones that don't.
- Every part made for the project (symbol pins, footprint) says which datasheet page it came from.
- The result lists what was not checked, in words the user can act on.
- We record the number of tool calls, failed calls, and times the assistant had to work around a tool.

### 2. Change a board that already exists
Start: a finished board, maybe drawn by hand. End: the change made, everything else as it was.

Good means:
- Only the asked-for parts, wires and tracks differ. We compare the files before and after.
- If any step fails, the files are byte for byte what they were.
- "Saved" is never reported unless the file on disk has the change.
- The checks are no worse than before.

### 3. Try the firmware before ordering
Start: a schematic and a compiled firmware file. End: it ran on this board's chip, with this board's wiring.

Good means:
- Firmware for the wrong chip is refused.
- The result says what the firmware used that the simulation does not have.
- A wrong pin or a swapped bus on the board makes the run or the pin check fail. We plant these faults and count
  how many are caught.
- The chips our users pick can be run. We keep a list and count it.

### 4. Look over my board before I order it
Start: any KiCad project, with no extra files. End: a short list of real problems, worst first.

Good means:
- We plant common mistakes (wrong pinout, missing pull-up, part too weak, connector facing in) in good boards. We
  count how many are found, and how many false alarms a good board gets.
- It works without an intent file, and says what one would add.

This one needs the least from the user, so it is the easiest first try of the product.

## Rules for every result

1. A check has three answers: **passed**, **failed**, **not checked** (with the reason and what to give it).
   "Skipped" and "could not run" are "not checked". So is "nothing to check", unless rule 2 applies.
2. **"Doesn't apply"** is allowed only when the tool looked for the thing by its parts and found none. It says what it
   looked for: "no USB connector and no USB pins in use". Finding no matching net names is not enough: a USB-C connector with its CC
   pins left open has no CC nets, and that is a fault. In doubt, it is "not checked".
3. A summary passes only if every section passed or doesn't apply, and at least one passed. With no failure but something
   not checked it is "partly checked", never "passed". A good board with a complete intent must be able to reach "passed".
   "Passed" still shows the short fixed list of things we never look at.
4. A missing file, a missing tool or an empty input is never a clean result.
5. If the user accepts a problem, the result keeps saying so, by name.
6. A write reports success only after the new file is on disk.
