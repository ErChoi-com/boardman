"""The only orchestrator of router v2 (design §2, §9).

    route(pr, cfg, x, ex, *, scratch, baseline_raw, budget_units, progress=None) -> dict

runs the stage pipeline on one ``Ctx`` and leaves the judged result in ``scratch.pcb``; the session-level write
(checkpoint, all-or-nothing, dry_run) stays in ``guided/session.py``::

    classify → power → fanout → global → detail → together → joins → repair → vias → room → polish → judge (+ pours pass)

Rules this file enforces:

* **Keep-best gate**: after every search stage the state score is compared with the score before it; a stage that
  made the result worse is undone. The reservation stages (power, fanout, global) are gated on their copper being
  legal by the oracle instead (they do not close connections). The judge keeps its own best round.
* **Budget** in deterministic work units (``time_budget_s × 200 000``): each stage gets ``STAGE_SHARE`` of it. No wall clock in any decision.
* **Determinism**: stages run in a fixed order on canonical data; the commit list comes from ``RouteState.export``.
* **No silent loss**: every connection ends as routed, or in ``failed[]`` with a reason, or in ``skipped[]`` /
  ``removed_after_drc[]``.

A stage that raises is undone and reported in ``warnings`` and in its ``stages[]`` entry (``STRICT``
re-raises instead: the tests set it); KiCad I/O errors (``ToolError``) always propagate.
"""
from __future__ import annotations

import copy
import dataclasses
import importlib
import math
import time
from pathlib import Path

from ...mcp.registry import ToolError
from ..core import geom
from ..guided import model, plan as planmod
from .supply_vias import SupplyVias
from ..core import way
from ..core.types import WORK_PER_SECOND, Budget, ConnV2, Ctx, StageReport, Terminal

# stage shares of the search budget (unused share rolls forward)
STAGE_SHARE = {"power": 0.03, "fanout": 0.05, "global": 0.10, "detail": 0.45, "repair": 0.22, "polish": 0.10,
               "judge": 0.05}
_MODULE = {"global": "globalroute", "together": ".core.together", "pieces": ".core.pieces", "kio": ".boardfile"}
# where each stage sits on the 0..1 progress bar the session shows (session uses 0..0.06 and the tail itself)
_SPAN = {"classify": (0.06, 0.08), "power": (0.08, 0.10), "fanout": (0.10, 0.13), "global": (0.13, 0.18),
         "detail": (0.18, 0.60), "repair": (0.60, 0.70), "polish": (0.70, 0.76), "judge": (0.76, 0.92),
         "pours": (0.92, 0.95), "tune": (0.95, 0.96)}
JUDGE_FLOOR = 0.10           # ... and at least this share of the whole budget, whatever the search stages used
JUDGE_FLOOR_S = 2.0          # the judge's re-routes always get at least this much search (seconds of budget)
POURS_SHARE = 0.2            # pads a pour misses are cheap to connect: they always get a slice
TUNE_SHARE = 0.05            # length tuning (v2/tune.py, judged by judge.tune_pass): its slice, a floor (design §14.6)
POLISH_SLACK = 0.02          # polish may add this share of the routed length for clean-up edits (odd angles, stubs)
POLISH_SLACK_MIN = 1.0       # ... and at least this many mm
PLANE_COST = 2.5             # plane rescue: cost multiplier of a plane layer for a connection that failed without it
RETREE_SHARE = 0.15          # connections that all end on one unreachable pad are re-aimed at each other's far ends, with this share of the budget (a floor)
PLANE_LADDER_SHARE = 0.10    # ... then the repair ladder for what is still open, planes open to every unpoured net, with this share of the budget (a floor as well)
CONTEST_MIN = 3              # all connections planned at once (together.py) when at least this many are open; fewer are the ladder's work
CONTEST_SHARE = 0.3          # ... and rip-up over the whole board for what that leaves: its share of the budget, a floor
ROOM_SHARE = 0.10            # room between tracks (room.py), once nothing is open: its share, a floor
TOGETHER_SHARE = 2.0         # the most the two may take, whatever the others used. The planning ends by itself,
#                              (detail.route_conn(bridge=...)): stitch vias, island joins; points sampled per side to find where the two sides are nearest
POUR_RIP_VICTIMS = 3         # ... and last a bridge that moves routed connections out of its way (KiCad judges each): at most this many connections moved for one bridge
POUR_RIP_PRICE = 4.0         # ... mm a bridge may detour to spare one routed connection
POUR_RIP_SHARE = 0.2         # ... its own share of the budget (a floor: victims are re-routed with it)
POUR_RIP_ALTS = 4            # ... bridges tried per pad (a connection that cannot move is fixed for the next)
DIAG_MAX = 40                # failed[] records completed by a priced search when no blocker is named
DIAG_WORK = 80_000           # ... work units for each (not charged to the run's budget)
TIDY_SHARE = 0.25            # share of a judge re-route's budget the tidy of its new copper may use
REVIA_SHARE = 0.10           # before polish: connections with vias are re-laid via-frugally (polish.revia) with at most this share, when that much is left
VIA_FRUGAL_LADDER = (3.0, 8.0)  # the multiples tried in turn while each ends complete and clean; fewest vias wins
VIA_FRUGAL_FAILS = 0.03      # "easy": the frugal detail stage fails at most this share of the pad-to-pad connections
VIA_FRUGAL_FAILS_MIN = 2     # ... or this many, and the frugal run ends complete and clean; else the normal run, fresh




STRICT = False               # a stage that raises stops the run instead of being undone and reported (the tests set it)


def _module(name: str):
    """The module of a stage / helper."""
    return importlib.import_module("." + _MODULE.get(name, name), __package__)


def pour_connections(board, cfg, nets) -> list[ConnV2]:
    """The pads of these nets that their pour doesn't reach on this (refilled) board: each group of joined pads but the main one, to an open
    terminal (``pieces.is_open``: anything else of the net)."""
    classify, out = _module("classify"), []
    for name in sorted(board.clusters):
        cl = board.clusters[name]
        if name not in nets or not board.nets[name].has_pour or len(cl) < 2 or cfg.net(name).skip:
            continue
        nc = cfg.net(name)
        for a, b, est, _tree in classify._plane_edges(cl):
            out.append(ConnV2(idx=len(out), net=name, a=classify._terminal(a), b=Terminal(x=b.x, y=b.y, layers=()), est=est, role="plane",
                              width=nc.width, neck=min((*nc.neck_widths, nc.width)), clearance=nc.clearance, via=(nc.via, nc.drill),
                              rank=(est, len(out)), tree_target=True, pin_neck=nc.pin_neck))
    return out


def skipped_nets(board, cfg) -> list[dict]:
    """Nets the plan leaves alone."""
    out = []
    for name in sorted(board.clusters):
        cl = board.clusters[name]
        nc = cfg.nets.get(name)
        if nc is None or len(cl) < 2 or not nc.skip or nc.skip_reason == "not selected":
            continue
        out.append({"net": name, "connections": len(cl) - 1, "reason": nc.skip_reason or "plan: skip"})
    return out


def targeted(targets, unconnected) -> int:
    return sum(int(v) for n, v in (unconnected or {}).items() if n in targets)


# ── the pipeline ──────────────────────────────────────────────────────────
class _NotEasy(Exception):
    """The via-frugal trial gave up: the board is routed by the normal run."""


