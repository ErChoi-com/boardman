"""The scorer: score = pass_worst * E * R / C, per candidate, per BOM line, at one order size.

Every number it uses comes from the config (see config.py) or a supplier snapshot; the only
literals here are 0 and 1 (identities, not settings). tests/test_partscore.py checks that.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import itertools
import json
from dataclasses import dataclass, field
from typing import Any

from . import constraints as K
from .config import ConfigError, load_requirements, need
from .suppliers import Offer, load_class, make_adapters

INF = float("inf")


# ----------------------------------------------------------------------------- candidate evaluation
@dataclass
class SpecResult:
    spec: str
    factor: str           # E, R or gate
    u: float | None       # 0..1, None for a gate or a spec this line doesn't use
    ok: bool
    note: str = ""


@dataclass
class Cand:
    ref: str
    part: str
    supplier: str
    attrs: dict
    offer: Offer | None
    passed: bool = True
    reasons: list = field(default_factory=list)   # why it fails
    flags: list = field(default_factory=list)     # what to look at, though it passes
    specs: list = field(default_factory=list)     # SpecResult
    cover: float | None = None                    # stock / units the order needs
    filtered: list = field(default_factory=list)  # user constraints it breaks: never scored

    @property
    def key(self) -> tuple:
        return (self.supplier, self.part)

    def fail(self, why: str) -> None:
        self.passed = False
        self.reasons.append(why)


def _truthy(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("yes", "true", "y")
    return bool(v)


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _attr(c: Cand, prof: dict, name: str) -> tuple[Any, bool]:
    """(value, assumed): the part's own value, else the profile's labelled assumption, else None."""
    if c.attrs.get(name) is not None:
        return c.attrs[name], False
    assume = prof.get("assume") or {}
    if assume.get(name) is not None:
        return assume[name], True
    return None, False


def _headroom_spec(c: Cand, prof: dict, sname: str, s: dict, req: Any, sc: dict) -> SpecResult:
    hard = s.get("hard", True)
    fac = s["factor"]
    attr = s.get("attr", sname)
    val, assumed = _attr(c, prof, attr)
    if assumed:
        c.flags.append(f"{attr} assumed {val} from the part-type profile")
    if val is None:
        if hard:
            c.fail(f"missing data: {attr} (needed for a hard limit)")
            return SpecResult(sname, fac, None, False, "missing")
        c.flags.append(f"missing data: {attr}; scored with the cautious default")
        return SpecResult(sname, fac, None if fac == "gate" else need(sc, "missing_soft_u"), True, "missing")
    try:
        val = float(val)
    except (TypeError, ValueError):
        raise ConfigError(f"{c.supplier}:{c.part}: {attr} must be a number, got {val!r}")
    lo_val = hi_val = val
    if s["direction"] == "within" and s.get("tolerance_attr"):
        tol, tassumed = _attr(c, prof, s["tolerance_attr"])
        if tol is None:
            if hard:
                c.fail(f"missing data: {s['tolerance_attr']} (needed for a hard limit)")
                return SpecResult(sname, fac, None, False, "missing")
            tol = 0
        if tassumed:
            c.flags.append(f"{s['tolerance_attr']} assumed {tol} from the part-type profile")
        lo_val, hi_val = val * (1 - float(tol)), val * (1 + float(tol))
    for wa in s.get("worst_case") or []:
        f, fassumed = _attr(c, prof, wa)
        if f is None:
            if hard:
                c.fail(f"missing data: {wa} (worst-case factor for {attr})")
                return SpecResult(sname, fac, None, False, "missing")
            c.flags.append(f"missing worst-case factor {wa} for {attr}; typical value used")
            continue
        if fassumed:
            c.flags.append(f"{wa} assumed {f} from the part-type profile")
        f = float(f)
        if s["direction"] == "lower":
            hi_val *= f
        else:
            lo_val *= f
    d = s["direction"]
    if d == "within":
        if not isinstance(req, dict):
            raise ConfigError(f"line {c.ref}: need '{sname}' is a range, give {{'min':..,'max':..}}")
        ok = (req.get("min") is None or lo_val >= req["min"]) and (req.get("max") is None or hi_val <= req["max"])
        note = f"worst {lo_val:.4g}..{hi_val:.4g} vs {req.get('min')}..{req.get('max')}"
        if not ok and hard:
            c.fail(f"{sname}: {note}")
        return SpecResult(sname, fac, None, ok, note)
    if isinstance(req, dict):
        req = req.get("min" if d == "higher" else "max")
    if req is None:
        raise ConfigError(f"line {c.ref}: need '{sname}' has no value")
    req = float(req)
    worst = lo_val if d == "higher" else hi_val
    if d == "higher":
        ok = worst >= req
        head = INF if req <= 0 else worst / req - 1
    else:
        ok = worst <= req
        head = INF if worst <= 0 else req / worst - 1
    note = f"worst {worst:.4g} vs {'>=' if d == 'higher' else '<='} {req:.4g}"
    if not ok:
        if hard:
            c.fail(f"{sname}: {note}")
        else:
            c.flags.append(f"{sname} below want: {note}")
        return SpecResult(sname, fac, None if fac == "gate" else 0.0, ok, note)
    if fac == "gate":
        return SpecResult(sname, fac, None, True, note)
    # u caps at 1 (margin past the target earns nothing) and, once a part passes, floors at
    # u_floor, so a part rated exactly at the limit doesn't score 0 like a failed one (edge case 2)
    u = _clamp(head / s["target_margin"], need(sc, "u_floor"), 1)
    return SpecResult(sname, fac, u, True, note)


def _as_reports(v: Any, source: str) -> list[dict]:
    """A lifecycle given as a state, or as a list of states or {state, source, as_of} reports."""
    if not v:
        return []
    items = v if isinstance(v, list) else [v]
    out = []
    for it in items:
        r = dict(it) if isinstance(it, dict) else {"state": it}
        if not r.get("state"):
            raise ConfigError(f"lifecycle report without a state: {it!r}")
        r.setdefault("source", source)
        out.append(r)
    return out


def lifecycle_reports(c: Cand) -> list[dict]:
    """Every lifecycle report for a candidate: from the supplier's offer, then from its attributes."""
    return (_as_reports(c.offer.lifecycle if c.offer else None, f"{c.supplier} snapshot")
            + _as_reports(c.attrs.get("lifecycle"), "part data"))


