# Two decisions: argument names, and editing the intent file

## 1. Argument names: refuse what we don't know; rename almost nothing

Counted on commit dbfe52d, over 347 tools and kinds:

| Meaning | Names in use |
|---|---|
| Schematic file | `schematic_path` 93, `schematic` 3 |
| Board file | `board_path` 141, `pcb` 2 |
| Either file, or the project | `project` 40, `path` 21, `project_path` 1 |
| Output | `output` 10, `out_dir` 5, `out_path` 2, `output_dir` 1 |

So the names are mostly consistent already. The harm comes from something else, which we ran: `set(board_outline=…)` with
`corner_radius: 3` (the real name is `corner_radius_mm`) succeeds and makes square corners. `run_drc` with `refill: true`
runs without refilling. That is a false OK: "done", but not what was asked.

**Decision**

1. Every tool refuses an argument it doesn't know, before it changes anything. The message gives the nearest name, and
   all of the tool's arguments with the required ones marked. Then no second call to `tool_help` is needed:
   > `set.board_outline` has no `corner_radius`. Did you mean `corner_radius_mm`? Arguments: board_path (required), …
2. A missing argument gets the same message, not the present validation text.
3. Rename only the odd ones out: `schematic` to `schematic_path`, `pcb` to `board_path`, `project_path` to `project`,
   `output_dir` to `out_dir`. The old names keep working.
4. Accept `schematic`, `sch`, `board` and `pcb` for the file everywhere, and `path` when the tool takes exactly one design
   file and the file type fits. The result says which name to use next time.
5. No other aliases. `name` and `text` mean different things in different tools. Never guess a unit: `pitch` for
   `pitch_mm` is refused, with the suggestion.

This belongs with the false OKs, so it goes in as soon as the storage work is out of `app.py`.

## 2. Editing the intent: yes, but the goals must not move quietly

The intent file says what the board is meant to do. The checks compare the board with it. Today it can be written with
the first netlist, or replaced as a side effect of `export_board_checks`; no tool edits one value (read).

**The danger.** An assistant with a failing check can edit the goal instead of the board: a wider voltage range, a
bigger ripple, a waived part. The check then passes. That is the easiest false OK of all, so the tool must make it visible.

**Decision:** two new kinds, `get(intent=…)` and `set(intent=…)`.

- `set` changes only the named values, and removes a value only when told to. It takes the same keys as the file.
- It checks everything first, with the same rules `check_board` uses. One wrong key or part name and nothing is written.
- It returns each change as before and after.
- Each value can carry a short `source`: "user", or a datasheet and page. Without one it is kept as "no source given".
- `check_board` says when the intent changed since its last run on this board, and lists the changes. A change that
  loosens a limit or adds a waiver is listed first.
- `fab_package` repeats waivers and loosened limits, by name, as it does for `waive`.
- `export_board_checks` stops replacing the file. It uses the same route.

`get(intent)` also answers "what would you need to check more?": the values the last `check_board` asked for. Then the
assistant can fill them in one call.
