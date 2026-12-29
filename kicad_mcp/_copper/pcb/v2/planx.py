"""v2 plan fields: schema extension and resolution into ``V2Cfg`` (design §6.1, §9).

The plan stays one JSON object. ``guided.plan`` owns the v1 fields and the validation helpers;
this module adds the v2 fields to its field tables (``extend_schema``, called once when
``guided.plan`` is imported, so unknown fields still raise ``BAD_PLAN``) and turns their values into
a ``V2Cfg`` (``resolve``, called at the end of ``guided.plan.resolve``; the result is ``cfg.x``).

Reconciliation with the v1 schema (design §6.1): width, clearance, corridor, avoid, layer
directions, neck and max_vias already exist and are reused unchanged; nothing here renames or
shadows a v1 field. Every v2 field is optional and its default reproduces un-steered behaviour.

Imports from v2: ``types`` only.
"""
from __future__ import annotations

import difflib


ROLES = ("plane", "power", "pair", "bus", "critical", "signal")
ROLE_ORDER = {"critical": 0, "pair": 1, "bus": 2, "signal": 3, "power": 4, "plane": 5}

TIME_BUDGET_MAX_S = 14400          # a crowded board (600 connections, a 121-ball chip) still gains after an hour of search work
STAGES = ("classify", "power", "fanout", "global", "detail", "repair", "polish", "judge")
# ── schema (name -> help text; also what a model reads) ───────────────────
V2_GLOBAL: dict = {
    "stages": "v2: which stages run, any of classify, power, fanout, global, detail, repair, polish, judge "
              "(default all). With dry_run, stages ending at 'global' returns cuts + the corridor sketch in seconds",
    "spread": "v2: true (default) = after pulling tight, slide track runs away from other nets' copper where there "
              "is room, up to where a neighbour sees 5 % of a signal (from the height over the plane); a number = that target gap in mm "
              "(a net whose clearance is already that wide is left alone); false = off",
    "plane_rescue": "v2: true (default) = a connection with no way on the signal layers may cross a plane layer "
                    "(inner layer a pour covers); false keeps planes untouched, and is what a plan that names "
                    "global.layers itself gets unless it says true: those are the layers, no others",
    "constraints": "v2: 'auto' (default: the plan's length groups / pairs / widths plus what KiCad's rules, net classes "
                   "and net names say) | 'plan' (only what the plan declares) | 'report' (measure only) | 'off'",
}
CONSTRAINT_MODES = ("auto", "plan", "report", "off")
V2_NET: dict = {
    "role": "v2: plane | power | pair | bus | critical | signal (overrides the automatic role)",
    "protect": "v2: true = this net's copper is never ripped up to let another net through",
    "widths": "v2: {layer: mm} track width per layer (controlled impedance); `width` stays the value elsewhere",
    "z": "v2: 10..300 ohm, impedance label of the net (reported with the width; never changes a width)",
}
V2_TOP: dict = {
    "groups": "v2: [{nets:[...], tol, len, amp, name, off}] nets whose lengths must match within tol mm",
}
GROUP_FIELDS = {"nets": "[net or glob, ...] the members (required; one net is enough with len)",
                "tol": "0.01..100 mm allowed spread: every member within [longest - tol, longest], or within "
                       "len +- tol when len is given (required unless off)",
                "len": "0.1..1e5 mm explicit target length (default: the longest member after routing)",
                "amp": "0.3..20 mm largest meander amplitude for this group",
                "name": "label in reports (default G<n>)",
                "off": "true = these nets are in no length group, whatever the rules or names say"}
PAIR_X_FIELDS = {"skew": "0.005..100 mm max length difference inside the pair",
                 "uncoupled": "0..1e4 mm max length of each net that does not run beside its partner",
                 "coupled": "true (default when the pads allow it) = one object at the gap; false = two nets, one "
                            "after the other",
                 "z": "10..300 ohm differential impedance label (reported; never changes a width)"}