def _cite(r: dict) -> str:
    where = ", ".join(str(r[k]) for k in ("source", "as_of") if r.get(k))
    return f" ({where})" if where else ""


def constraint_value(c: Cand, attr: str, line: dict, cfg: dict, boards: float) -> Any:
    o = c.offer
    if attr == "_supplier":
        return c.supplier
    if attr == "_tier":
        return o.tier if o else None
    if attr == "_lifecycle":
        reports = lifecycle_reports(c)
        bad = [r["state"] for r in reports if r["state"] not in need(cfg, "lifecycle.allowed")]
        return (bad or [r["state"] for r in reports] or [None])[0]
    if attr == "_stock":
        return o.stock if o else None
    if attr == "_unit_price":
        return o.unit_price(float(line["qty"]) * boards) * _fx(cfg, o.currency) if o else None
    if attr.startswith("_"):
        raise ConfigError(f"unknown candidate field '{attr}' in a constraint")
    return c.attrs.get(attr)


def apply_constraints(c: Cand, cons: list, line: dict, cfg: dict, boards: float) -> None:
    """The hard filter: a part that breaks any user constraint is set aside before scoring."""
    for k in cons:
        if not K.applies(k, line["type"]) or k["attr"] in K.COST_ATTRS:
            continue
        why = K.broken(k, constraint_value(c, k["attr"], line, cfg, boards))
        if why:
            c.filtered.append(why)
    if c.filtered:
        c.passed = False


