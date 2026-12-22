# The default tool set, and the first chips to ship

## Default tool set

Measured on commit dbfe52d by loading each set:

| Set | Tools | Characters sent at the start | Change recipes it can finish |
|---|---|---|---|
| All (today's default) | 125 | 133,617 | 4 of 4 |
| `design` today | 37 | 23,531 | 0 of 4 |
| `design`, proposed | 47 | 35,854 | 3 of 4 |

The recipes are the server's own step lists for changing a finished board (`kicad_mcp/recipes.py`).

**Add to `design`:**

- Firmware: `run_firmware`, `check.firmware_pins`, `export.renode`, `list.renode_models`
- Parts: `create.symbol`, `create.footprint`, `set.symbol_field`, `get.symbol_pins`
- Look: `get.netlist`, `get.pads`, `items_in_region`, `lint_schematic`, `check.edit`
- Change: `replace_symbol`, `replace_footprint`, `move.footprint`, `set.footprint_locked`, `place_near`,
  `delete.symbol`, `delete.wire`, `delete.label`
- Files: `export.bom`, `export.schematic`, `export.board_plot`, `export.3d`

Keep everything already in it. We have no evidence yet for removing anything; the assistant runs will show which
tools are never used.

**Also needed**
- The fourth recipe, fitting an edge connector, starts by loading what it needs: `copy.library_footprint`,
  `get.library_footprint`, `fp.delete_graphic`, `fp.add_graphic`.
- A test that every recipe's tools are in the default set, or loaded by the recipe's first step.
- `KICAD_MCP_TOOLS=all` in the README, for clients that don't notice when the tool list changes.
- The server's opening text says that more tools exist and how to load them.

Switch the default when assistant runs do at least as well with this set as with all tools.

## First chips

Until the user says which chips they use:

| Chip | From | Why |
|---|---|---|
| STM32G431 | Generated | Loads; pins, timer, ADC and serial port worked in the bring-up test; no gaps seen |
| STM32C011 | Generated | The same result, and it also worked from the manual's text alone |
| STM32G0 | Renode's own file | Not generated. We ran it; it needs the right clock, voltage inputs and bus list |

These come from the generator's own report, `modelgen/reports/new_chips.md`; we did not repeat it.

**Not yet:** ESP32-C3 and RP2040 are the ones people may ask for most, but in the same report neither has working
pins. A board simulation without pins is no use. PY32F002A did as well as the two above and is a good fourth.

**Before any generated chip ships**
1. The bring-up test must use interrupts: a timer tick and a received serial byte. Today's test only polls (read: no
   interrupt use in `modelgen/fw/test.c`), so "it boots" says nothing about the interrupt wiring.
2. Firmware built with the vendor's own library boots, not only our small test.
3. Every run lists what the model lacks, under "not modelled".
4. The licence of the vendor file it was generated from allows us to ship the result. Not checked yet.