class _Run:
    """One engine run: the context, the budget and the stage loop."""

    def __init__(self, pr, cfg, x, ex, scratch, baseline_raw, budget_units, progress):
        self.pr, self.cfg, self.scratch, self.baseline_raw = pr, cfg, scratch, baseline_raw
        self.x = x
        self.ex = ex
        self.progress = progress
        self.total = Budget(int(budget_units))
        self.warnings: list[str] = []
        self.notes: list[str] = []
        self.passes: list[dict] = []
        self.failed_seen: dict = {}          # (net, from, to) -> failed dict reported by a stage
        self.judged = False
        self.frugal = None                   # a trial with dear vias (_few_vias): True, then how many hard failures of the search it may have
        self.bridged = 0                     # pad-to-pour connections closed by a bridge (stitch via / island join)
        self.pour_rips = 0                   # bridge proposals that moved routed connections (handed to KiCad)
        self._diagnosed: set = set()         # connections whose failed[] record got a priced-search diagnosis
        self.targets: set = set()
        self.ctx: Ctx | None = None

    # ── progress: a stage reports 0..1, the session bar gets its span ─────
    def _progress_for(self, stage: str):
        if not self.progress:
            return None
        a, b = _SPAN.get(stage, (0.0, 1.0))
        cb = self.progress

        def f(frac, msg):
            try:
                cb(a + (b - a) * max(0.0, min(1.0, float(frac))), msg)
            except Exception:  # noqa: BLE001
                pass
        return f

    # ── build the context ─────────────────────────────────────────────────
    def setup(self):
        from ..core.oracle import Oracle
        from ..guided.model import local_overrides_from_file
        pieces = _module("pieces")
        pr, cfg = self.pr, self.cfg
        board = model.Board(self.ex, model.dru_minimums(Path(pr.dir) / f"{pr.name}.kicad_dru"))
        try:
            overrides = local_overrides_from_file(pr.pcb)
        except OSError:
            overrides = None
            self.warnings.append("could not read footprint clearance overrides / mask margins from the board file: "
                                 "the exact checker runs without them (KiCad DRC still judges the result)")
        self.overrides = overrides
        oracle = Oracle(board, overrides=overrides)
        for name in sorted(cfg.nets):                      # plan clearances above the class (W0 note 8)
            if name in board.nets and cfg.nets[name].clearance > board.nets[name].clearance + 1e-9:
                oracle.set_clearance(name, cfg.nets[name].clearance)
        # the plan's forbidden areas (regions[].forbid, nets[..].avoid, strict corridors) are rules of the exact
        # checker: no stage can place copper there, whatever its own search looked at
        oracle.set_plan(cfg)
        x = self.x
        if x is None:
            x = self.x = _module("planx").V2Cfg()
        self.ctx = ctx = Ctx(board=board, cfg=cfg, x=x, others=SupplyVias(), oracle=oracle, state=None, conns=[], corridors={}, tiles=None,
                             history={}, reports=[], progress=None)
        self.constraints(board, x)          # before S0: classify orders the members of tuned groups early
        # S0: connections (the state needs them before anything else can run)
        ctx.progress = self._progress_for("classify")
        ctx.state = pieces.RouteState(oracle, ctx.conns)       # classify may look at the (empty) state
        rep = _module("classify").run(ctx, self.total.sub(0.01))
        ctx.state = pieces.RouteState(oracle, ctx.conns)
        # the nets this run routes: not skipped by the plan, or given connections by classify all the same
        self.targets = {n for n, nc in cfg.nets.items() if not nc.skip} | {c.net for c in ctx.conns}
        ctx.history["targets"] = self.targets
        rep.score = ctx.state.score()
        ctx.reports.append(rep)
        self.passes.append({"pass": "classify", "connections": len(ctx.conns), "routed": 0, "seconds": 0.0, "work": 0})
        return ctx

    def constraints(self, board, x) -> None:
        """Electrical constraints (design §14): the plan's declarations plus what KiCad's rules, net classes and
        net names say, resolved once per plan object (``x.cons``; a copy of ``x`` made for another pipeline run
        carries it) and listed in ``auto.constraints``. Nothing here changes copper."""
        cmod = _module("constraints")
        try:
            if getattr(x, "cons", None) is None:
                proj = cmod.read_project(self.pr, layers=board.L)
                x.cons = cmod.resolve(board, self.cfg, x, proj)
                for n, rule in x.cons.widths.items():       # a width that is a rule is no wish: no thinner stretch
                    if not rule.neck and n in self.cfg.nets:
                        self.cfg.nets[n].neck_widths = []
                x.cons_env = {"stack": proj.stack, "die": proj.die, "use_height": proj.use_height,
                              "tuning": proj.tuning}
            pv = cmod.preview(x.cons)
            if pv and isinstance(getattr(x, "auto", None), dict):
                x.auto["constraints"] = pv
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001
            if STRICT:
                raise
            x.cons = None
            self.warnings.append(f"electrical constraints could not be resolved ({type(e).__name__}: {e}): "
                                 "routed without them")

    # ── one stage with its gate ───────────────────────────────────────────
    def stage(self, name: str, fn, budget: Budget, gate: str) -> StageReport:
        """gate: 'score' (undo when the score got worse) | 'legal' (undo when new copper is illegal) | 'none'."""
        ctx, state = self.ctx, self.ctx.state
        ctx.progress = self._progress_for(name if name in _SPAN else "detail")
        snap = state.snapshot()
        score0 = state.score()
        ids0 = {p.id for p in state.pieces()} if gate == "legal" else None
        t0 = time.time()
        used0 = budget.used
        try:
            rep = fn(budget)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001 — another work package's stage must not take the route down
            if STRICT:
                raise
            state.restore(snap)
            rep = StageReport(name=name, notes=[f"stage failed and was undone: {type(e).__name__}: {e}"])
            self.warnings.append(f"v2 stage '{name}' failed ({type(e).__name__}: {e}); its work was undone and the "
                                 "pipeline went on without it")
        if not isinstance(rep, StageReport):
            rep = StageReport(name=name)
        rep.name = name
        score1 = state.score()
        if gate == "tidy":
            # polish: nothing but length may get worse, and length by no more than the clean-up allowance plus what
            # its spread pass spent on room between tracks (capped there at polish.SPREAD_GROW of the routed length)
            slack = float(getattr(self.x, "polish_slack_mm", 0.0) or 0.0) + float((rep.data or {}).get("spread_mm", 0.0))
            if not score1.longer_only(score0, slack):
                state.restore(snap)
                rep.notes.append("made the result worse (score " + _fmt(score1) + " vs " + _fmt(score0) + "): undone")
                rep.data = dict(rep.data or {}, undone=True)
        elif gate == "score" and score1 > score0:
            state.restore(snap)
            rep.notes.append("made the result worse (score " + _fmt(score1) + " vs " + _fmt(score0) + "): undone")
            rep.data = dict(rep.data or {}, undone=True)
        elif gate == "legal":
            bad = None
            for p in state.pieces():
                if p.id not in ids0:
                    bad = ctx.oracle.piece_ok(p)
                    if bad:
                        break
            if bad:
                state.restore(snap)
                rep.notes.append(f"placed copper the exact checker rejects ({bad.rule} to {bad.tag or bad.net} at "
                                 f"({round(bad.at[0], 3)}, {round(bad.at[1], 3)})): the stage was undone")
                rep.data = dict(rep.data or {}, undone=True)
        rep.score = state.score()
        if not rep.work:
            rep.work = budget.used - used0
        if not (rep.data or {}).get("undone"):
            for e in (rep.data or {}).get("failed") or []:
                if isinstance(e, dict) and e.get("net"):
                    self.failed_seen[(e["net"], e.get("from"), e.get("to"))] = e
        ctx.reports.append(rep)
        n_ok = sum(1 for c in ctx.conns if state.status(c.idx) == "routed")
        self.passes.append({"pass": name, "connections": len(ctx.conns), "routed": n_ok,
                            "seconds": round(time.time() - t0, 2), "work": rep.work})
        return rep

    def plan_audit(self) -> int:
        """The plan's forbidden areas are a contract, not a cost: before KiCad sees the copper, every piece of this
        run is checked against them once more (``oracle.plan_hit``, the rule every search already obeys). A piece
        that enters one — a stage that added copper without asking the exact checker — is taken out with its whole
        connection, which is reported as failed. Returns how many pieces still offend (0 = the state is clean)."""
        ctx, state = self.ctx, self.ctx.state
        orc = ctx.oracle
        if not getattr(orc, "plan_on", False):
            return 0

        def hits():
            out = []
            for p in sorted(state.pieces(), key=lambda p: p.id):
                tag = orc.plan_hit(p.net, None if p.kind == "via" else p.layer, p.x1, p.y1, p.x2, p.y2)
                if tag:
                    out.append((p, tag))
            return out
        bad = hits()
        if not bad:
            return 0
        conns = {}
        for p, tag in bad:
            if p.conn >= 0:
                conns.setdefault(p.conn, (p, tag))
            else:
                state.remove(p.id)
        for conn in sorted(conns):
            p, tag = conns[conn]
            state.rip_conn(conn, protected=True)
            state.set_status(conn, "failed", {"reason": f"routed through {tag}: removed (the plan forbids copper of "
                                                        f"{p.net} there)", "where": (p.x1, p.y1)})
        self.warnings.append(f"{len(bad)} piece(s) of new copper entered a forbidden area of the plan and were "
                             f"removed with their connection(s) before the board was checked")
        return len(hits())

    def drop_idle_escapes(self) -> int:
        """Fan-out escape vias the search then did not use: the pad's connections left on the pad's own layer and
        the via has copper on one layer only — KiCad reports it as ``via_dangling`` and it blocks the other layer
        for nothing. Such a via is removed (its stub on the pad layer stays: other copper may tee onto it) unless
        that would open a routed connection. Vias of a net with a pour, or left for one, stay: the pour is their
        other side. Returns how many were removed."""
        ctx, state, board = self.ctx, self.ctx.state, self.ctx.board
        power = _module("power")
        n = 0
        for p in sorted(state.pieces(), key=lambda p: p.id):
            if p.kind != "via" or p.stage != "fanout":
                continue
            net = board.nets.get(p.net)
            if net is None or net.has_pour or power.left_for_pour(self.cfg, p.net):
                continue
            if any(len(pad.layers) > 1 and math.hypot(pad.x - p.x1, pad.y - p.y1) <= 1.0 for pad in net.pads):
                continue                    # at a through-hole pad of its net: not an escape to judge here
            reach = p.w / 2
            layers = set()
            for s in state.pieces(net=p.net):
                if s.kind == "seg" and geom.pt_seg_dist(p.x1, p.y1, s.x1, s.y1, s.x2, s.y2) <= reach + s.w / 2:
                    layers.add(s.layer)
            for t in getattr(board, "kept_tracks", None) or ():
                if t[0] == p.net and geom.pt_seg_dist(p.x1, p.y1, t[2], t[3], t[4], t[5]) <= reach + t[6] / 2:
                    layers.add(t[1])
            if len(layers) != 1:
                continue                    # used on both sides — or touched by nothing at all (not ours to judge)
            before = (state.dangling(p.net), state.dangling(p.net, True))
            snap = state.snapshot()
            state.remove(p.id)
            if (state.dangling(p.net), state.dangling(p.net, True)) != before:
                state.restore(snap)
                continue
            n += 1
        if n:
            self.notes.append(f"{n} fan-out escape via(s) the routes did not use were removed")
        return n

    def _failed_ids(self) -> list[int]:
        st = self.ctx.state
        return [c.idx for c in sorted(self.ctx.conns, key=lambda c: (c.rank, c.idx)) if st.status(c.idx) != "routed"]

    def reroute(self, ids: list[int], budget: Budget) -> None:
        """What the judge calls for the connections it removed: S4/S5 for exactly those."""
        ctx, st = self.ctx, self.ctx.state
        ids = [i for i in ids if st.status(i) != "routed"]
        pmod = _module("pairs")
        if ids and ctx.history.get("pairs"):
            # a lane of a coupled pair is never re-routed alone: its partner's lane comes out too and the two
            # are laid together again (or, when that is refused, each on its own — reported as uncoupled)
            ids = [i for i in pmod.with_partners(ctx, ids) if st.status(i) != "routed"]
        ids0 = list(ids)
        chain = (lambda b, only: _module("detail").run(ctx, b, only=only), lambda b, only: _module("repair").run(ctx, b, only=only),
                 lambda b, only: self.join_pads(ctx, [i for i in only if _is_open_conn(ctx, i)], b))
        saved = ctx.progress
        ctx.progress = None
        try:
            for fn in chain:
                ids = [i for i in ids if st.status(i) != "routed"]
                if not ids or budget.spent_out():
                    break
                try:
                    rep = fn(budget, list(ids))
                    failed = (getattr(rep, "data", None) or {}).get("failed")
                    for e in failed if isinstance(failed, list) else ():
                        if isinstance(e, dict) and e.get("net"):
                            self.failed_seen[(e["net"], e.get("from"), e.get("to"))] = e
                except ToolError:
                    raise
                except Exception as e:  # noqa: BLE001
                    if STRICT:
                        raise
                    self.warnings.append(f"v2 re-route after DRC failed ({type(e).__name__}: {e}); the connections "
                                         "stay removed and are reported")
            self._tidy(sorted(i for i in ids0 if st.status(i) == "routed"), budget)
        finally:
            ctx.progress = saved

    def _tidy(self, ids: list[int], budget: Budget) -> None:
        """Copper a re-route laid gets what the first route's copper got before the judge saw it: the via-frugal
        re-lay and the polish passes (widen included, so a power net is not left at neck width), on exactly those
        connections. Both keep only edits that leave ``state.score()`` no worse."""
        pmod = _module("polish")
        if not ids or budget.spent_out():
            return
        st = self.ctx.state
        snap = st.snapshot()
        tb = budget.sub(TIDY_SHARE)         # its own slice: the judge's later re-routes keep the rest
        try:
            pmod.revia(self.ctx, tb, only=ids)
            if not tb.spent_out():
                pmod.run(self.ctx, tb, only=ids)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001 — tidying is optional: the re-routed copper stands as laid
            if STRICT:
                raise
            st.restore(snap)
            self.warnings.append(f"v2 tidy after re-route failed ({type(e).__name__}: {e}); the copper stays as laid")

    # ── the stage loop ────────────────────────────────────────────────────
    def run(self):
        ctx = self.setup()
        if self.frugal:
            n_sig = sum(1 for c in ctx.conns if c.b.pad or c.b.cluster or c.b.layers)
            self.frugal = max(VIA_FRUGAL_FAILS_MIN, int(VIA_FRUGAL_FAILS * n_sig))
            if not n_sig:
                # nothing but pads for the pours pass (a board that is routed already, run again after pcb_pour):
                # there is no search a dearer via could change, and every trial costs KiCad round trips
                raise _NotEasy("no pad-to-pad connection to route")
            if self.plane_layers():
                # a board with plane layers: its pads reach power through vias and its signal layers are the
                # dense ones - not the kind of board a human keeps on one layer; no trial (it costs a detail stage)
                raise _NotEasy("the board has plane layers")
        total = self.total
        state = ctx.state
        kept = getattr(self.x, "kept", None)
        if kept:            # on from a routed board: a supply pad still without its via chooses first, then the copper there was stands as far
            #                 as it may, and the stages after that lay what is open
            self.stage("power", lambda b: _module("power").run(ctx, b), total.sub(STAGE_SHARE["power"]), "legal")
            self.stage("kept", lambda b: _module("kept").lay(ctx, kept, b), total.sub(STAGE_SHARE["power"]), "legal")
        for name in ("fanout", "global") if kept else ("power", "fanout", "global"):
            mod = _module(name)
            self.stage(name, lambda b, m=mod: m.run(ctx, b), total.sub(STAGE_SHARE[name]), "legal")
        mod = _module("detail")
        if self.frugal is not None:
            rep = self.stage("detail", lambda b: mod.run(ctx, b, max_failed=self.frugal),
                             total.sub(STAGE_SHARE["detail"]), "score")
            hard = (rep.data or {}).get("hard_failed")
            if hard is None:
                raise _NotEasy("the detail stage did not report (it failed, or it is not the window search)")
            if (rep.data or {}).get("aborted") or (rep.data or {}).get("undone") or hard > self.frugal:
                raise _NotEasy(f"{hard} connection(s) found no way at the frugal via cost")
        else:
            self.stage("detail", lambda b: mod.run(ctx, b), total.sub(STAGE_SHARE["detail"]), "score")
        # what the search left open: supply pads their pour doesn't reach, then the repair ladder. Neither is capped at a fixed share: they get
        # what the search budget still holds, minus what polish and the judge's re-routes are promised
        reserve = STAGE_SHARE["polish"] + STAGE_SHARE["judge"]

        def rest(cap: float = 1.0) -> Budget:
            room = max(0, total.left() - int(reserve * total.total))
            return Budget(min(room, int(cap * total.total)), parent=total)

        def left() -> list[int]:
            # not a supply pad with a via of its own down to its plane: a track to the next such pad joins nothing that isn't
            has_via = {k.split("@")[0] for k in (ctx.history.get("power") or {}).get("dogbones") or ()}
            return [i for i in self._failed_ids() if not _is_open_conn(ctx, i) or ctx.state.conn(i).a.pad not in has_via]

        def joins():
            pads = [i for i in left() if _is_open_conn(ctx, i)]
            if pads and rest().total > 0:
                self.stage("joins", lambda b: self.join_pads(ctx, pads, b), rest(), "score")

        def ladder():
            ids, b = left(), rest(STAGE_SHARE["repair"])
            if ids and b.total > 0:
                self.stage("repair", lambda b: _module("repair").run(ctx, b, only=ids), b, "score")

        def together():
            # a floor of its own: what is open now is open because the stages before found no way within theirs
            if sum(1 for i in self._failed_ids() if not _is_open_conn(ctx, i)) >= (1 if kept else CONTEST_MIN):
                self.stage("together", lambda b: _module("together").run(ctx, b, CONTEST_SHARE * total.total),
                           Budget(int(TOGETHER_SHARE * total.total), parent=total), "score")

        for step in (together, joins, ladder):
            step()
        self.retree()
        self.plane_ladder()
        if state.pieces():
            mod = _module("polish")
            # clean-up edits (an odd-angle or stubby pad entry replaced by a 45-degree one) may cost a little
            # length: Score has no term for them. The allowance (x.polish_slack_mm) is
            # POLISH_SLACK of the routed length, and the stage's gate allows exactly that much
            self.x.polish_slack_mm = round(max(POLISH_SLACK_MIN, POLISH_SLACK * state.score().length_mm), 3)
            # only on a board the search finished (no pad-to-pad connection open), and no floor: where
            # connections are still open a routed one cannot be re-laid without moving its neighbours
            # (measured: 2 - 3 vias for 5 - 10 s on each of the four largest boards)
            vb = total.sub(REVIA_SHARE)
            if vb.total >= 200_000 and not any(not _is_open_conn(ctx, i) for i in self._failed_ids()):
                self.stage("vias", lambda b: mod.revia(ctx, b), vb, "score")
            # (also with something open: what a shorter way frees may be what that needs)
            rep = self.stage("shorter", lambda b: _module("room").shorter(ctx, b), total.sub(ROOM_SHARE, floor=int(ROOM_SHARE * total.total)), "legal")
            if (rep.data or {}).get("laid_again") and any(not _is_open_conn(ctx, i) for i in self._failed_ids()):
                ladder()
            if not any(not _is_open_conn(ctx, i) for i in self._failed_ids()):
                self.stage("room", lambda b: _module("room").run(ctx, b), total.sub(ROOM_SHARE, floor=int(ROOM_SHARE * total.total)), "tidy")
            # (a floor: the rescue rungs before it may have used the budget up, and an unpolished board is not
            # what "out of budget" should mean)
            self.stage("polish", lambda b: mod.run(ctx, b),
                       total.sub(STAGE_SHARE["polish"], floor=int(STAGE_SHARE["polish"] * total.total)), "tidy")
            self.x.polish_slack_mm = None
        self.enforce_max_length()
        # what the search pass cost: the judge's estimate for "can a re-route be finished?"
        work = sum(p["work"] for p in self.passes if p["pass"] in ("detail", "joins", "repair"))
        ctx.history["search"] = {"work": work, "conns": sum(1 for c in ctx.conns if state.status(c.idx) == "routed")}
        # ── S7: KiCad is the judge ────────────────────────────────────────
        self.drop_idle_escapes()
        self.plan_audit()
        judge = _module("judge")
        if state.pieces() or self._pour_work():
            ctx.progress = self._progress_for("judge")
            t0 = time.time()
            # the judge's re-routes. A floor: only what is used is spent
            jb = total.sub(STAGE_SHARE["judge"], floor=max(int(JUDGE_FLOOR_S * WORK_PER_SECOND),
                                                           int(max(STAGE_SHARE["judge"], JUDGE_FLOOR) * total.total)))
            rep = judge.run(ctx, jb, self.pr, self.scratch, self.baseline_raw, self.reroute,
                            connect=self.pour_connect)
            ctx.reports.append(rep)
            self.passes.append({"pass": "judge", "connections": len(ctx.conns), "routed": rep.routed,
                                "seconds": round(time.time() - t0, 2), "work": rep.work})
            self.judged = True
            if self._pour_nets():
                ctx.progress = self._progress_for("pours")
                t0 = time.time()
                pb = total.sub(POURS_SHARE, floor=int(POURS_SHARE * total.total))
                rb = total.sub(POUR_RIP_SHARE, floor=int(POUR_RIP_SHARE * total.total))
                rep = judge.pours_pass(ctx, self.pr, self.scratch, pb, connect=self.pour_connect,
                                       reroute=self.reroute, rip=self.pour_rip,
                                       rip_budget=rb)
                ctx.reports.append(rep)
                self.passes.append({"pass": "pours", "connections": rep.routed + rep.failed, "routed": rep.routed,
                                    "seconds": round(time.time() - t0, 2), "work": rep.work})
            self.tune(judge)
            judge.cleanup(ctx)
            if self.plan_audit():
                # the judge's own re-routes put copper into a forbidden area and it is on the scratch board
                # already: that board is not a result. Nothing is committed (the caller then writes nothing)
                self.judged = False
                self.plan_violated = True
        return self.result()

    # ── plan max_length: a longer net is reported as failed, not written ──
    def enforce_max_length(self) -> int:
        """``nets[..].max_length`` is the plan's contract ("a longer result is reported as failed, not written"):
        a net that came out longer — measured as KiCad measures it — loses the connection with the largest
        detour over its estimate until it fits, and that connection is reported as failed with the excess in mm.
        A KiCad ``length (max ..)`` rule is NOT enforced this way: its net stays routed and the constraints
        block reports the excess (an open connection is worse than a long one unless the plan asked for it).
        Returns how many connections were taken out."""
        cmod = _module("constraints")
        cons = getattr(self.x, "cons", None)
        if cons is None or getattr(cons, "mode", None) not in ("auto", "plan"):
            return 0
        ctx, st = self.ctx, self.ctx.state
        cut = 0
        for net in sorted(n for n, nc in self.cfg.nets.items() if getattr(nc, "max_length", None) is not None):
            mx = float(self.cfg.nets[net].max_length)
            for _ in range(64):
                L = cmod.net_length(ctx, net).total
                if L <= mx + 1e-6:
                    break
                cand = []
                for c in ctx.conns:
                    if c.net != net or st.status(c.idx) != "routed":
                        continue
                    ps = [p for p in st.pieces(conn=c.idx) if not p.protected]
                    if ps:
                        cand.append((-(sum(p.length for p in ps) - float(c.est or 0.0)), c.idx, c))
                if not cand:
                    break
                c = sorted(cand, key=lambda e: e[:2])[0][2]
                st.rip_conn(c.idx)
                over = round(L - mx, 3)
                st.set_status(c.idx, "failed", {
                    "reason": f"the shortest route found makes the net {round(L, 3)} mm long, {over} mm over "
                              f"max_length={mx:g} (not written)", "code": "max_length", "where": [c.a.x, c.a.y],
                    "blocked_by": [], "blockers": [], "static_share": 1.0, "tried": [], "probe": {"enclosed": "none"},
                    "frontier": [], "width": c.width, "over_mm": over})
                self.failed_seen[(c.net, c.a.pad, c.b.pad)] = {
                    "conn": c.idx, "net": c.net, "from": c.a.pad, "to": c.b.pad, "code": "max_length",
                    "reason": f"the shortest route found makes the net {round(L, 3)} mm long, {over} mm over "
                              f"max_length={mx:g} (not written)", "where": [c.a.x, c.a.y], "blocked_by": [],
                    "static_share": 1.0, "tried": [], "probe": {"enclosed": "none"}}
                cut += 1
        if cut:
            self.notes.append(f"{cut} connection(s) taken out again: their net was longer than the plan's max_length "
                              "(reported as failed with the excess)")
        return cut

    # ── length tuning: the last judged pass ───────────────────────────────
    def tune(self, judge) -> None:
        """Meanders for the short members of the tuned length groups (design §14.6 / §14.7), after the judge and
        the pours pass so that the board KiCad accepted is the fixed point to fall back to. Runs only when the
        constraints name a group that may get copper: a board without one is not touched and KiCad is not asked
        again."""
        tmod = _module("tune")
        cons = getattr(self.x, "cons", None)
        if cons is None:
            return
        if not (cons.tuned() or cons.skew_pairs()):
            return
        ctx, total = self.ctx, self.total
        ctx.progress = self._progress_for("tune")
        t0 = time.time()
        tb = total.sub(TUNE_SHARE, floor=int(TUNE_SHARE * total.total))
        try:
            rep = judge.tune_pass(ctx, self.pr, self.scratch, tb, tune=tmod)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001 — the judged board from before the pass is still the result
            if STRICT:
                raise
            self.warnings.append(f"length tuning failed ({type(e).__name__}: {e}); the board is as routed, the "
                                 "constraints block says what is missing")
            self.tune_failed = True
            return
        ctx.reports.append(rep)
        self.passes.append({"pass": "tune", "connections": rep.routed + rep.failed, "routed": rep.routed,
                            "seconds": round(time.time() - t0, 2), "work": rep.work})

    # ── last rung of the search: across a plane layer ────────────────────
    def plane_layers(self) -> list[int]:
        """Inner layers a pour covers (>= 40 % of the board) that the plan's ``layers`` leave out."""
        b = self.ctx.board
        try:
            planes = planmod.plane_layers(b)
        except Exception:  # noqa: BLE001
            return []
        return [l for l in planes if 0 < l < b.L - 1]

    def _within(self, net: str, layers: list) -> list:
        """Those of the layers that the conditions leave this net."""
        low, high = (self.cfg.limits.get(net) or {}).get("layer") or (None, None)
        return [l for l in layers if (low or 1) <= l + 1 <= (high or self.ctx.board.L)]

    def plane_ladder(self) -> None:
        """What is still open gets the ladder once more with the plane layers open to every unpoured net at ``PLANE_COST`` (a human does the
        same on a 4-layer board: the planes are crossed where the outer layers are full, and nowhere else); a victim of a rip that had no
        other way has one there too. Whether a plane survives the cut is KiCad's verdict after the refill. ``plan.global.plane_rescue = false``
        turns it off."""
        ctx, st = self.ctx, self.ctx.state
        total = self.total
        repair = _module("repair")
        if not self.x.plane_rescue:
            return
        planes = self.plane_layers()
        left = [i for i in self._failed_ids() if not _is_open_conn(ctx, i)
                and not ctx.board.nets[st.conn(i).net].has_pour]
        if not left or not planes:
            return
        saved = []
        for name in sorted(self.cfg.nets):
            nc = self.cfg.nets[name]
            net = ctx.board.nets.get(name)
            if net is None or net.has_pour:
                continue
            extra = [l for l in self._within(name, planes) if l not in (nc.layers_ok or ())]
            if not extra:
                continue
            saved.append((nc, nc.layers_ok, nc.layer_cost))
            nc.layers_ok = tuple(sorted(set(nc.layers_ok or range(ctx.board.L)) | set(extra)))
            nc.layer_cost = dict(nc.layer_cost or {})
            for l in extra:
                nc.layer_cost[l] = max(nc.layer_cost.get(l, 1.0), PLANE_COST)
        try:
            b2 = Budget(int(PLANE_LADDER_SHARE * total.total), parent=total)
            self.stage("planes-ladder", lambda bb: repair.run(ctx, bb, only=left), b2, "score")
        finally:
            for nc, ok0, lc0 in saved:
                nc.layers_ok, nc.layer_cost = ok0, lc0

    # ── a net whose tree hangs on a pad nobody can reach ──────────────────
    def retree(self) -> None:
        """S0 fixes which pad pairs a net's connections join. When a pad cannot be reached (boxed in at a fine-pitch
        row), every connection that ends on it fails — although the net's other pads could be joined to each
        other, leaving one open connection instead of several (KiCad counts groups, not pairs). For each pad
        that ends two or more failed connections of a net: one of them stays as it is (it stands for the pad),
        the others are re-aimed at one another's far ends and searched again (window search, box corridor,
        planes open where the board has them). A re-aimed connection that still finds no way gets its pads back."""
        ctx, st = self.ctx, self.ctx.state
        detail = _module("detail")
        groups: dict = {}
        for c in sorted(ctx.conns, key=lambda c: (c.rank, c.idx)):
            if st.status(c.idx) == "routed" or _is_open_conn(ctx, c.idx) or not c.a.pad or not c.b.pad:
                continue
            groups.setdefault(c.net, []).append(c)
        jobs = []
        for net in sorted(groups):
            cs = groups[net]
            if len(cs) < 2:
                continue
            count: dict = {}
            for c in cs:
                for t in (c.a, c.b):
                    count[t.pad] = count.get(t.pad, 0) + 1
            taken = set()
            for hub in sorted((p for p, n in count.items() if n >= 2), key=lambda p: (-count[p], p)):
                grp = [c for c in cs if c.idx not in taken and hub in (c.a.pad, c.b.pad)]
                if len(grp) < 2:
                    continue
                grp.sort(key=lambda c: (c.est, c.idx))          # the shortest one keeps the pad
                taken.update(c.idx for c in grp)
                jobs.append((hub, grp))
        if not jobs:
            return
        planes = self.plane_layers() if self.x.plane_rescue else []
        total = self.total

        def run(budget):
            rep = StageReport(name="retree")
            done = []
            for hub, grp in jobs:
                def far(c):
                    return c.b if c.a.pad == hub else c.a
                tree = [far(grp[0])]
                for c in grp[1:]:
                    if budget.spent_out():
                        break
                    t = far(c)
                    cand = [u for u in tree if u.pad != t.pad]
                    if not cand:
                        continue
                    u = min(cand, key=lambda u: (abs(u.x - t.x) + abs(u.y - t.y), u.pad))
                    a0, b0, est0 = c.a, c.b, c.est
                    cor0 = ctx.corridors.pop(c.idx, None) if ctx.corridors else None
                    fail0 = st.fail(c.idx)
                    dx, dy = abs(u.x - t.x), abs(u.y - t.y)
                    c.a, c.b, c.est = t, u, max(dx, dy) + 0.41421356 * min(dx, dy)
                    nc = self.cfg.net(c.net)
                    ok0, lc0 = nc.layers_ok, nc.layer_cost
                    extra = [] if ctx.board.nets[c.net].has_pour else [l for l in self._within(c.net, planes) if l not in (ok0 or ())]
                    if extra:
                        nc.layers_ok = tuple(sorted(set(ok0 or range(ctx.board.L)) | set(extra)))
                        nc.layer_cost = dict(lc0 or {})
                        for l in extra:
                            nc.layer_cost[l] = max(nc.layer_cost.get(l, 1.0), PLANE_COST)
                    try:
                        r = detail.route_conn(ctx, c, budget, extra_vias=2 if extra else 0)
                    finally:
                        nc.layers_ok, nc.layer_cost = ok0, lc0
                    if r.get("ok"):
                        rep.routed += 1
                        tree.append(t)
                        done.append((c.net, t.pad, u.pad, hub))
                    else:
                        rep.failed += 1
                        c.a, c.b, c.est = a0, b0, est0
                        if cor0 is not None:
                            ctx.corridors[c.idx] = cor0
                        st.set_status(c.idx, "failed", fail0 or r.get("fail"))
            if done:
                pads = sorted({h for _n, _a, _b, h in done})
                rep.notes.append(f"{len(done)} connection(s) re-aimed past a pad that could not be reached "
                                 f"({', '.join(pads[:8])}{' ...' if len(pads) > 8 else ''}): the rest of each net is "
                                 "joined, the pad itself stays open and is reported")
            rep.data = {"retree": [list(d) for d in done]}
            return rep
        self.stage("retree", run, Budget(int(RETREE_SHARE * total.total), parent=total), "score")

    def join_pads(self, ctx, ids, budget: Budget, done=None) -> StageReport:
        """Pads of a poured net that the pour doesn't reach, nearest first: the shortest way from any copper on the pad's side (its pads, tracks,
        the inside of its pour island) to any copper of the rest of the net: a via where two islands of the net overlap on different layers, a
        short track between two islands, a tee onto a track. The net's own plane is open to it. ``done(conn, own planes)`` after each one laid."""
        detail, board, st = _module("detail"), ctx.board, ctx.state
        rep = StageReport(name="joins", data={"failed": {}})
        for c in sorted((st.conn(i) for i in ids), key=lambda c: (c.est, c.idx)):
            if budget.spent_out():
                break
            if st.connected(c.idx):
                st.set_status(c.idx, "routed")
                continue
            spec = way.bridge_spec(board, st, c)
            if spec is None:
                continue
            nc = self.cfg.net(c.net)
            ok0 = nc.layers_ok
            own = [l for l in board.nets[c.net].pour_layers if l not in (ok0 or ()) and 0 < l < board.L - 1]
            if own:
                nc.layers_ok = tuple(sorted(set(ok0 or range(board.L)) | set(own)))
            try:
                for fine in (1.0, 0.5):         # ... once more on a lattice twice as fine
                    r = detail.route_conn(ctx, c, budget, extra_vias=2, bridge=spec, pitch_scale=fine)
                    if r["ok"] or budget.spent_out():
                        break
            finally:
                nc.layers_ok = ok0
            if r["ok"]:
                rep.routed += 1
                if done:
                    done(c, own)
            else:
                rep.failed += 1
                rep.data["failed"][c.idx] = (spec, r["fail"])
                st.set_status(c.idx, "failed", r["fail"])
        rep.score = st.score()
        return rep

    def pour_connect(self, b2, budget: Budget, pads=None) -> tuple[list[int], list[dict]]:
        """``join_pads`` on the refilled board ``b2``, whose static copper already holds this run's tracks. What it lays is added to the run's
        state as ``conn == -1`` pieces. -> (piece ids, failed dicts)"""
        pieces = _module("pieces")
        ctx, cfg = self.ctx, self.cfg
        conns2 = pour_connections(b2, cfg, self.targets)
        if pads is not None:                # only the clusters of these pads (the judge: pads on a cut-off pour island)
            conns2 = [c for c in conns2
                      if any(p.name in pads for p in b2.clusters[c.net].get(c.a.cluster, {}).get("pads", ()))]
        if not conns2:
            return [], []
        o2 = self._pour_oracle(b2)
        ctx2 = Ctx(board=b2, cfg=cfg, x=ctx.x, others=SupplyVias(), oracle=o2, state=None, conns=conns2, corridors={}, tiles=None,
                   history={}, reports=[], progress=None)
        st2 = ctx2.state = pieces.RouteState(o2, conns2)

        def off_plane(c, own):
            """What was laid on the plane to reach the other pad is taken out again when the via alone holds the connection."""
            self.bridged += 1
            on_plane = [p for p in st2.pieces(conn=c.idx) if p.kind == "seg" and p.layer in own]
            if on_plane:
                tok = st2.begin()
                for p in on_plane:
                    st2.remove(p.id)
                # ... and a via that only led back up from the plane goes with them
                ends = [(x, y) for p in st2.pieces(conn=c.idx) if p.kind == "seg" for x, y in ((p.x1, p.y1), (p.x2, p.y2))] + [(c.a.x, c.a.y)]
                for v in [p for p in st2.pieces(conn=c.idx) if p.kind == "via"]:
                    if not any(abs(v.x1 - x) < 1e-6 and abs(v.y1 - y) < 1e-6 for x, y in ends):
                        st2.remove(v.id)
                if st2.connected(c.idx):
                    st2.commit(tok)
                else:
                    st2.rollback(tok)
        rep = self.join_pads(ctx2, [c.idx for c in conns2], budget, off_plane)
        added, failed = [], []
        for c in conns2:
            if st2.status(c.idx) != "routed":
                e = {"net": c.net, "from": c.a.pad or "point", "to": "pour", "_a": (c.a.x, c.a.y), "_b": None,
                     "where": [round(c.a.x, 2), round(c.a.y, 2)], "reason": "time budget used up before this connection was tried"}
                failed.append(e)
                if c.idx in rep.data["failed"]:
                    _bridge_diag(ctx, failed, c, *rep.data["failed"][c.idx])
        o = ctx.oracle
        for c in conns2:
            if st2.status(c.idx) != "routed":
                continue
            ps = st2.pieces(conn=c.idx)
            clr = cfg.nets[c.net].clearance if c.net in cfg.nets else None
            bad = None
            for p in ps:
                bad = (o.via_ok(p.x1, p.y1, p.w, p.drill, p.net, clearance=clr) if p.kind == "via"
                       else o.seg_ok(p.layer, p.x1, p.y1, p.x2, p.y2, p.w, p.net, clearance=clr))
                if bad:
                    break
            if bad:     # the fresh model and the run's own disagree (should not happen): never write it
                failed.append({"net": c.net, "from": c.a.pad or "point", "to": "pour", "_a": (c.a.x, c.a.y), "_b": None,
                               "where": [round(bad.at[0], 2), round(bad.at[1], 2)],
                               "reason": f"pad-to-pour stub rejected by the exact check ({bad.rule} to "
                                         f"{bad.tag or bad.net or 'copper'}) — dropped rather than written"})
                continue
            for p in ps:
                n = ctx.state.add(net=p.net, conn=-1, kind=p.kind, layer=p.layer, x1=p.x1, y1=p.y1, x2=p.x2, y2=p.y2,
                                  w=p.w, drill=p.drill, stage="joins")
                added.append(n.id)
        return added, failed

    def _pour_oracle(self, b2):
        """The exact checker for a refilled board ``b2``, with the plan's clearances and what the judge closed for
        good (hardened spoke corridors)."""
        from ..core.oracle import Oracle
        ctx, cfg = self.ctx, self.cfg
        o2 = Oracle(b2, overrides=self.overrides)
        for name in sorted(cfg.nets):
            if name in b2.nets and cfg.nets[name].clearance > b2.nets[name].clearance + 1e-9:
                o2.set_clearance(name, cfg.nets[name].clearance)
        o2.set_plan(cfg)
        seen = set()
        for lay in range(ctx.board.L):
            for sh in ctx.oracle.near(lay, ctx.board.bbox, 0.0):
                if getattr(sh, "cls", None) == "soft" and id(sh) not in seen and isinstance(sh.tag, tuple):
                    seen.add(id(sh))
                    owner = ctx.board.net_by_id.get(sh.net)
                    if owner is not None and owner.name in b2.nets:
                        for l2 in sh.layers:
                            o2.harden(o2.add_soft(sh.tag[0], owner.name, l2, sh))
        return o2

    def pour_rip(self, b2, ex2: dict, budget: Budget):
        """Generator for the judge's last pours step (``judge._rip_phase``): bridges that need routed connections
        moved. The refilled board is modelled a second time with this run's routed connections of unpoured nets
        as movable copper (everything else static, the fill islands as KiCad left them); for each pour pad still
        cut off the bridge search runs "soft" there and names the connections its cheapest bridge crosses. Those
        are ripped in the run's state, the bridge is laid, the connections are re-routed round it — and the
        proposal is yielded for KiCad's verdict ({added, victims, net, pad}). A proposal that cannot be completed
        (a victim finds no other way, the bridge fails the exact check) is undone here and never yielded; the
        judge undoes a yielded one it does not keep."""
        from ..guided import model
        from pathlib import Path
        pieces, detail = _module("pieces"), _module("detail")
        ctx, cfg, st = self.ctx, self.cfg, self.ctx.state
        layer_of = {n: i for i, n in enumerate(b2.layers)}

        def lay(v):
            return v if isinstance(v, int) else layer_of.get(v, -1)

        def k4(v):
            return round(v, 4)
        movable = {}
        # ... and the stubs earlier pours rounds laid (a group of joined pieces = one victim; it is not re-routed
        # here: the judge's follow-up pours round connects that pad again, round the bridge)
        from . import judge as judgemod
        stubs = set((ctx.history.get("judge") or {}).get("pour_pieces") or ())
        group_of, groups = {}, {}
        by_id = {pc.id: pc for pc in st.pieces()}
        for pid in sorted(stubs):
            pc = by_id.get(pid)
            if pc is None or pc.conn >= 0 or pc.protected or pid in group_of:
                continue
            grp = [g for g in judgemod._group(st, pc, by_id) if g.conn < 0 and not g.protected]
            gid = -(1000 + min(g.id for g in grp))
            groups[gid] = sorted(g.id for g in grp)
            for g in grp:
                group_of[g.id] = gid
        for pc in st.pieces():
            net = ctx.board.nets.get(pc.net)
            if pc.id in group_of:
                pass
            elif pc.conn < 0 or pc.protected or net is None or net.has_pour:
                continue
            if pc.kind == "via":
                movable[("v", pc.net, k4(pc.x1), k4(pc.y1))] = pc
            else:
                movable[("s", pc.net, pc.layer, k4(pc.x1), k4(pc.y1), k4(pc.x2), k4(pc.y2))] = pc
                movable[("s", pc.net, pc.layer, k4(pc.x2), k4(pc.y2), k4(pc.x1), k4(pc.y1))] = pc
        if not movable:
            return
        ex3 = dict(ex2)
        taken = {}
        tracks = []
        for t in ex2.get("tracks") or []:
            pc = movable.get(("s", t[0], lay(t[1]), k4(t[2]), k4(t[3]), k4(t[4]), k4(t[5])))
            if pc is None:
                tracks.append(t)
            else:
                taken[pc.id] = pc
        vias = []
        for v in ex2.get("vias") or []:
            pc = movable.get(("v", v[0], k4(v[1]), k4(v[2])))
            if pc is None:
                vias.append(v)
            else:
                taken[pc.id] = pc
        if not taken:
            return
        ex3["tracks"], ex3["vias"] = tracks, vias
        dru = model.dru_minimums(Path(self.pr.dir) / f"{self.pr.name}.kicad_dru") if getattr(self.pr, "dir", None) else {}
        b3 = model.Board(ex3, dru)
        conns3 = pour_connections(b3, cfg, self.targets)
        if not conns3:
            return
        o3 = self._pour_oracle(b3)
        ctx3 = Ctx(board=b3, cfg=cfg, x=ctx.x, others=SupplyVias(), oracle=o3, state=None, conns=conns3, corridors={}, tiles=None,
                   history={}, reports=[], progress=None)
        st3 = ctx3.state = pieces.RouteState(o3, conns3)
        owner = {}                      # piece id in the second model -> connection idx in the run's state
        for pid in sorted(taken):
            pc = taken[pid]
            n = st3.add(net=pc.net, conn=-1, kind=pc.kind, layer=pc.layer, x1=pc.x1, y1=pc.y1, x2=pc.x2, y2=pc.y2,
                        w=pc.w, drill=pc.drill, stage="joins")
            owner[n.id] = group_of.get(pc.id, pc.conn)

        o = ctx.oracle
        by_idx = {cn.idx: cn for cn in ctx.conns}
        for c in conns3:
            if st3.connected(c.idx):
                continue
            spec = way.bridge_spec(b3, st3, c)
            if spec is None:
                continue
            nc = cfg.net(c.net)
            own = [l for l in b3.nets[c.net].pour_layers if l not in (nc.layers_ok or ()) and 0 < l < b3.L - 1]
            fixed = set()               # connections that could not be moved / whose move KiCad refused: not again
            for _alt in range(POUR_RIP_ALTS):
                if budget.spent_out():
                    return

                def price(pc):
                    k = owner.get(pc.id)
                    return None if (k is None or k in fixed) else POUR_RIP_PRICE
                ok0 = nc.layers_ok
                if own:
                    nc.layers_ok = tuple(sorted(set(ok0 or range(b3.L)) | set(own)))
                tok3 = st3.begin()
                try:
                    victims = []
                    try:
                        r = detail.route_conn(ctx3, c, budget, extra_vias=2, bridge=spec, soft_cost=price)
                        if r.get("plan"):
                            crossed = r.get("crossed_pieces") or {}
                            if any(pid not in owner for pid in crossed):
                                break
                            victims = sorted({owner[pid] for pid in crossed})
                            if not victims:
                                break
                            if len(victims) > POUR_RIP_VICTIMS:
                                # too many in the way of the cheapest bridge: the costliest to cross first is fixed
                                fixed.add(victims[-1])
                                continue
                            for pid in sorted(owner):
                                if owner[pid] in victims and st3.piece(pid) is not None:
                                    st3.remove(pid)
                            r = detail.route_conn(ctx3, c, budget, extra_vias=2, bridge=spec)
                        if not r.get("ok"):
                            break
                    except ToolError:
                        raise
                    except Exception:  # noqa: BLE001 — a proposal that cannot be built is no proposal
                        if STRICT:
                            raise
                        break
                    finally:
                        nc.layers_ok = ok0
                    new = [p for p in st3.pieces(conn=c.idx) if not (p.kind == "seg" and p.layer in own)]
                    if not new:
                        break
                    snap = st.snapshot()
                    routed0 = [cn.idx for cn in ctx.conns if st.status(cn.idx) == "routed"]
                    gone = [v for v in victims if v < 0]          # stub groups: removed, re-connected by the judge
                    victims = [v for v in victims if v >= 0]
                    for v in victims:
                        st.rip_conn(v)
                    for gid in gone:
                        for pid in groups.get(gid, ()):
                            if st.piece(pid) is not None:
                                st.remove(pid)
                    clr = cfg.nets[c.net].clearance if c.net in cfg.nets else None
                    added = []
                    bad = None
                    for p in new:
                        bad = (o.via_ok(p.x1, p.y1, p.w, p.drill, p.net, clearance=clr) if p.kind == "via"
                               else o.seg_ok(p.layer, p.x1, p.y1, p.x2, p.y2, p.w, p.net, clearance=clr))
                        if bad:
                            break
                        n = st.add(net=p.net, conn=-1, kind=p.kind, layer=p.layer, x1=p.x1, y1=p.y1, x2=p.x2, y2=p.y2,
                                   w=p.w, drill=p.drill, stage="joins")
                        added.append(n.id)
                    if bad:
                        st.restore(snap)
                        break
                    stuck = []
                    if victims:
                        # the exact window search first (wide, two extra vias), then whatever the run re-routes with
                        for v in victims:
                            cn = by_idx.get(v)
                            if cn is None or budget.spent_out():
                                continue
                            try:
                                detail.route_conn(ctx, cn, budget, widen=2, extra_vias=2)
                            except ToolError:
                                raise
                            except Exception:  # noqa: BLE001
                                if STRICT:
                                    raise
                        self.reroute([v for v in victims if st.status(v) != "routed"], budget)
                        stuck = [v for v in victims if st.status(v) != "routed"]
                        vnets = sorted({by_idx[v].net for v in victims if v in by_idx})
                        if not stuck and any(st.dangling(n, True) for n in vnets):
                            stuck = list(victims)
                        if not stuck and any(st.status(i) != "routed" for i in routed0):
                            stuck = list(victims)   # the re-route pushed another connection out and lost it
                    if stuck:
                        st.restore(snap)
                        fixed.update(stuck)
                        continue
                    self.pour_rips += 1
                    yield {"added": added, "victims": victims + gone, "net": c.net, "pad": c.a.pad}
                    if added and st.piece(added[0]) is not None:
                        return                      # kept: the board has changed, the judge starts a new pass
                    fixed.update(victims + gone)    # KiCad refused it (the judge restored the state)
                    if not victims and not gone:
                        break
                finally:
                    st3.rollback(tok3)

    def _pour_nets(self) -> bool:
        """Is there a poured net this run routes? (whether the refill reaches its pads is only known after it)"""
        b = self.ctx.board
        return any(net.has_pour and n in self.targets and len(net.pads) > 1 for n, net in b.nets.items())

    def _pour_work(self) -> bool:
        b = self.ctx.board
        return any(net.has_pour and n in self.targets and len(b.clusters.get(n, {})) > 1 for n, net in b.nets.items())

    # ── the result dict ───────────────────────────────────────────────────
    def result(self) -> dict:
        ctx, cfg, state = self.ctx, self.cfg, self.ctx.state
        j = ctx.history.get("judge") or {}
        last = j.get("last") or {}
        unc = last.get("unconnected") if self.judged else None
        if not isinstance(unc, dict):
            unc = None
        total = targeted(self.targets, self.ex.get("unconnected_by_net"))
        if unc is not None:
            left = targeted(self.targets, unc)          # KiCad's ratsnest after the refill: the count that matters
        else:
            left = total - sum(1 for c in ctx.conns if state.status(c.idx) == "routed")      # proposed, not judged
        left = max(0, min(total, left))
        failed = self._failed(unc)
        pieces = state.pieces()
        add_t = sum(1 for p in pieces if p.kind == "seg")
        add_v = sum(1 for p in pieces if p.kind == "via")
        add_len = sum(p.length for p in pieces)
        touched = sorted({p.net for p in pieces})
        st = last.get("stats") or {}
        net_stats = st.get("net_stats") if isinstance(st, dict) else None
        out = {
            "routed": total - left, "total": total,
            "percent": round(100.0 * (total - left) / total, 1) if total else 100.0,
            "failed": failed, "skipped": self._skipped(),
            "nets": {n: net_stats[n][:2] for n in touched if n in net_stats} if isinstance(net_stats, dict) else {},
            "added": {"tracks": add_t, "vias": add_v, "length_mm": round(add_len, 1)},
            "drc": None, "passes": self.passes, "plan_used": cfg.used,
            "warnings": list(self.warnings), "engine": "v2",
            "stages": [{"name": r.name, "routed": r.routed, "failed": r.failed, "score": dataclasses.asdict(r.score),
                        "work": r.work, "notes": list(r.notes)} for r in ctx.reports],
            "auto": getattr(ctx.x, "auto", None) or {},
            "_board": ctx.board, "_cfg": cfg, "_scratch": self.scratch, "_judged": self.judged,
            "_unconnected": unc, "_stats": st if isinstance(st, dict) else {}, "_targets": set(self.targets),
            "_commit": commit_list(ctx), "_ctx": ctx, "_touched": touched,
        }
        if self.judged:
            new = last.get("new") or []
            raw = last.get("raw") or []
            # new_errors is KiCad's truth (copper + constraint errors); constraint_errors says how many of them are
            # length / skew / pair markers, which the judge reports per group and never repairs by ripping (§14.6)
            cn = int(last.get("cons_new") or 0)
            out["drc"] = {"errors": sum(1 for v in raw if isinstance(v, dict) and v.get("severity") == "error"),
                          "new_errors": len(new) + cn, "new_top": [_brief(m) for m in new[:5]]}
            if cn:
                out["drc"]["constraint_errors"] = cn
            data = ctx.reports[-1].data or {}
            if data.get("removed_after_drc"):
                out["removed_after_drc"] = data["removed_after_drc"]
            if data.get("repairs"):
                out["repairs"] = [{"gave_room_to": r.replace("gave room to the ", "")} for r in data["repairs"]]
            out["judge"] = {"rounds": data.get("rounds") or [], "commits": data.get("commits", 0)}
            if data.get("spoke_blame"):
                out["judge"]["spoke_blame"] = data["spoke_blame"]
            if data.get("thermal_copper"):
                out["judge"]["thermal_copper"] = data["thermal_copper"]
        else:
            why = ("the routed board would have copper inside a forbidden area of the plan"
                   if getattr(self, "plan_violated", False) else "there was nothing to commit")
            out["not_committed"] = f"{why}: no copper was committed or checked by KiCad (plan-only result)"
        if self.bridged:
            self.notes.append(f"{self.bridged} bridge(s) tried by KiCad between cut-off pour copper and the rest "
                              "of its net (stitch via / short track between pour islands)")
        notes = sorted({n for r in ctx.reports for n in r.notes} | set(self.notes))
        if notes:
            out["notes"] = notes[:20]
        self._constraint_report(out, last if self.judged else None)
        return out

    def _constraint_report(self, out: dict, last: dict | None) -> None:
        """out['constraints']: every length group, pair, keep-short net and width rule measured on the copper of
        this result, with KiCad's own verdict when the board was judged (design §14.10). Absent on a board
        without constraints."""
        cmod = _module("constraints")
        cons = getattr(self.ctx.x, "cons", None)
        if cons is None or not cons.any():
            return
        try:
            rep = cmod.measure(self.ctx, kicad=last)
        except Exception as e:  # noqa: BLE001
            if STRICT:
                raise
            out["warnings"].append(f"electrical constraints could not be measured ({type(e).__name__}: {e})")
            return
        if rep:
            out["constraints"] = rep

    def _skipped(self) -> list[dict]:
        rep = self.ctx.reports[0] if self.ctx.reports else None
        sk = (rep.data or {}).get("skipped") if rep is not None else None
        if isinstance(sk, list):            # classify's own list (it may route a net the plan would skip)
            return [dict(e) for e in sk if e.get("reason") != "not selected"]
        return skipped_nets(self.ctx.board, self.cfg)

    def _failed(self, unc) -> list[dict]:
        """failed[]: every connection that is not routed, with a reason (no silent loss)."""
        from . import judge as judgemod
        ctx, state = self.ctx, self.ctx.state
        diag = _module("diag")
        out = {}
        still = (ctx.history.get("judge") or {}).get("open_pads") if unc is not None else None
        pour_seen = set()
        for c in sorted(ctx.conns, key=lambda c: c.idx):
            status = state.status(c.idx)
            if status == "routed":
                continue
            frm = c.a.pad or f"({round(c.a.x, 2)}, {round(c.a.y, 2)})"
            to = c.b.pad or f"({round(c.b.x, 2)}, {round(c.b.y, 2)})"
            fail = dict(judgemod.fail_of(state, c.idx) or self.failed_seen.get((c.net, frm, to)) or {})
            if still is not None and not pieces_is_open(c.b) and ctx.board.nets[c.net].has_pour:
                # a pad-to-pad connection of a poured net (local fill routed with the signals): whether its pads
                # are apart is the refilled board's verdict, and the pours pass's records list exactly those
                continue
            if still is not None and pieces_is_open(c.b):
                # a pad-to-pour connection: open only if the accepted, refilled board holds the pad apart from the
                # rest of its net (one record per cut-off cluster; the pours pass's own record is the detailed one)
                k = still.get(c.a.pad)
                if k is None or k[1] in pour_seen:
                    continue
                pour_seen.add(k[1])
            if not fail.get("reason"):
                if status == "todo":
                    fail["reason"] = "time budget used up before this connection was tried"
                else:
                    fail["reason"] = "no path found"
            e = None
            if diag is not None:
                try:
                    e = diag.failure(ctx, c, fail)
                except Exception:  # noqa: BLE001 — diagnostics must never hide the failure itself
                    e = None
            if not isinstance(e, dict):
                e = {"net": c.net, "from": frm, "to": to, "reason": fail["reason"]}
                w = fail.get("where")
                if w:
                    e["where"] = [round(w[0], 2), round(w[1], 2)]
                if fail.get("blocked_by"):
                    e["blocked_by"] = list(fail["blocked_by"])[:6]
                for k in ("cut", "static_share", "mincut_nets", "probe", "tried"):
                    if fail.get(k) is not None:
                        e[k] = fail[k]
            if not e.get("blocked_by") and not e.get("mincut_nets") and not pieces_is_open(c.b) \
                    and float(e.get("static_share") or 0.0) < 0.999 and len(self._diagnosed) < DIAG_MAX:
                self._diagnose(c, e)
            e.setdefault("net", c.net)
            e.setdefault("from", frm)
            e.setdefault("to", to)
            self._plan_reason(e)
            e.setdefault("_a", (c.a.x, c.a.y))
            e.setdefault("_b", (c.b.x, c.b.y))
            if still is not None and pieces_is_open(c.b) and still.get(c.a.pad) is not None:
                e["_pour_key"] = still[c.a.pad][1]
            removed = str(e.get("reason") or "").startswith("routed, then removed")
            # KiCad's ratsnest decides: a connection another route closed is not a failure
            if unc is None or unc.get(c.net) or removed:
                out[(e["net"], e["from"], e["to"])] = e
        for e in (ctx.history.get("judge") or {}).get("pour_failed") or []:
            if unc is None or unc.get(e.get("net")):
                k = still.get(e.get("from")) if still is not None else None
                if k is not None:
                    # the same cut-off cluster as a connection listed above: the pours pass's record replaces it
                    for key in [key for key, o in out.items() if o.get("to") in ("pour", None) or o.get("_pour_key")]:
                        if out[key].get("_pour_key") == k[1]:
                            del out[key]
                e = dict(e)
                self._plan_reason(e)
                out[(e.get("net"), e.get("from"), e.get("to"))] = e
        if unc is not None:
            # no silent loss: KiCad's ratsnest of the judged board is the count the result reports. A net it still
            # shows open while the router's own model has every connection of it laid (so no record above names
            # it) is listed as exactly that, with the pads KiCad holds apart. Poured nets: the pours pass's records
            listed = {e.get("net") for e in out.values()}
            for n in sorted(unc):
                net = ctx.board.nets.get(n)
                if not unc.get(n) or n not in self.targets or n in listed or net is None or net.has_pour:
                    continue
                e = self._unexplained_open(n, int(unc[n]))
                out[(e["net"], e["from"], e["to"])] = e
        return list(out.values())

    def _unexplained_open(self, name: str, count: int) -> dict:
        """failed[] record of a net KiCad shows open although every connection of it is routed in the model."""
        ctx = self.ctx
        ex = ((ctx.history.get("judge") or {}).get("last") or {}).get("ex")
        groups: dict = {}
        for p in (ex.get("pads") if isinstance(ex, dict) else None) or ():
            if p.get("net") == name and p.get("layers"):
                groups.setdefault(p.get("c") or id(p), []).append((f"{p.get('ref')}.{p.get('num')}", p["x"], p["y"]))
        sides = sorted(min(g) for g in groups.values())
        if len(sides) < 2:                  # no judged extract at hand: the net's first connection stands for it
            c = next((c for c in sorted(ctx.conns, key=lambda c: c.idx) if c.net == name), None)
            sides = [(c.a.pad or "?", c.a.x, c.a.y), (c.b.pad or "?", c.b.x, c.b.y)] if c is not None else []
        a = sides[0] if sides else ("?", 0.0, 0.0)
        b = sides[1] if len(sides) > 1 else ("?", a[1], a[2])
        e = {"net": name, "from": a[0], "to": b[0],
             "reason": f"KiCad still shows {count} open connection(s) on this net although the router had every "
                       "connection of it laid: its copper does not join these pads (ripup: 'nets' with this net "
                       "routes it again)",
             "where": [round(a[1], 2), round(a[2], 2)], "_a": (a[1], a[2]), "_b": (b[1], b[2])}
        return e

    def _plan_reason(self, e: dict) -> None:
        """A failed[] record whose pad lies inside a forbidden area of the plan says so, in the plan's words (the
        searches only see a pad with no way out), and no record lists a plan area as a net or part in the way."""
        orc = self.ctx.oracle
        if not getattr(orc, "plan_on", False):
            return
        pads = getattr(self, "_pad_by_name", None)
        if pads is None:
            pads = self._pad_by_name = {}
            for p in self.ctx.board.pads:
                pads.setdefault(p.name, p)
        net = e.get("net")
        for name in (e.get("from"), e.get("to")):
            p = pads.get(name)
            if p is None:
                continue
            tag = next((t for t in (orc.plan_hit(net, l, p.x, p.y, p.x, p.y) for l in p.layers) if t), None)
            if tag is None:
                continue
            if tag.startswith("outside"):
                e["reason"] = (f"pad {name} lies {tag}: the net cannot leave it — widen the corridor or drop "
                               "corridor_strict")
            else:
                e["reason"] = (f"pad {name} lies inside a forbidden region of the plan ({tag}): {net} cannot leave "
                               "it — add the net to regions[].except, or use cost instead of forbid")
            e["where"] = [round(p.x, 2), round(p.y, 2)]
            e["static_share"] = 1.0
            for k in ("cut", "mincut_nets", "probe", "note"):
                e.pop(k, None)
            e["blocked_by"] = []
            return
        mine = [b for b in e.get("blocked_by") or [] if isinstance(b, str) and b.startswith(("plan ", "outside the strict"))]
        if mine:
            e["blocked_by"] = [b for b in e["blocked_by"] if b not in mine]
            if "forbidden region" not in str(e.get("reason")):
                e["reason"] = f"{e.get('reason')} (a forbidden region of the plan is in the way: {', '.join(mine[:3])})"
            cut = e.get("cut")
            if isinstance(cut, dict) and (cut.get("a") in mine or cut.get("b") in mine):
                e.pop("cut", None)

    def _diagnose(self, c, e: dict) -> None:
        """A failed[] record without a named blocker (the ladder ran out of budget before it looked): one priced
        search that may cross routed copper names the connections in the way. Nothing is routed (the state is
        rolled back whatever the search returns); the work is charged to no stage."""
        detail = _module("detail")
        self._diagnosed.add(c.idx)
        ctx, st = self.ctx, self.ctx.state
        tok = st.begin()
        status, fail0 = st.status(c.idx), None
        try:
            from . import judge as judgemod
            fail0 = judgemod.fail_of(st, c.idx)
            r = detail.route_conn(ctx, c, Budget(DIAG_WORK), widen=2, extra_vias=2, soft_cost=1.0)
        except ToolError:
            raise
        except Exception:  # noqa: BLE001 — diagnostics must never hide the failure itself
            r = {}
        finally:
            st.rollback(tok)
            if st.status(c.idx) != status:
                st.set_status(c.idx, status, fail0)
        by_idx = getattr(self, "_by_idx", None)
        if by_idx is None:
            by_idx = self._by_idx = {cn.idx: cn for cn in ctx.conns}
        nets = []
        for k in sorted((r.get("crossed") or {}), key=lambda k: (-(r["crossed"][k]), k)):
            cn = by_idx.get(k)
            if cn is not None and cn.net != c.net and cn.net not in nets:
                nets.append(cn.net)
        if nets:
            e["blocked_by"] = nets[:6]
            e["mincut_nets"] = nets[:6]
            e.setdefault("tried", [])
            if isinstance(e["tried"], list) and "priced search (diagnosis)" not in e["tried"]:
                e["tried"] = list(e["tried"]) + ["priced search (diagnosis)"]
        elif r.get("ok"):
            e["note"] = "a later search found a way: run the router again or raise global.time_budget_s"


