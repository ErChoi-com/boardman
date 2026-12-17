"""A short markdown report of a scorer run, for people."""
from __future__ import annotations


def _money(v, cur):
    if v is None:
        return "-"
    return f"{v:.4f} {cur}" if v < 1 else f"{v:.2f} {cur}"


def markdown(res: dict) -> str:
    cur = res["currency"]
    out = [f"# Part scores: {res.get('board') or 'board'}", "",
           f"Order of {res['boards']:g} boards, run date {res['as_of']}. "
           f"BOM {_money(res['bom']['per_board'], cur)} per board for the scored lines, "
           f"{res['bom']['listings']} listing(s), listing fees {_money(res['bom']['listing_fees_total'], cur)} per order.",
           ""]
    for s in res["snapshots"]:
        out.append(f"- Snapshot `{s['supplier']}` dated {s['as_of']} ({s['age_days']} days old"
                   f"{', STALE' if s['stale'] else ''}), digest {s['digest']}: {s['source']}")
    if res["flags"]:
        out += ["", "**Flags**", ""] + [f"- {f}" for f in res["flags"]]
    out += ["", "| Line | Pick | By hand | Agrees | Score | Close call | Weight-sensitive |", "|---|---|---|---|---|---|---|"]
    for ln in res["lines"]:
        sens = ", ".join(sorted({f"{x['spec']} {x['weight_change']}" for x in ln["weight_sensitive"]})) or "no"
        close = f"yes, vs {ln['runner_up']}" if ln["close_call"] else "no"
        agree = {True: "yes", False: "no", None: "-"}[ln["agrees_with_hand_pick"]]
        out.append(f"| {ln['ref']} ({ln['type']}) | {ln['pick'] or 'none'} {ln['pick_mpn'] or ''} | "
                   f"{ln['hand_pick'] or '-'} | {agree} | {ln['score']:.4g} | {close} | {sens} |")
    for ln in res["lines"]:
        out += ["", f"## {ln['ref']} ({ln['type']})", "",
                "| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |", "|---|---|---|---|---|---|---|---|---|"]
        for r in ln["ranking"]:
            notes = "; ".join(r["reasons"] + r["flags"] + ([r["cost"]["constraint"]] if r["cost"] and r["cost"].get("constraint") else []))
            sc = "-" if r["score"] is None else f"{r['score']:.4g}"
            out.append(f"| {r['part']} | {r['mpn'] or ''} | {'yes' if r['pass'] else 'no'} | {sc} | {r['E']:.2f} | "
                       f"{r['R']:.2f} | {_money(r['C'], cur)} | {r['tier'] or ''} | {notes} |")
        for f in ln["filtered"]:
            out.append(f"| {f['part']} | {f['mpn'] or ''} | filtered | - | - | - | - | | {'; '.join(f['reasons'])} |")
    for g in res["groups"]:
        out += ["", f"Group `{g['group']}` ({', '.join(g['refs'])}), check {g['check']}: "
                f"{'passes' if g['ok'] else 'FAILS'}: {g['message']}"]
    return "\n".join(out) + "\n"
