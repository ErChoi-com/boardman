"""Generated property tests for a board, in three layers, as one tool.

logic     the firmware's own C on this PC against mocked registers   (fw_props.logic_layer)
embedded  the firmware's ELF in Renode, registers read off the bus    (fw_props.embedded_layer)
circuit   the board's power and protection circuits in ngspice        (circuit_props.circuit_layer)

Each row names its layer, the template it fills (properties.py) and the mistake it catches. What a
layer couldn't generate for want of data is listed as missing data, never passed. A fourth layer,
the built board on a fixture, has its place here (AFTER_MANUFACTURING) and is not built.
"""
from __future__ import annotations

from pathlib import Path

from .app import mcp

LAYERS = ("logic", "embedded", "circuit")

# The fourth layer: the same generated properties run against a manufactured board, its pins driven
# and read by a fixture (the test bench, kicad_mcp/bench.py on the test-bench branch). Kept as a
# named hook so the rows line up with the other three; nothing runs it yet.
AFTER_MANUFACTURING = {"layer": "built board", "built": False,
                       "how": "the logic and embedded properties' histories, replayed on the real board through "
                              "the test bench, with the same templates, seeds and expectations"}


def _firmware(sch: str, it: dict, root: Path, layers, seeds) -> tuple[list, list, list]:
    from . import fw_props as F
    from . import firmware as FW
    try:
        sp = F.spec(sch, it, root)
    except F.Missing as e:
        return [], [f"firmware: {e}"], []
    rows, reset, lib = [], None, None
    if "logic" in layers:
        try:
            lib = F.host_build(sp)
        except (F.Missing, RuntimeError, OSError) as e:    # no C compiler, or one that can't build for this Python
            sp["missing"].append(f"logic layer: {e}")
    if "embedded" in layers:
        elf = Path(sp["dir"]) / sp["fw"].get("elf", "")
        if not elf.is_file():
            sp["missing"].append(f"embedded layer: no ELF at {elf} (build the firmware first)")
        else:
            try:
                FW.renode_exe()
            except FileNotFoundError as e:
                sp["missing"].append(f"embedded layer: {e}")
                elf = None
        if elf and elf.is_file():
            try:
                res, reset = F.embedded_layer(sp, logic_lib=lib)
                rows += res
            except RuntimeError as e:   # Renode failed to run the board
                sp["missing"].append(f"embedded layer: {e}")
    if lib is not None:
        rows += F.logic_layer(sp, reset, lib=lib, **({"seeds": seeds} if seeds else {}))[0]
    return rows, sp["missing"], sp["not_generated"]


@mcp.tool()
def property_tests(path: str, layers: list[str] | None = None, intent: dict | None = None,
                   seeds: int | None = None) -> dict:
    """Generate and run property tests for a board: logic (firmware on this PC, mocked registers),
    embedded (the ELF in Renode, register snapshots) and circuit (ngspice: USB 4.4-5.5 V, hot-plug,
    inrush, tolerances, the intent's temperature range, motor start and flyback, ESD on USB lines).
    Inputs come from the schematic, rules from the pin map, HID descriptor and intent, limits from
    part data (intent parts.<ref>), board rules from `tw-rule:` lines in the firmware.
    path: project folder, .kicad_pro or .kicad_sch. layers: any of logic, embedded, circuit (all by
    default). seeds: cases per sampled property (PROPERTY_SEED_OFFSET shifts them).
    Returns {passed (True: all ran and passed; False: one failed; None: none failed, some couldn't
    run), rows: [{layer, name, template, catches, passed (None = not or only partly checked), failure |
    missing | not_run}], by_layer, missing_data, not_generated, not_simulated, after_manufacturing}."""
    from . import circuit_props as C
    from .design_check import _project, load_intent
    layers = list(layers or LAYERS)
    if any(x not in LAYERS for x in layers):
        raise ValueError(f"layers: choose from {list(LAYERS)}, got {layers!r}")
    root, _ = _project(path)
    sch = str(root)
    it = load_intent(intent, sch)
    rows, missing, not_gen, not_sim = [], [], [], []
    if {"logic", "embedded"} & set(layers):
        r, m, g = _firmware(sch, it, root.parent, layers, range(seeds) if seeds else None)
        rows, missing, not_gen = rows + r, missing + m, not_gen + g
    if "circuit" in layers:
        r, info = C.circuit_layer(sch, intent, **({"seeds": range(seeds)} if seeds else {}))
        rows += r
        missing += [f"{m['part']} {m['key']}: {m['why']}" + (" (assumed, still run)" if m.get("note") else "")
                    for m in info["missing_data"]]
        not_gen += [f"{ref}: {why}" for ref, why in info["not_modelled"].items()]
        not_sim += info["not_simulated"]
    by = {x: {k: sum(1 for r in rows if r["layer"] == x and r["passed"] is v)
              for k, v in (("passed", True), ("failed", False), ("not_run", None))} for x in layers}
    # True only when everything ran and passed; None when nothing failed but something didn't run
    passed = (False if any(r["passed"] is False for r in rows) else
              None if not rows or missing or any(r["passed"] is None for r in rows) else True)
    return {"passed": passed, "rows": rows, "by_layer": by,
            "missing_data": missing, "not_generated": not_gen, "not_simulated": not_sim,
            "after_manufacturing": AFTER_MANUFACTURING}