# other spellings a caller is likely to try (the BAD_PLAN hint then names the real field)
FIELD_ALIASES = {"tolerance": "tol", "tolerance_mm": "tol", "target": "len", "target_mm": "len", "length": "len",
                 "target_length": "len", "amplitude": "amp", "max_skew": "skew", "max_skew_mm": "skew",
                 "skew_mm": "skew", "impedance": "z", "impedance_ohm": "z", "ohm": "z", "max_uncoupled": "uncoupled"}

SCHEMA_V2 = """
// further fields:
 global: {stages:["classify","power","fanout","global","detail","repair","polish","judge"],
          plane_rescue:true}
 nets: {"<name|glob>": {role:"plane"|"power"|"pair"|"bus"|"critical"|"signal", protect:true}}
 global.constraints:"auto"|"plan"|"report"|"off", groups: [{nets:[..], tol:0.5, len, amp, name, off}] (length match),
 diff_pairs[]: + skew, uncoupled, coupled, z; nets: + widths:{"F.Cu":0.15}, z:50"""
_MARK = "// further fields"


def extend_schema(plan_module) -> None:
    """Add the v2 fields to guided.plan's field tables and schema text. Idempotent."""
    for k, v in V2_GLOBAL.items():
        plan_module.GLOBAL_FIELDS.setdefault(k, v)
    for k, v in V2_NET.items():
        plan_module.NET_FIELDS.setdefault(k, v)
    pf = plan_module.PLAN_FIELDS
    pf.setdefault("groups", [GROUP_FIELDS])
    for k, v in PAIR_X_FIELDS.items():
        plan_module.PAIR_FIELDS.setdefault(k, v)
    if hasattr(plan_module, "FIELD_ALIASES"):
        plan_module.FIELD_ALIASES.update(FIELD_ALIASES)
    if _MARK not in plan_module.SCHEMA_TEXT:
        plan_module.SCHEMA_TEXT = plan_module.SCHEMA_TEXT + SCHEMA_V2


# ── resolved configuration ────────────────────────────────────────────────
class NetX:
    """Resolved v2 hints of one net."""
    __slots__ = ("role", "protect")

    def __init__(self):
        self.role = None          # None = decide automatically (classify)
        self.protect = False

    def as_dict(self) -> dict:
        d = {}
        for k in self.__slots__:
            v = getattr(self, k)
            if v:
                d[k] = v
        return d


_NO_NET = NetX()


class V2Cfg:
    """Resolved v2 hints + auto{} (everything the router decided on its own, filled by the stages)."""

    def __init__(self):
        self.stages = STAGES                 # canonical order, always contains 'classify'
        self.spread = True                   # polish's spread pass: True | False | target gap in mm
        self.plane_rescue = True             # failed connections may cross a plane layer (engine, after the ladder)
        self.nets = {}                       # net name -> NetX (only nets with a v2 hint)
        self.given = []                      # 'scope.field' of every v2 field the plan set (sorted)
        self.warnings = []
        self.auto = {"roles": {}, "buses": [], "widths": {}, "layer_dirs": {}}
        self.cons_plan = cons_plan_default() # the plan's constraint declarations, validated (design §14.3)
        self.cons = None                     # constraints.Constraints once the engine resolved them (design §14.2)
        self.kept = None                     # copper of an earlier run that may move (kept.py), set by session.route
        self.cons_env = None                 # {'stack', 'die', 'use_height'} for constraints.net_length

    # ── lookups the stages use ────────────────────────────────────────────
    def net(self, name) -> NetX:
        return self.nets.get(name, _NO_NET)

    def has(self, stage: str) -> bool:
        return stage in self.stages

    @property
    def last_stage(self) -> str:
        return self.stages[-1]

    def as_dict(self) -> dict:
        """Everything resolved, as plain data (auto{} excluded): equal dicts = equal steering."""
        return {
            "stages": list(self.stages), "spread": self.spread, "plane_rescue": self.plane_rescue,
            "nets": {n: self.nets[n].as_dict() for n in sorted(self.nets) if self.nets[n].as_dict()},
            "constraints": cons_plan_dict(self.cons_plan),
        }