def evaluate(c: Cand, line: dict, prof: dict, cfg: dict, boards: float) -> None:
    sc = need(cfg, "scoring")
    if c.offer is None:
        c.fail(f"{c.supplier} has no offer for {c.part} in its snapshot")
    lc_cfg = need(cfg, "lifecycle")
    reports = lifecycle_reports(c)
    if not reports:
        if need(lc_cfg, "unknown") == "fail":
            c.fail("lifecycle unknown")
        else:
            c.flags.append("lifecycle unknown")
    for r in reports:  # sources can disagree: any report that isn't allowed fails the part
        if r["state"] not in need(lc_cfg, "allowed"):
            c.fail(f"lifecycle '{r['state']}' is not allowed{_cite(r)}")
    units = float(line["qty"]) * boards
    if c.offer is not None and units > 0:
        st_cfg = need(cfg, "stock")
        if c.offer.stock is None:
            if need(st_cfg, "unknown") == "fail":
                c.fail("stock unknown")
            else:
                c.flags.append("stock unknown")
        else:
            c.cover = float(c.offer.stock) / units
            if c.cover < need(st_cfg, "min_cover"):
                c.fail(f"stock {c.offer.stock} doesn't cover {units:g} units")
    needs = line.get("need") or {}
    for sname, s in prof["specs"].items():
        kind = s.get("kind", "headroom")
        if kind == "headroom":
            if sname not in needs:
                c.specs.append(SpecResult(sname, s["factor"], None, True, "not required on this line"))
                continue
            c.specs.append(_headroom_spec(c, prof, sname, s, needs[sname], sc))
        elif kind == "flags":
            tot = sum(s["flags"].values())
            got = 0.0
            for f, w in s["flags"].items():
                v = c.attrs.get(f)
                if v is None:
                    c.flags.append(f"unknown: {f} (counted as absent)")
                elif _truthy(v):
                    got += w
            c.specs.append(SpecResult(sname, s["factor"], got / tot if tot else 0.0, True))
        # second_source is filled in by _second_sources once every candidate of the line is known


def _second_sources(cands: list[Cand], prof: dict) -> None:
    for sname, s in prof["specs"].items():
        if s.get("kind") != "second_source":
            continue
        attr = s.get("attr", "second_sources")
        for c in cands:
            fp = c.attrs.get("footprint")
            pool = sum(1 for o in cands if o is not c and o.passed and fp is not None and o.attrs.get("footprint") == fp)
            declared = c.attrs.get(attr) or 0
            declared = len(declared) if isinstance(declared, (list, tuple)) else float(declared)
            n = pool + declared
            c.specs.append(SpecResult(sname, s["factor"], min(1.0, n / s["target"]), True,
                                      f"{n:g} drop-in alternate(s)"))


def factor(c: Cand, prof: dict, which: str, weights: dict | None = None, floor: float = 0.0) -> float:
    """Weighted mean of u over the specs of one factor that apply to this line (1 if none do).
    For a passing part it is at least `floor` (scoring.factor_floor): a part with, say, no
    second source is weaker, not worthless, and E or R at 0 would zero its whole score."""
    num = den = 0.0
    for r in c.specs:
        if r.factor != which or r.u is None:
            continue
        w = (weights or {}).get(r.spec, prof["specs"][r.spec]["weight"])
        num += w * r.u
        den += w
    val = num / den if den else 1.0
    return max(val, floor) if c.passed else val


# ----------------------------------------------------------------------------- cost
def _fx(cfg: dict, cur: str | None) -> float:
    want = need(cfg, "order.currency")
    if cur is None or cur == want:
        return 1.0
    rates = cfg.get("fx") or {}
    if cur not in rates:
        raise ConfigError(f"price in {cur} but no fx.{cur} rate to {want} in config")
    return float(rates[cur])


def listing_key(c: Cand) -> tuple:
    return (c.supplier, c.offer.listing if c.offer and c.offer.listing else c.part)


def listing_fee(c: Cand, cfg: dict) -> float:
    fees = need(cfg, f"suppliers.{c.supplier}.fees")
    table = need(fees, "per_listing_by_tier") if "per_listing_by_tier" in fees else {}
    if not table:
        return 0.0
    tier = c.offer.tier if c.offer else None
    if tier in table:
        return float(table[tier]) * _fx(cfg, fees.get("currency"))
    if "*" in table:
        return float(table["*"]) * _fx(cfg, fees.get("currency"))
    raise ConfigError(f"supplier '{c.supplier}' has no listing fee for tier {tier!r} (and no '*' entry)")