def _fmt(score) -> str:
    return "/".join(str(round(v, 2)) if isinstance(v, float) else str(v) for v in score.key())


def _brief(m: dict) -> dict:
    from .judge import marker_at
    e = {"type": m.get("type"), "message": m.get("message") or m.get("description")}
    items = [i.get("description") if isinstance(i, dict) else i for i in (m.get("items") or [])][:2]
    if items:
        e["items"] = items
    at = marker_at(m)
    if at:
        e["at"] = [at[0], at[1]]
    return e


def route(pr, cfg, x, ex: dict, *, scratch, baseline_raw, budget_units: int, progress=None) -> dict:
    """Run the v2 pipeline for a board extract. The judged copper ends up in ``scratch.pcb`` (never in ``pr.pcb``:
    the caller writes). Returns the dict shape session.route builds on (routed, total, percent, failed,
    skipped, nets, added, drc, passes, plan_used, _board, _cfg, _scratch) plus stages and auto and, for the session hook, ``_judged`` (scratch.pcb holds a committed and
    DRC-checked result), ``_unconnected`` and ``_stats`` of that result."""
    if not x.kept:
        out = _few_vias(pr, cfg, x, ex, scratch, baseline_raw, budget_units, progress)
        if out is not None:
            return out
    return _Run(pr, cfg, x, ex, scratch, baseline_raw, budget_units, progress).run()