def cons_plan_default() -> dict:
    """V2Cfg.cons_plan of a plan that says nothing about constraints.
      mode         'auto' | 'plan' | 'report' | 'off'
      groups       [{'name' | None, 'nets': (sorted names), 'tol', 'len' | None, 'amp' | None}]
      off          (nets vetoed by groups[].off)          no_groups   True for ``groups: []``
      pairs        {p net: {'n', 'gap' | None, 'width' | None, 'skew', 'uncoupled', 'coupled', 'z'}} (as declared)
      pairs_given  the plan has a diff_pairs list (then it is the whole list: name detection is off)
      widths       {net: ((layer index, mm), ...)}         z   {net: ohm}"""
    return {"mode": "auto", "groups": [], "off": (), "no_groups": False, "pairs": {}, "pairs_given": False,
            "widths": {}, "z": {}}


def cons_plan_dict(cp: dict) -> dict:
    """cons_plan as plain, comparable data (for as_dict)."""
    cp = cp or cons_plan_default()
    return {"mode": cp["mode"], "groups": [{k: (list(v) if isinstance(v, tuple) else v) for k, v in g.items()}
                                           for g in cp["groups"]],
            "off": sorted(cp["off"]), "no_groups": cp["no_groups"],
            "pairs": {p: {k: v for k, v in d.items() if v is not None} for p, d in sorted(cp["pairs"].items())
                      if any(d.get(k) is not None for k in PAIR_X_FIELDS)},
            "widths": {n: [list(t) for t in w] for n, w in sorted(cp["widths"].items())},
            "z": dict(sorted(cp["z"].items()))}


