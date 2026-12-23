Renames the project from **tracewright** to **boardman** throughout the repository.

## What changes
- README title and text, code comments, SPICE netlist headers (`* boardman circuit properties`, `* boardman co-simulation`), temp-dir prefixes and test strings.
- The per-project constraints file is now `boardman_constraints.json`. **Breaking:** an existing project's `tracewright_constraints.json` is no longer read and has to be renamed.
- The firmware host-hook API: `tw_*` → `bm_*`, `TW_HOST` → `BM_HOST`, and `tw_host.c` → `bm_host.c` in the gamepad example. **Breaking:** user firmware written against the `tw_*` hooks has to be renamed too.
- Clone instructions still use `github.com/ErChoi-com/tracewright`, because the GitHub repository keeps its name. They now clone into a `boardman` folder.

## Not in this PR
- Renaming the GitHub repository itself (Settings → Rename). GitHub redirects the old URL after that.
- The unmerged `kicad-module` branch still says tracewright and will need the same rename when it's merged.

## Testing
- `tests/test_fw_props.py`, `tests/test_explore_core.py` and `tests/test_quality_properties.py` were run in the `kicad/kicad:10.0` image (KiCad 10.0.9): 49 passed and 2 skipped. The 2 skipped need a C compiler, which the image doesn't have.
- To cover those two, the gamepad firmware was built on the host. The `-DBM_HOST` host build with `fw_props`' mock exports `bm_setup/bm_tick/bm_reset/bm_output/bm_reg/bm_mock_*`, and `build.sh` builds the ARM firmware.
- The full suite was not run.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01EAmRfTVaVv3W9hWkW96SVs
