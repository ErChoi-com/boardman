"""Part scorer: ranks candidate parts for each line of a BOM.

    score = pass_worst * E * R / C

pass_worst  1 only if every hard limit holds at the part's worst case (tolerance, temperature,
            end of life, DC bias ... whatever factors the part type's profile lists) and its
            lifecycle and stock are acceptable; else 0.
E           effectiveness: weighted mean of capped headroom u over the profile's E specs.
R           resilience: weighted mean over the profile's R specs (derating headroom, fault
            protection flags, second sources).
C           real cost per board at the configured order size: unit price at that quantity,
            assembly cost per joint, the supplier's per-listing fee spread over the order (and
            charged once per listing across the whole BOM), and a stock-cover penalty.

Nothing that can change lives in this package's code: suppliers, prices, stock, fees, order
size, lifecycle rules, part-type specs, weights, margins and thresholds all come from JSON config
(partscore/data/ holds defaults, override any of it per run) and from supplier adapters loaded
by dotted path. Prices and stock are always a dated snapshot, so a run can be repeated.

Entry points: partscore.run(config, requirements) and `python -m partscore`.
"""
from __future__ import annotations

from .config import load_config, load_requirements, ConfigError  # noqa: F401
from .score import run  # noqa: F401

__all__ = ["run", "load_config", "load_requirements", "ConfigError"]
