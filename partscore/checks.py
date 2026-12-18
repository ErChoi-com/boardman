"""Group checks: circuit checks rerun whenever a part in a group of related lines changes.

A check is any function f(parts, params) -> {"ok": bool, "message": str, "metrics": {...}}, where
parts maps each line's ref to the chosen part's attributes. Which function checks which group,
and with which numbers, is config ("checks" in the config, "groups" in the requirements). The
literals below are the formulas' own constants, not settings.
"""
from __future__ import annotations

import math


def _f(d: dict, k: str, ref: str) -> float:
    v = d.get(k)
    if v is None:
        raise KeyError(f"{ref}: needs '{k}' for this check")
    return float(v)


def buck_output_stage(parts: dict, params: dict) -> dict:
    """Inductor and output capacitors of a buck converter, at worst case.

    params: inductor (ref), output_caps ({ref: count}), vin_max, vout, iout, fsw,
    ripple_ratio_max (inductor ripple / iout), vripple_max (V), and optionally lc_hz_min /
    lc_hz_max: the LC corner the loop compensation was designed around; a swap that moves the
    corner outside it means the feedback network has to be redone.

    Inductor attrs: inductance (H), tol, saturation_current (A). Capacitor attrs: capacitance (F),
    tol, dc_bias_retention (fraction left at the working voltage), esr (ohm)."""
    lref = params["inductor"]
    L = parts[lref]
    l_min = _f(L, "inductance", lref) * (1 - float(L.get("tol", 0)))
    vin, vout, iout, fsw = (float(params[k]) for k in ("vin_max", "vout", "iout", "fsw"))
    di = (vin - vout) * vout / (vin * fsw * l_min)
    ipk = iout + di / 2
    c_eff = 0.0
    g_esr = 0.0
    for ref, n in params["output_caps"].items():
        C = parts[ref]
        c_eff += n * _f(C, "capacitance", ref) * (1 - float(C.get("tol", 0))) * float(C.get("dc_bias_retention", 1))
        esr = C.get("esr")
        if esr:
            g_esr += n / float(esr)
    esr_eff = 1 / g_esr if g_esr else 0.0
    dv = di * esr_eff + di / (8 * fsw * c_eff) if c_eff else math.inf
    f_lc = 1 / (2 * math.pi * math.sqrt(l_min * c_eff)) if c_eff else math.inf
    problems = []
    isat = L.get("saturation_current")
    if isat is None:
        problems.append(f"{lref} has no saturation_current")
    elif ipk > float(isat):
        problems.append(f"{lref} peak current {ipk:.2f} A exceeds saturation {float(isat):.2f} A")
    if di / iout > float(params["ripple_ratio_max"]):
        problems.append(f"ripple current {di:.2f} A is {di / iout:.0%} of iout, above {float(params['ripple_ratio_max']):.0%}")
    if dv > float(params["vripple_max"]):
        problems.append(f"output ripple {dv * 1e3:.1f} mV above {float(params['vripple_max']) * 1e3:.1f} mV")
    lo, hi = params.get("lc_hz_min"), params.get("lc_hz_max")
    if (lo is not None and f_lc < float(lo)) or (hi is not None and f_lc > float(hi)):
        problems.append(f"LC corner {f_lc:.0f} Hz is outside {lo}..{hi} Hz the compensation was designed for; "
                        "redo the feedback network")
    return {"ok": not problems, "message": "; ".join(problems) or "ok",
            "metrics": {"ripple_a": di, "peak_a": ipk, "c_eff_f": c_eff, "esr_eff_ohm": esr_eff,
                        "vripple_v": dv, "lc_hz": f_lc}}