def _few_vias(pr, cfg, x, ex, scratch, baseline_raw, budget_units, progress) -> dict | None:
    """An easy board is routed with dearer vias (``VIA_FRUGAL_LADDER`` x the plan's cost, in turn while each ends complete and clean): the
    result with the fewest vias, then the shortest copper. None when the board is not easy (the search failed more than next to nothing, or
    something is open or wrong at the end); ``cfg`` and the scratch board are then as they were."""
    pcb = Path(scratch.pcb)
    start, best = pcb.read_bytes(), None
    regions, costs = list(cfg.regions), (cfg.via_cost, {n: nc.via_cost for n, nc in cfg.nets.items()})
    for mult in VIA_FRUGAL_LADDER:
        cfg.via_cost = costs[0] * mult
        for n, nc in cfg.nets.items():
            nc.via_cost = costs[1][n] * mult
        run = _Run(pr, cfg, copy.deepcopy(x), ex, scratch, baseline_raw, budget_units, progress)
        run.frugal = True
        try:
            out = run.run()
        except _NotEasy:
            out = None
        except ToolError:
            raise
        except Exception:  # noqa: BLE001
            if STRICT:
                raise
            out = None
        finally:
            cfg.via_cost = costs[0]
            for n, nc in cfg.nets.items():
                nc.via_cost = costs[1][n]
        if out is None or not out.get("_judged") or _key(out) != (0, 0) or out.get("failed"):
            pcb.write_bytes(start)
            cfg.regions[:] = regions
            break                       # not easy at this multiple: a dearer via will not make it easier
        out.setdefault("notes", []).append(f"an easy board: routed at {mult:g} x the plan's via cost (fewer layer changes, longer detours)")
        tot = out["_stats"]["totals"]       # KiCad's count of the judged board
        key = (_misses(out), int(tot["vias"]), float(tot["track_length_mm"]), mult)
        if best is None or key < best[0]:
            best = (key, out, list(cfg.regions), pcb.read_bytes())
        pcb.write_bytes(start)
        cfg.regions[:] = regions
    if best is None:
        return None
    pcb.write_bytes(best[3])
    cfg.regions[:] = best[2]
    return best[1]