def line_cost(c: Cand, line: dict, cfg: dict, boards: float, shared: set) -> dict:
    """Cost per board of putting this candidate on this line, given the listings the rest of the
    BOM already pays a fee for (`shared`). Breakdown in the order currency."""
    qty = float(line["qty"])
    if c.offer is None:
        return {"parts": INF, "assembly": 0.0, "listing_fee": 0.0, "listing_fee_total": 0.0,
                "stock_penalty": 0.0, "total": INF, "unit_price": INF}
    fees = need(cfg, f"suppliers.{c.supplier}.fees")
    fx_fee = _fx(cfg, fees.get("currency"))
    unit = c.offer.unit_price(qty * boards) * _fx(cfg, c.offer.currency)
    parts = qty * unit
    joints = 0.0
    jt = fees.get("per_joint_by_mount") or {}
    if jt:
        mount = c.attrs.get("mount", fees.get("default_mount"))
        pins = c.attrs.get("pins", fees.get("default_pins"))
        if mount not in jt or pins is None:
            raise ConfigError(f"{c.supplier}:{c.part}: can't cost assembly (mount={mount!r}, pins={pins!r}); "
                              f"give the part 'mount' and 'pins' or set default_mount/default_pins")
        joints = qty * float(pins) * float(jt[mount]) * fx_fee
    fee_total = 0.0 if listing_key(c) in shared else listing_fee(c, cfg)
    fee = fee_total / boards if boards else 0.0
    base = parts + joints + fee
    penalty = 0.0
    if c.cover is not None:
        st = need(cfg, "stock")
        lo, hi = need(st, "min_cover"), need(st, "comfortable_cover")
        if hi > lo:
            short = _clamp((hi - c.cover) / (hi - lo), 0, 1)
            penalty = base * need(st, "penalty_weight") * short
    return {"parts": parts, "assembly": joints, "listing_fee": fee, "listing_fee_total": fee_total,
            "stock_penalty": penalty, "total": base + penalty, "unit_price": unit}


# ----------------------------------------------------------------------------- units (a line or a group)
@dataclass
class Unit:
    name: str
    lines: list          # line dicts
    group: dict | None   # the group's definition, if a group


def _units(req: dict) -> list[Unit]:
    out, done = [], set()
    groups = req.get("groups") or {}
    for ln in req["lines"]:
        g = ln.get("group")
        if g is None:
            out.append(Unit(ln["ref"], [ln], None))
        elif g not in done:
            done.add(g)
            out.append(Unit(g, [x for x in req["lines"] if x.get("group") == g], groups[g]))
    return out


def run_check(group: dict, picks: dict[str, Cand], cfg: dict) -> dict:
    name = group.get("check")
    if not name:
        return {"ok": True, "message": "no check", "metrics": {}}
    chk = need(cfg, f"checks.{name}")
    fn = load_class(need(chk, "fn"))
    params = {**(chk.get("params") or {}), **(group.get("params") or {})}
    out = fn({ref: {**c.attrs, "_part": c.part, "_supplier": c.supplier} for ref, c in picks.items()}, params)
    if not isinstance(out, dict) or "ok" not in out:
        raise ConfigError(f"check '{name}' must return a dict with 'ok'")
    return out


