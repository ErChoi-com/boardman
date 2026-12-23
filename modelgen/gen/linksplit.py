"""Split evaluate's wrong links (a block's links_ok false) by whose fault they are, each with its source:
  ours            Renode's file has a link the generated block lacks or wires otherwise, and nothing shows Renode's
                  is wrong: the number to bring to zero.
  renode wrong    a GPIO port's link to the EXTI or to the block holding the port select, on a chip whose SVD puts
                  the port select (EXTICR) in a register: the generated port goes to input k of that block (port
                  letter k); Renode's file sends every port to the same EXTI line (its own stm32f4 fails the port
                  select check of fw/irq_run.py) or gives the ports no EXTI link.
  not comparable  a link the generated block has to a block Renode's file never links it to (a wake-up line into
                  the EXTI, its number copied from another chip's file and said so in the repl; a DMA request; a
                  SYSCFG-to-EXTI link): neither file nor any table here settles it; or a port's link where Renode's
                  port-select block takes the ports as a property and routes them itself (F1's AFIO): both route.
"ours" is split by what the link is: pins (GPIO <-> timer alternate functions), DMA requests, an EXTI line of a
peripheral, the port select, an interrupt controller's inputs, or a link to a block the generator did not make.
A block is ours when any of its wrong links is; else renode wrong when any is; else not comparable.
usage: python -I linksplit.py <eval.json> <renode dir> <svd dir> <pairs.tsv> [out.json]
LINKS_AGAINST=<an earlier out.json>: also list every block whose wrong links that are ours rose against it, and every
chip whose wrong links that are ours rose (evaluate's loss check sees a block only when it turns from right to wrong,
not more wrong links inside a block that was already wrong). Each must be in losses.tsv with the block column
"<block> links" (or "* links" for the chip), else the exit code is 1."""
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import svdrepl as G  # noqa: E402
import evaluate as E  # noqa: E402

WHY = {"renode wrong": "the SVD's {sel} register is in the block at {at}: pin p of port k goes to its input "
                       "(k, p) (fw/irq_run.py port-select check)",
       "not comparable extra": "Renode's file links this block to no block at that address",
       "not comparable property": "Renode's port-select block takes the ports as a property and routes them itself "
                                  "(F1's STM32F1AFIO gpioPorts); ours routes by links: both select the port",
       "ours": "Renode's file has it; no source here shows it wrong"}


def _port_select(svd: Path):
    """Addresses of the blocks holding the port select, and of the EXTI, in the chip's SVD."""
    P = G.read_svd(svd)["peripherals"]
    return ({p["base"] for p in P.values() if G._selects(p["regs"])},
            {p["base"] for n, p in P.items() if G._stem(n)[0] == G.LINE_STEM})


def _takes_ports(RR, ship, sel, port):
    """Renode's block at a port-select address names this port in a property (afio: gpioPorts: [gpioPortA, ..])."""
    for a in sel:
        e = RR.get(ship.get(a), {})
        if any(port in str(v) for v in e.get("props", {}).values()):
            return True
    return False


def _holder(sel, exti):
    """The port-select block a port routes through: the EXTI's own when it has one (C0, G0, L5), else the
    non-secure one (an L5's SYSCFG and SEC_SYSCFG: the secure alias has bit 28 set)."""
    own = sel & exti
    pick = own or {a for a in sel if not a & G.SECURE_ALIAS_BIT} or sel
    return min(pick)


def _due(block, out, target, inp, holder):
    """Is (pin out -> target input inp) the link the SVD implies for port block (gpioPortB: port 1): pin p of
    port k to input (k, p) of the block holding the port select?"""
    k = ord(block[len("gpioPort"):][:1]) - ord("A")
    return target == holder and list(inp) == [k, int(out)] if isinstance(inp, list) and out.isdigit() else False


def _what(block, target, made, select):
    """What an 'ours' link is, for the report."""
    if not made:
        return "target block not generated"
    if select:
        return "port select"
    pins = ("gpioPort", "timer", "tim", "lptim")
    if block.startswith("gpioPort") or target.startswith("gpioPort"):
        return "pins (alternate functions)" if any(x.startswith(pins) for x in (block, target)) else "pins (other)"
    if target.startswith("dma"):
        return "DMA request"
    if target == "exti":
        return "EXTI line of a peripheral"
    return "interrupt controller input" if target in ("icu", "plic", "nvic", "gic") else "other"