def pieces_is_open(t) -> bool:
    """pieces.is_open without importing the module at load time (an open terminal: no pad, no cluster, no layers)."""
    return not getattr(t, "pad", None) and not getattr(t, "cluster", None) and not getattr(t, "layers", None)


def _bridge_diag(ctx, failed: list, c, spec: dict, fail: dict | None) -> None:
    """Complete the failed[] record of a pad-to-pour connection with what the bridge search found (the pours
    search's own record is a reason and a place only): what closes the pad's side in, how far the rest of the
    net is, what was tried."""
    e = next((e for e in failed if e.get("net") == c.net and e.get("from") == (c.a.pad or "point")), None)
    if e is None or not isinstance(fail, dict):
        return
    nets, tags = [], []
    for b in fail.get("blockers") or []:
        n = b.get("net")
        if isinstance(n, int):
            net = ctx.board.net_by_id.get(n)
            n = net.name if net is not None else None
        if n and n != c.net and n not in nets:
            nets.append(n)
        if b.get("tag") and b["tag"] not in tags:
            tags.append(b["tag"])
    e["blocked_by"] = nets[:6]
    e["mincut_nets"] = nets[:6]
    e["static_share"] = fail.get("static_share", 1.0)
    e["probe"] = fail.get("probe") or {"enclosed": "none"}
    e["tried"] = ["pours search"] + list(fail.get("tried") or [])
    e["cut"] = {"a": c.a.pad or "point", "b": f"nearest other {c.net} copper", "gap_mm": spec.get("gap"),
                "nets": nets[:6], "at": spec.get("at")}
    what = ", ".join(str(v) for v in (nets or tags)[:4])
    e["reason"] = (f"pour pad cut off: no legal track or stitch via from its side of {c.net} to the rest of the net "
                   f"({spec.get('gap')} mm away)" + (f"; closed in by {what}" if what else "")
                   + f" [{fail.get('code') or 'no path'}]")