class Scorer:
    def __init__(self, cfg: dict, req: dict, boards: float):
        self.cfg, self.req, self.boards = cfg, req, boards
        self.sc = need(cfg, "scoring")
        self.cands: dict[str, list[Cand]] = {}
        self.lines = {ln["ref"]: ln for ln in req["lines"]}
        glob = K.validate(cfg.get("constraints"), "config")
        self.cons = {ln["ref"]: glob + K.validate(ln.get("constraints"), f"line {ln['ref']}") for ln in req["lines"]}

    def profile(self, ln: dict, override: dict | None = None) -> dict:
        p = need(self.cfg, f"profiles.{ln['type']}")
        return override.get(ln["type"], p) if override else p

    # E*R for a candidate, with optional weight overrides {type: {spec: weight}}
    def er(self, c: Cand, weights: dict | None = None) -> float:
        prof = self.profile(self.lines[c.ref])
        w = (weights or {}).get(self.lines[c.ref]["type"])
        fl = need(self.sc, "factor_floor")
        return factor(c, prof, "E", w, fl) * factor(c, prof, "R", w, fl)

    def score_combo(self, unit: Unit, combo: dict[str, Cand], others_shared: set, weights=None) -> tuple:
        """(score, costs, check) for one choice of candidates for every line of a unit."""
        shared = set(others_shared)
        costs, ers = {}, []
        for ln in unit.lines:
            c = combo[ln["ref"]]
            costs[ln["ref"]] = line_cost(c, ln, self.cfg, self.boards, shared)
            shared.add(listing_key(c))
            ers.append(self.er(c, weights))
        for ln in unit.lines:  # cost caps from the user's constraints
            for k in self.cons[ln["ref"]]:
                if k["attr"] in K.COST_ATTRS and K.applies(k, ln["type"]):
                    why = K.broken(k, costs[ln["ref"]]["total"])
                    if why:
                        costs[ln["ref"]]["constraint"] = why
                        return 0.0, costs, None
        if not all(combo[ln["ref"]].passed for ln in unit.lines):
            return 0.0, costs, None
        check = run_check(unit.group, combo, self.cfg) if unit.group else None
        if check is not None and not check["ok"]:
            return 0.0, costs, check
        total_c = sum(x["total"] for x in costs.values())
        er = sum(ers) / len(ers)
        if total_c <= 0:
            return (INF if er > 0 else 0.0), costs, check
        return er / total_c, costs, check

    def options(self, unit: Unit) -> list[dict]:
        """Candidate combos for a unit: every candidate for a single line; for a group, the
        product of each line's top-k passing candidates (by E*R/cost alone), capped."""
        if unit.group is None:
            ln = unit.lines[0]
            return [{ln["ref"]: c} for c in self.cands[ln["ref"]] if not c.filtered]
        k = int(need(self.sc, "group_top_k"))
        per = []
        for ln in unit.lines:
            alone = self.rank(Unit(ln["ref"], [ln], None), {})
            cs = [combo[ln["ref"]] for s, combo, _c, _k in alone if combo[ln["ref"]].passed]
            per.append(cs[:k] or [combo[ln["ref"]] for _s, combo, _c, _k in alone[:k]])
        combos = itertools.product(*per)
        cap = int(need(self.sc, "group_max_combos"))
        return [{ln["ref"]: c for ln, c in zip(unit.lines, combo)} for combo in itertools.islice(combos, cap)]

    def rank(self, unit: Unit, picks: dict, weights=None) -> list[tuple]:
        mine = {ln["ref"] for ln in unit.lines}
        shared = {listing_key(c) for ref, c in picks.items() if ref not in mine}
        out = []
        for combo in self.options(unit):
            s, costs, check = self.score_combo(unit, combo, shared, weights)
            out.append((s, combo, costs, check))
        out.sort(key=lambda t: (-t[0], tuple(t[1][ln["ref"]].key for ln in unit.lines)))
        return out


def _date(s: str) -> _dt.date:
    try:
        return _dt.date.fromisoformat(str(s))
    except ValueError as e:
        raise ConfigError(f"bad date {s!r}: use YYYY-MM-DD") from e


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _cand_row(sc: Scorer, c: Cand, cost: dict | None, score: float | None) -> dict:
    prof = sc.profile(sc.lines[c.ref])
    return {"part": c.part, "supplier": c.supplier, "mpn": c.attrs.get("mpn"), "pass": c.passed,
            "score": score, "E": factor(c, prof, "E", None, need(sc.sc, "factor_floor")),
            "R": factor(c, prof, "R", None, need(sc.sc, "factor_floor")),
            "C": cost["total"] if cost else None, "cost": cost, "tier": c.offer.tier if c.offer else None,
            "stock_cover": c.cover, "reasons": c.reasons, "flags": c.flags,
            "offer_notes": dict(c.offer.extra) if c.offer else {},
            "specs": [{"spec": r.spec, "factor": r.factor, "u": r.u, "ok": r.ok, "note": r.note} for r in c.specs]}


def _filtered(sc: Scorer, ref: str) -> list:
    return [{"part": c.part, "supplier": c.supplier, "mpn": c.attrs.get("mpn"), "reasons": c.filtered}
            for c in sc.cands[ref] if c.filtered]