def classify(ev: dict, renode: Path, svds: dict) -> dict:
    """svds: chip -> its SVD path."""
    out = {"blocks": Counter(), "links": Counter(), "rows": []}
    for chip, c in ev.items():
        repl = Path(renode, "platforms", "cpus", f"{chip}.repl")
        if not repl.exists() or chip not in svds:
            continue
        RR = G.read_repl(repl)
        ship = {e["addr"]: n for n, e in RR.items() if e.get("addr") is not None}
        found = {int(a, 16) for a in c.get("found_addrs", [])}
        sel, exti = _port_select(svds[chip])
        for r in c["wrong"]:
            miss, extra = r.get("links_missing") or [], r.get("links_extra") or []
            if not (miss or extra):
                continue
            port = r["ship"].startswith("gpioPort")
            renode_targets = {int(a, 16) for _, a, _ in miss}
            kinds = []
            for side, links in (("missing", miss), ("extra", extra)):
                for o, a, i in links:
                    a = int(a, 16)
                    prop = bool(port and sel and (a in sel or a in exti) and _takes_ports(RR, ship, sel, r["ship"]))
                    if prop:
                        k = "not comparable"
                    elif port and sel and (a in sel or a in exti):
                        due = _due(r["ship"], o, a, i, _holder(sel, exti))
                        per_port = any("#" in t for _, t, _ in RR.get(r["ship"], {}).get("links", []))
                        k = "renode wrong" if due == (side == "extra") and not (side == "extra" and per_port) \
                            else "ours"   # Renode routes this port by port but not this pin (H7's PK8-15: none)
                    elif side == "extra" and a not in renode_targets:
                        k = "not comparable"
                    else:
                        k = "ours"
                    why = WHY["not comparable property"] if prop else WHY.get(k) or WHY[f"{k} {side}"]
                    what = _what(r["ship"], ship.get(a) or "", a in found, port and sel and (a in sel or a in exti))
                    kinds.append(k)
                    out["links"][k] += 1
                    out["rows"].append({"chip": chip, "block": r["ship"], "side": side, "link": [o, hex(a), i],
                                        "target": ship.get(a), "kind": k, "what": what if k == "ours" else None,
                                        "why": why.format(sel=G.PORT_SELECT, at=", ".join(map(hex, sorted(sel))))})
            out["blocks"]["ours" if "ours" in kinds else "renode wrong" if "renode wrong" in kinds
                          else "not comparable"] += 1
    return out


def ours_count(rows) -> Counter:
    """{(chip, block): wrong links that are ours} and {(chip, "*"): the chip's total}."""
    c = Counter()
    for r in rows:
        if r["kind"] == "ours":
            c[(r["chip"], r["block"])] += 1
            c[(r["chip"], "*")] += 1
    return c


def report_link_losses(prev: dict, now: dict) -> int:
    """Print each block and chip whose wrong links that are ours rose, with its losses.tsv reason; the number
    not explained."""
    a, b = ours_count(prev["rows"]), ours_count(now["rows"])
    chips = {r["chip"] for r in prev["rows"]} | {r["chip"] for r in now["rows"]}
    why, bad = E.explained(), 0
    for k in sorted(b):
        if k[0] in chips and b[k] > a.get(k, 0):
            w = why.get((k[0], f"{k[1]} links"))
            bad += w is None
            print(f"WORSE LINKS {k[0]:16s} {k[1]:16s} {a.get(k, 0)} -> {b[k]}  {w or 'UNEXPLAINED'}")
    print(f"link losses against LINKS_AGAINST: unexplained {bad}")
    return bad


if __name__ == "__main__":
    ev = json.loads(Path(sys.argv[1]).read_text())
    res = classify(ev, Path(sys.argv[2]), {r.stem: s for r, s in E.pairs(Path(sys.argv[2]), Path(sys.argv[3]),
                                                                          Path(sys.argv[4]))})
    judged = sum(c.get("links_judged", 0) for c in ev.values())
    right = sum(c.get("links_ok", 0) for c in ev.values())
    print(f"blocks with links judged {judged}, right {right}, wrong {judged - right}: {dict(res['blocks'])}")
    print(f"wrong links one by one: {dict(res['links'])}")
    by = Counter((r["kind"], r["what"] or "") for r in res["rows"])
    for (k, w), n in sorted(by.items()):
        print(f"  {k:15} {w:30} {n:5}  chips: " + ", ".join(sorted({r['chip'] for r in res['rows']
                                                                   if r['kind'] == k and (r['what'] or '') == w})))
    bad = 0
    if os.environ.get("LINKS_AGAINST"):
        bad = report_link_losses(json.loads(Path(os.environ["LINKS_AGAINST"]).read_text()), res)
    if len(sys.argv) > 5:
        Path(sys.argv[5]).write_text(json.dumps({k: (dict(v) if isinstance(v, Counter) else v)
                                                 for k, v in res.items()}, indent=0))
    sys.exit(1 if bad else 0)