def _is_open_conn(ctx, idx: int) -> bool:
    """A pad-to-pour connection (the refill / the pours pass closes those, not the search)."""
    c = ctx.state.conn(idx)
    return c is not None and not c.b.pad and not c.b.cluster and not c.b.layers


def _key(out: dict) -> tuple:
    """(new copper errors, open connections). KiCad's constraint markers (length, skew, pair gap ...) are not in
    it: no other pipeline or via cost repairs those, they are reported per group (design §14.6)."""
    drc = out.get("drc") or {}
    return (max(0, int(drc.get("new_errors") or 0) - int(drc.get("constraint_errors") or 0)),
            int(out.get("total") or 0) - int(out.get("routed") or 0))


def _misses(out: dict) -> int:
    """Constraint rows of a result that miss their target (length groups, pairs, keep-short, widths): what
    breaks a tie between two results KiCad judges equal in copper errors and open connections (design §14.6)."""
    return int((out.get("constraints") or {}).get("missed") or 0)


def commit_list(out_or_ctx) -> tuple:
    """(tracks, vias) of a run in commit order — what the determinism tests compare (same board + same plan ⇒ identical)."""
    state = getattr(out_or_ctx, "state", None)
    tracks, vias, _ids = state.export()
    return tuple(map(tuple, tracks)), tuple(map(tuple, vias))