def _empty_line(sc: Scorer, ln: dict) -> dict:
    return {"ref": ln["ref"], "type": ln["type"], "qty": ln["qty"], "group": ln.get("group"), "pick": None,
            "pick_supplier": None, "pick_mpn": None, "score": 0.0, "hand_pick": ln.get("hand_pick"),
            "agrees_with_hand_pick": None, "close_call": False, "runner_up": None, "runner_up_score": None,
            "weight_sensitive": [], "ranking": [], "filtered": _filtered(sc, ln["ref"])}


def run(cfg: dict, requirements: dict | str, boards: float | None = None, as_of: str | None = None) -> dict:
    """Score every line of a board's requirements. Returns picks, rankings, close calls, the
    weight-sensitivity check, group checks, BOM cost and the snapshots used."""
    req = load_requirements(requirements)
    boards = float(boards if boards is not None else need(cfg, "order.boards"))
    if boards <= 0:
        raise ConfigError("order size must be > 0 boards")
    sc = Scorer(cfg, req, boards)
    parts_lib = req.get("parts") or {}

    by_sup: dict[str, set] = {}
    for ln in req["lines"]:
        need(cfg, f"profiles.{ln['type']}")
        for cd in ln["candidates"]:
            by_sup.setdefault(cd["supplier"], set()).add(cd["part"])
    adapters = make_adapters(cfg, set(by_sup))
    offers = {s: a.offers(sorted(by_sup[s])) for s, a in adapters.items()}
    attrs_src = {s: a.attributes(sorted(by_sup[s])) for s, a in adapters.items()}

    snaps = [adapters[s].snapshot_info() for s in sorted(adapters)]
    run_day = as_of or (cfg.get("run") or {}).get("as_of") or max(i.as_of for i in snaps)
    max_age = need(cfg, "snapshot.max_age_days")
    flags = []
    snap_rows = []
    for i in snaps:
        age = (_date(run_day) - _date(i.as_of)).days
        stale = age > max_age
        snap_rows.append({"supplier": i.supplier, "as_of": i.as_of, "source": i.source, "digest": i.digest,
                          "age_days": age, "stale": stale})
        if stale:
            flags.append(f"{i.supplier} snapshot is {age} days old (limit {max_age}); refresh before ordering")
        if age < 0:
            flags.append(f"{i.supplier} snapshot is dated after the run date {run_day}")

    for ln in req["lines"]:
        prof = sc.profile(ln)
        cl = []
        for cd in ln["candidates"]:
            p, s = cd["part"], cd["supplier"]
            attrs = {**attrs_src[s].get(p, {}), **(parts_lib.get(p) or {}), **(cd.get("attrs") or {})}
            c = Cand(ln["ref"], p, s, attrs, offers[s].get(p))
            apply_constraints(c, sc.cons[ln["ref"]], ln, cfg, boards)
            if not c.filtered:
                evaluate(c, ln, prof, cfg, boards)
            cl.append(c)
        _second_sources(cl, prof)
        sc.cands[ln["ref"]] = cl

    units = _units(req)
    picks: dict[str, Cand] = {}
    for u in units:  # start: each unit on its own
        ranked = sc.rank(u, {})
        if ranked:
            picks.update(ranked[0][1])
    converged = False
    for _ in range(int(need(sc.sc, "max_bom_passes"))):  # then share listing fees across the BOM
        changed = False
        for u in units:
            ranked = sc.rank(u, picks)
            if not ranked:
                continue
            best = ranked[0]
            if any(picks[r].key != c.key for r, c in best[1].items()):
                picks.update(best[1])
                changed = True
        if not changed:
            converged = True
            break
    if not converged:
        flags.append("BOM choice didn't settle within max_bom_passes; picks may depend on line order")

    close_ratio = need(sc.sc, "close_call_ratio")
    delta = need(sc.sc, "sensitivity_delta")
    lines_out, groups_out = [], []
    for u in units:
        ranking = sc.rank(u, picks)
        if not ranking:
            for ln in u.lines:
                lines_out.append(_empty_line(sc, ln))
                flags.append(f"{ln['ref']}: every candidate is filtered out by your constraints")
            continue
        top = ranking[0]
        runner = next((r for r in ranking[1:] if r[0] > 0), None)
        close = bool(runner and top[0] not in (0.0, INF) and runner[0] >= (1 - close_ratio) * top[0])
        # nudge each weight of each spec these lines use by +-delta; a changed winner is a judgment call
        sens = []
        for ln in u.lines:
            prof = sc.profile(ln)
            for sname, s in prof["specs"].items():
                if s["factor"] == "gate":
                    continue
                for sign in (1, -1):
                    w = {k: v["weight"] for k, v in prof["specs"].items() if v["factor"] != "gate"}
                    w[sname] = w[sname] * (1 + sign * delta)
                    alt = sc.rank(u, picks, {ln["type"]: w})[0]
                    if alt[0] > 0 and top[0] > 0 and any(alt[1][r].key != top[1][r].key for r in alt[1]):
                        sens.append({"line": ln["ref"], "spec": sname, "type": ln["type"],
                                     "weight_change": f"{'+' if sign > 0 else '-'}{delta:.0%}",
                                     "new_pick": {r: alt[1][r].part for r in alt[1]}})
        if u.group is not None:
            if top[0] > 0:  # rerun the circuit check on the parts actually picked
                final_check = run_check(u.group, {ln["ref"]: picks[ln["ref"]] for ln in u.lines}, cfg)
            else:
                final_check = {"ok": False, "metrics": {},
                               "message": "not run: no combination of passing parts (see each line's reasons)"}
                flags.append(f"group {u.name}: no combination of parts passes")
            groups_out.append({"group": u.name, "refs": [ln["ref"] for ln in u.lines], "check": u.group.get("check"),
                               **final_check})
        for ln in u.lines:
            ref = ln["ref"]
            pick = picks[ref]
            line_rank = []
            seen = set()
            for s, combo, costs, _chk in ranking:
                c = combo[ref]
                if c.key in seen:
                    continue
                seen.add(c.key)
                line_rank.append(_cand_row(sc, c, costs[ref], s))
            for c in sc.cands[ref]:  # candidates left out of group combos still get listed, unscored
                if c.key not in seen and not c.filtered:
                    line_rank.append(_cand_row(sc, c, None, None))
            hand = ln.get("hand_pick")
            ok_pick = top[0] > 0
            lines_out.append({
                "ref": ref, "type": ln["type"], "qty": ln["qty"], "group": ln.get("group"),
                "pick": pick.part if ok_pick else None, "pick_supplier": pick.supplier if ok_pick else None,
                "pick_mpn": pick.attrs.get("mpn") if ok_pick else None,
                "score": top[0], "hand_pick": hand,
                "agrees_with_hand_pick": (hand == pick.part) if hand and ok_pick else None,
                "close_call": close, "runner_up": runner[1][ref].part if close and runner else None,
                "runner_up_score": runner[0] if close and runner else None,
                "weight_sensitive": [x for x in sens if ref in x["new_pick"]],
                "ranking": line_rank, "filtered": _filtered(sc, ref),
            })
            if not ok_pick and not any(c.passed for c in sc.cands[ref]):
                flags.append(f"{ref}: no candidate passes")

    # BOM cost at this order size, listing fees charged once per listing
    shared: set = set()
    per_board = fee_total = 0.0
    for ln in req["lines"]:
        c = picks.get(ln["ref"])
        if c is None or c.offer is None or not c.passed:
            continue
        cost = line_cost(c, ln, cfg, boards, shared)
        shared.add(listing_key(c))
        per_board += cost["total"]
        fee_total += cost["listing_fee_total"]
    per_order = 0.0
    for s in sorted({c.supplier for c in picks.values()}):
        per_order += float((need(cfg, f"suppliers.{s}.fees").get("per_order") or 0)) * \
            _fx(cfg, need(cfg, f"suppliers.{s}.fees").get("currency"))
    return {
        "board": req.get("board"), "boards": boards, "currency": need(cfg, "order.currency"), "as_of": run_day,
        "snapshots": snap_rows, "config_digest": _digest(cfg), "requirements_digest": _digest(req),
        "converged": converged, "flags": flags, "lines": lines_out, "groups": groups_out,
        "bom": {"per_board": per_board, "listing_fees_total": fee_total, "listings": len(shared),
                "per_order_fees": per_order, "order_total": per_board * boards + per_order},
    }