def resolve(board, plan: dict | None, cfg) -> V2Cfg:
    """v2 part of the plan -> V2Cfg. Raises ToolError(code='BAD_PLAN') via guided.plan._bad.

    Called by guided.plan.resolve after the v1 part is validated (so plan / global / nets / regions
    have the right shapes and only known fields). Adds the top-level v2 fields to cfg.used and its
    own notes to cfg.warnings."""
    from ..guided import plan as P
    bad, num = P._bad, P._num
    plan = plan or {}
    x = V2Cfg()
    given = set()
    names = P._Names(board)

    # ── global ────────────────────────────────────────────────────────────
    g = plan.get("global") or {}
    for k in V2_GLOBAL:
        if g.get(k) is not None:
            given.add(f"global.{k}")
    if g.get("stages") is not None:
        st = g["stages"]
        if not isinstance(st, (list, tuple)) or not st or not all(isinstance(s, str) for s in st):
            bad(f"plan.global.stages must be a non-empty list of stage names, got {st!r}", fix=f"stages: {list(STAGES)}")
        unknown = [s for s in st if s not in STAGES]
        if unknown:
            hint = [difflib.get_close_matches(s, STAGES, 1) for s in unknown]
            bad(f"plan.global.stages: unknown stage(s) {unknown}; valid: {list(STAGES)}",
                fix="; ".join(f"'{s}' → '{h[0]}'" for s, h in zip(unknown, hint) if h) or None)
        x.stages = tuple(s for s in STAGES if s in st or s == "classify")
        if "classify" not in st:
            x.warnings.append("global.stages: 'classify' always runs (every other stage needs its connections)")
    if g.get("layers"):
        x.plane_rescue = False          # the caller named the layers: a cut in a plane is not theirs to find out later
    if g.get("spread") is not None:
        if isinstance(g["spread"], bool):
            x.spread = g["spread"]
        else:
            x.spread = num(g["spread"], "global.spread", 0.05, 5.0)
    if g.get("plane_rescue") is not None:
        if not isinstance(g["plane_rescue"], bool):
            bad(f"plan.global.plane_rescue must be true or false, got {g['plane_rescue']!r}")
        x.plane_rescue = g["plane_rescue"]
    cp = x.cons_plan
    if g.get("constraints") is not None:
        if g["constraints"] not in CONSTRAINT_MODES:
            close = difflib.get_close_matches(str(g["constraints"]), CONSTRAINT_MODES, 1)
            hint = f"did you mean '{close[0]}'? " if close else ""
            bad(f"plan.global.constraints must be one of {list(CONSTRAINT_MODES)}, got {g['constraints']!r}",
                fix=hint + "'auto' = the plan plus what KiCad's rules, net classes and net names say; 'plan' = only "
                "what the plan declares; 'report' = measure, lay no extra copper; 'off' = ignore constraints")
        cp["mode"] = g["constraints"]

    # ── nets: globs in plan order first, exact names last (same precedence as the v1 fields) ──
    keyed = []
    for pat, d in (plan.get("nets") or {}).items():
        v2 = {k: d[k] for k in V2_NET if d.get(k) is not None}
        if not v2:
            continue
        hits = names.match(pat, "nets")
        keyed.append((0 if hits == [pat] else -1, pat, hits, v2))
    merged = {}
    for _exact, pat, hits, v2 in sorted(keyed, key=lambda t: t[0]):
        for n in hits:
            merged.setdefault(n, {}).update(v2)
    for n in sorted(merged):
        d = merged[n]
        if n not in cfg.nets:
            continue                      # fewer than two pads: nothing to route, nothing to steer
        nc = cfg.nets[n]
        where = f"nets['{n}']"
        nx = NetX()
        for k in d:
            given.add(f"nets.{k}")
        if "role" in d:
            if d["role"] not in ROLES:
                bad(f"plan.{where}.role must be one of {list(ROLES)}, got {d['role']!r}")
            if d["role"] == "pair" and not nc.dp_partner:
                bad(f"plan.{where}.role='pair' but {n} is in no differential pair",
                    fix=f"declare it: plan.diff_pairs=[{{'p': '{n}', 'n': '<its partner>'}}]")
            if d["role"] == "plane" and not board.nets[n].has_pour:
                bad(f"plan.{where}.role='plane' but {n} has no pour to connect to",
                    fix=f"pcb_pour(net='{n}') first, or use role 'power' to route it as wide tracks")
            nx.role = d["role"]
        if "protect" in d:
            if not isinstance(d["protect"], bool):
                bad(f"plan.{where}.protect must be true or false, got {d['protect']!r}")
            nx.protect = d["protect"]
        if "widths" in d:
            wd = d["widths"]
            if not isinstance(wd, dict) or not wd:
                bad(f"plan.{where}.widths must be an object like {{'F.Cu': 0.15, 'In2.Cu': 0.11}} (mm per layer)",
                    fix=f"one width on every layer is plan.{where}.width")
            lo_w = board.rules["track_width"]
            by = {}
            for lk, wv in wd.items():
                lay = P._layer(board, lk, f"{where}.widths")
                w_ = num(wv, f"{where}.widths.{lk}", 0.01, 20.0)
                if w_ < lo_w - 1e-9:
                    bad(f"plan.{where}.widths.{lk}={w_} is below the board's minimum track width {lo_w} mm",
                        fix=f"use a width >= {lo_w}")
                by[lay] = w_
            cp["widths"][n] = tuple(sorted(by.items()))
        if "z" in d:
            cp["z"][n] = num(d["z"], f"{where}.z", 10.0, 300.0)
        if nx.as_dict():
            x.nets[n] = nx

    # ── constraints: differential-pair extras (the v1 part validated p / n / gap / width) ──
    cp["pairs_given"] = plan.get("diff_pairs") is not None
    for i, d in enumerate(plan.get("diff_pairs") or []):
        pn, nn = names.match(d["p"], f"diff_pairs[{i}].p")[0], names.match(d["n"], f"diff_pairs[{i}].n")[0]
        e = {"n": nn, "gap": float(d["gap"]) if d.get("gap") is not None else None,
             "width": float(d["width"]) if d.get("width") is not None else None,
             "skew": None, "uncoupled": None, "coupled": None, "z": None}
        if d.get("skew") is not None:
            e["skew"] = num(d["skew"], f"diff_pairs[{i}].skew", 0.005, 100.0)
        if d.get("uncoupled") is not None:
            e["uncoupled"] = num(d["uncoupled"], f"diff_pairs[{i}].uncoupled", 0.0, 1e4)
        if d.get("coupled") is not None:
            if not isinstance(d["coupled"], bool):
                bad(f"plan.diff_pairs[{i}].coupled must be true or false, got {d['coupled']!r}",
                    fix="false = route the two nets one after the other (not gap-coupled)")
            e["coupled"] = d["coupled"]
        if d.get("z") is not None:
            e["z"] = num(d["z"], f"diff_pairs[{i}].z", 10.0, 300.0)
        cp["pairs"][pn] = e
        extra = {k: e[k] for k in PAIR_X_FIELDS if e[k] is not None}
        if extra:
            given.update(f"diff_pairs.{k}" for k in extra)
            for u in cfg.used.get("diff_pairs") or []:
                if u.get("p") == pn:
                    u.update(extra)

    # ── constraints: length groups ────────────────────────────────────────
    groups = plan.get("groups")
    if groups is not None:
        given.add("groups")
        if not isinstance(groups, (list, tuple)):
            bad("plan.groups must be a list of {nets, tol, len, amp, name, off}",
                fix='e.g. groups: [{"nets": ["/SD_*"], "tol": 0.5}]; groups: [] = no length groups at all')
        cp["no_groups"] = not groups
        in_group, off, used_g = {}, [], []
        for i, d in enumerate(groups):
            P._fields(d, GROUP_FIELDS, f"groups[{i}]")
            if not isinstance(d.get("nets"), (list, tuple)) or not d["nets"]:
                bad(f"plan.groups[{i}] needs nets: [net or glob, ...]")
            members = []
            for pat in d["nets"]:
                for n in names.match(pat, f"groups[{i}].nets"):
                    if n not in members and n in cfg.nets:
                        members.append(n)
            if d.get("off") is not None and not isinstance(d["off"], bool):
                bad(f"plan.groups[{i}].off must be true or false, got {d['off']!r}")
            if d.get("off"):
                off.extend(members)
                used_g.append({"nets": sorted(members), "off": True})
                continue
            if d.get("tol") is None:
                bad(f"plan.groups[{i}] needs tol: the allowed length spread in mm",
                    fix='e.g. {"nets": [...], "tol": 0.5}; {"nets": [...], "off": true} takes the nets out of every group')
            tol = num(d["tol"], f"groups[{i}].tol", 0.01, 100.0)
            ln = num(d["len"], f"groups[{i}].len", 0.1, 1e5) if d.get("len") is not None else None
            amp = num(d["amp"], f"groups[{i}].amp", 0.3, 20.0) if d.get("amp") is not None else None
            if d.get("name") is not None and (not isinstance(d["name"], str) or not d["name"].strip()):
                bad(f"plan.groups[{i}].name must be a non-empty string, got {d['name']!r}")
            if len(members) < (1 if ln is not None else 2):
                bad(f"plan.groups[{i}] needs at least two routable nets (one is enough with len), got {members}",
                    fix="a single net to a fixed length: add len; nets with fewer than two pads do not count")
            for n in members:
                if n in in_group:
                    bad(f"plan.groups[{i}]: {n} is already in groups[{in_group[n]}] — a net can be in one length group",
                        fix=f"drop it from one of the two, or merge groups[{in_group[n]}] and groups[{i}]")
                in_group[n] = i
            e = {"name": d["name"].strip() if d.get("name") else None, "nets": tuple(sorted(members)), "tol": tol,
                 "len": ln, "amp": amp}
            cp["groups"].append(e)
            used_g.append({k: (list(v) if isinstance(v, tuple) else v) for k, v in e.items() if v is not None})
        cp["off"] = tuple(sorted(set(off) - set(in_group)))
        cfg.used["groups"] = used_g

    x.given = sorted(given)
    cfg.warnings.extend(x.warnings)
    return x


# ── helpers for the engine, the tools and the tests ───────────────────────


def pad_minor(pad) -> float:
    """Smallest copper dimension of a pad, mm (0.0 when it has no copper)."""
    best = 0.0
    for shapes in pad.shapes.values():
        for s in shapes:
            if s.kind == "box":
                m = 2.0 * (min(s.g[4], s.g[5]) + s.g[6])
            else:
                m = min(s.bbox[2] - s.bbox[0], s.bbox[3] - s.bbox[1])
            if m > 0 and (best == 0.0 or m < best):
                best = m
    return best

