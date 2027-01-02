# Map

An arrow means "uses", also through the folders between. A link that would point up is not allowed.
`tests/test_folders.py` checks this and lists the few old upward links, and the circles inside a folder, that are
still to go. [docs/modules.md](docs/modules.md) says what each module does.

```mermaid
graph TD
  server[server.py] --> top[kicad_mcp: families, tool_profiles, recipes, on_demand]
  top --> explore --> design --> output --> generated_tests --> sim --> silicon --> datasheets --> checks
  checks --> lib --> pcb --> sch --> calc --> kicad
  sim --> renode[data/renode]
  explore & pcb --> vendored[_copper, _mixelpixx]
  every[every folder] --> app[app.py]
  top --> installed[installed.py]
  modelgen -. one file each, by path .-> datasheets & sim
  modelgen --> renode
  partscore
```

In `kicad_mcp/`, highest first:

- `explore/`: many layouts or drawings tried and scored, the best one written.
- `design/`: the project as a whole: create, batch edits, schematic to board, checkpoints, a design from one netlist.
- `output/`: what leaves the project: exports, the order package, prices, Gerber viewer, drawing sheets.
- `generated_tests/`: the tests the tools write for a design, and the property templates they use.
- `sim/`: firmware running on the board as drawn: Renode, avr8js, rp2040js, USB, the test bench, with ngspice.
- `silicon/`: chips of your own, in Verilog: described, compiled, tested, laid out; the chips themselves are outside the package.
- `datasheets/`: register tables read from datasheets, and the Renode models made from them.
- `checks/`: is the design right: ERC and DRC, voltages, stress, signals, copper, the project's intent.
- `lib/`: symbol and footprint libraries, their editors, plugins.
- `pcb/`: everything on a board: parts, tracks, zones, rules, placement, routing.
- `sch/`: everything on a schematic: symbols, wires, sheets, drawing and tidying it.
- `bake/`: a circuit's or some gates' behaviour as a small model that runs fast; it knows nothing of a design.
- `calc/`: calculators; they know nothing of a design.
- `kicad/`: KiCad itself: where it is, kicad-cli, the file format, jobs side by side in processes of their own.
- `installed.py`: what `install.py` put on this computer, added to the environment before anything else. Uses nothing.
- `on_demand.py`: around every tool call: what it lacks is offered to the user and installed, and the call goes on. Uses app, installed, install.py.
- `app.py`: the MCP server object, tool groups and families, and the open board. `answer.py`, `compact.py`: how much of an
  answer is sent, and its short form.
- `_copper/`: the router, begun as copper-kicad-mcp's and reworked here. `_mixelpixx/`: another project's code, unchanged (THIRD_PARTY_NOTICES.md).
- `bench.py`, `fw_chips.py`, `fwsim.py`, `design_check.py`: addresses that people's commands and files use; they only forward.

Beside it: `modelgen/` makes Renode models of whole chips, as plain scripts. `install.py` installs what `dependencies.json` lists; it uses no other module. `partscore/` scores parts, on its own.
