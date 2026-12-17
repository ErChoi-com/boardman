# partscore: pick the cheapest part that does the job well

For each BOM line, partscore ranks candidate parts by

    score = pass_worst × E × R / C

- **pass_worst** is 1 only if every hard limit holds at worst case (tolerance, temperature,
  end-of-life and DC-bias derating from the part's own data), the lifecycle is allowed and
  stock covers the order. Otherwise the part scores 0 and the reasons are listed.
- **E** (effectiveness) and **R** (resilience) are weighted means of each spec's headroom
  `u = clamp((rated/required − 1) / target_margin, u_floor, 1)`, with lower-is-better specs
  flipped. Each spec feeds exactly one factor; config that feeds one attribute to two is refused.
  R also counts drop-in second sources.
- **C** is the real cost per board: unit price at the order quantity, assembly per joint,
  per-listing setup fees spread over the order (charged once per listing across the BOM), and
  a stock penalty.

User constraints (package, size, voltage, supplier, tier, lifecycle, budget, …) are a hard filter
applied before scoring; the report lists what was filtered and why. Coupled parts (a buck
inductor and its output caps) are scored together and the circuit check is rerun on the final
picks. Picks within `close_call_ratio` of each other, and picks that change when any weight
moves by ±`sensitivity_delta`, are flagged as judgment calls.

## Nothing mutable lives in the code

Suppliers, prices, stock, lifecycle, fees, currency, order size, part-type specs, weights,
margins and thresholds all come from JSON:

| File | What it holds |
|---|---|
| `data/defaults.json` | scoring thresholds, lifecycle and stock policy, snapshot age, checks |
| `data/suppliers/*.json` | which adapter to load (`module:Class`), fee schedule, currency |
| `data/profiles/*.json` | specs per part type: factor, direction, margin, weight, derating |
| your run config | order size, snapshot path, constraints, any override |

A supplier is a `SupplierAdapter` (see `suppliers.py`); `SnapshotSupplier` reads a dated JSON
snapshot so a run repeats exactly. Add a supplier or change a fee by adding config, with no
code change. A setting that is missing is an error that names it, never a silent default.

## Run it

    python -m partscore examples/partscore/buck/requirements.json \
        --config examples/partscore/buck/config.json --md result.md

`--boards N` changes the order size (which can change the pick), `--json` writes every number.

Tests (no KiCad needed): `python tests/run_tests.py partscore`.

The two examples (`examples/partscore/buck`, `examples/partscore/gamepad`) run on labelled
snapshots: most prices in them are estimates, because supplier price pages could not be read
when they were made. Capture fresh ones before trusting a pick on cost.
