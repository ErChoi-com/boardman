"""Peripheral -> DMA request links and DMAMUX -> DMA links from ST's per-chip DMA tables.

Renode's STM32 files wire a peripheral's DMA request outputs to the DMA channel, or the DMAMUX request line, that
serves them (usart1: `DMARequest -> dma1@4 | dma1@5`, USART1 TX on DMA1 channel 4, RX on channel 5; spi1 on L552:
`DMAReceive -> dmamux@11`). No SVD states which channel or request number serves which peripheral; ST's data does,
per peripheral and signal: embassy-rs/stm32-data-generated `dma_channels: [{signal: TX, channel: DMA1_CH4}]` or
`[{signal: RX, dmamux: DMAMUX1, request: 11}]` (or `dma: GPDMA1, request: n` where the DMA itself selects).

Nothing here names a signal, a class or a chip. From the examples (Renode's files, with their chips' ST tables) it
learns:
- which signals an output carries: for (peripheral class, output), the signals at least one of whose channels
  the example lists on that output, in every example that has the signal (ST lists every channel a remappable
  request can take; Renode's files wire one remap setting), shown by EXAMPLES different observations (an I2C's
  RxDMARequest: RX; a UART class's single DMARequest: RX and TX);
- only outputs that every example wires to DMA or DMAMUX blocks alone (an output that also drives an interrupt
  line or a pin is not a DMA request, whatever a file does with it);
- how a target class numbers its inputs: from 0 or 1 above ST's 0-based channel index (STM32G0DMA from 1, as its
  OnGPIO requires), or ST's request number as it is (a DMAMUX's request lines), whichever the examples' links show.
On a generated chip whose ST table covers a block, the block's links into DMA and DMAMUX blocks are ST's: the
copied ones (another chip's numbers) give way, and only learned outputs are written."""
from __future__ import annotations

import re
from functools import lru_cache

import stdata

EXAMPLES = 2          # different observations (a signal's channels, the numbers wired) that must show a (class,
                      # output) signal before it is used; two chips with one table and one wiring are one
AGREE = 0.9           # share of a target class's example links that must fit one numbering to use it
OWN_OFFSET = {"DMA.BoardmanGpdma": 0}    # our own class: its inputs are ST's request numbers
# Renode classes with no output for "ready to send": the bits that say it, (offset, mask) all set, which our GPDMA
# reads. RM0481 (H5; RM0456, U5, has the same): USART CR1.UE and TE (Renode's TXE reads 1 without
# them, and what is written then is lost), CR3.DMAT p.2668, ISR.TXE p.2685; SPI CR1.SPE p.2807,
# CFG1.TXDMAEN p.2809, SR.TXP p.2814.
READY_TO_SEND = {"UART.STM32F7_USART": ((0x00, 1 << 0 | 1 << 3), (0x08, 1 << 7), (0x1C, 1 << 7)),
                 **dict.fromkeys(("SPI.STM32WBA_SPI", "SPI.STM32H7_SPI"),
                                 ((0x00, 1 << 0), (0x08, 1 << 15), (0x14, 1 << 1)))}
CH = re.compile(r"^(.+)_CH(\d+)$")


@lru_cache(maxsize=None)
def st_dma(device: str) -> dict:
    """{peripheral base: {(signal, target base, number)}} over the ST parts an SVD's device name stands for, where
    every part that has the peripheral agrees (None where they differ). number: the channel's 0-based index in its DMA (ST's `channel`
    field, DMA1_CH4 -> 3 as the core's dma_channels list numbers it), or the request number when the request goes
    to a DMAMUX or to a DMA that selects by request (`dmamux`/`dma` with `request`). A remapped request lists every
    channel it can take (F1/F0: `remap`), as Renode's files do ("depends on SYSCFG_CFGR1")."""
    seen = []
    _, core = stdata.device_pattern(device)
    for f in stdata.chips(device):
        c = stdata._core(stdata._chip(f), core)
        addr = {p["name"]: p.get("address") for p in c["peripherals"]}
        chans = {x["name"]: (x["dma"], x["channel"]) for x in c.get("dma_channels") or ()}
        per = {}
        for p in c["peripherals"]:
            if p.get("address") is None:
                continue
            out = set()
            for x in p.get("dma_channels") or ():
                if "dmamux" in x and "request" in x:
                    t, n = addr.get(x["dmamux"]), x["request"]
                elif "channel" in x and x["channel"] in chans:
                    d, n = chans[x["channel"]]
                    t = addr.get(d)
                elif "dma" in x and "request" in x:
                    t, n = addr.get(x["dma"]), x["request"]
                else:
                    continue
                if t is not None:
                    out.add((x["signal"], t, n))
            per[p["address"]] = frozenset(out)
        seen.append(per)
    return _agreed(seen)


def _agreed(seen) -> dict:
    """{base: entries} where every part that has the block agrees; {base: None} where they differ (DISPUTED)."""
    res = {}
    for a in {a for s in seen for a in s}:        # a part without the peripheral says nothing against it
        vals = [s[a] for s in seen if a in s]
        res[a] = set(vals[0]) if all(v == vals[0] for v in vals) else None
    return res


@lru_cache(maxsize=None)
def st_mux(device: str) -> dict:
    """{DMAMUX base: {(output, DMA base, channel)}}: which DMA channel each DMAMUX output drives, from the core's
    dma_channels list (DMA1_CH1: dmamux DMAMUX1, dmamux_channel 0), where every part agrees (None where not). H7: DMAMUX1's
    outputs to DMA1 and DMA2, DMAMUX2's to the BDMA."""
    seen = []
    _, core = stdata.device_pattern(device)
    for f in stdata.chips(device):
        c = stdata._core(stdata._chip(f), core)
        addr = {p["name"]: p.get("address") for p in c["peripherals"]}
        per = {}
        for x in c.get("dma_channels") or ():
            m, d = addr.get(x.get("dmamux")), addr.get(x.get("dma"))
            if m is not None and d is not None and x.get("dmamux_channel") is not None:
                per.setdefault(m, set()).add((x["dmamux_channel"], d, x["channel"]))
        seen.append({k: frozenset(v) for k, v in per.items()})
    return _agreed(seen)


def _targets(st: dict) -> set:
    return {t for v in st.values() if v for _, t, _ in v}


def _examples(chips):
    """(chip, block class, block base, output, target class, target base, listed numbers, ST entries of the block
    for that target) per example (block, output, target)."""
    for chip, device, R in chips:
        st = st_dma(device)
        if not st:
            continue
        targets = _targets(st)
        for bn, e in R.items():
            if not st.get(e.get("addr")) or e["addr"] in targets:
                continue
            by = {}
            for c, tn, idx in e.get("links", []):
                t = R.get(tn.partition("#")[0]) or {}
                if t.get("addr") in targets and "#" not in tn:
                    by.setdefault((c, t["addr"], t.get("type")), set()).update(i for i in idx if isinstance(i, int))
            for (c, ta, tt), listed in by.items():
                yield chip, e["type"], e["addr"], c, tt, ta, listed, {(s, n) for s, t, n in st[e["addr"]] if t == ta}


def _outputs(conn: str):
    """A repl source as output numbers: '3' -> [3], '[0-7]' -> [0..7], '[0, 2]' -> [0, 2]; None otherwise."""
    if conn.isdigit():
        return [int(conn)]
    m = re.fullmatch(r"\[([\d,\s-]+)\]", conn)
    if not m:
        return None
    out = []
    for part in m.group(1).split(","):
        lo, _, hi = part.strip().partition("-")
        out += list(range(int(lo), int(hi or lo) + 1))
    return out


def learn(chips) -> dict:
    """chips: [(chip, SVD device name, read_repl result)]. {"signals": {(class, output): signals}, "offset":
    {target class: 0 | 1}, "unexplained": example links no learned signal accounts for}."""
    votes = {}
    ex = list(_examples(chips))
    for chip, bt, ba, c, tt, ta, listed, entries in ex:
        v = votes.setdefault(tt, {0: 0, 1: 0, "all": 0})
        nums = {n for _, n in entries}
        for x in listed:
            v["all"] += 1
            for off in (0, 1):
                v[off] += (x - off) in nums
    for chip, device, R in chips:                # the DMAMUX examples' outputs vote too
        mux = st_mux(device)
        for e in R.values():
            if not mux.get(e.get("addr")):
                continue
            for c, tn, idx in e.get("links", []):
                t = R.get(tn.partition("#")[0]) or {}
                outs = _outputs(c)
                if t.get("addr") is None or not outs or len(outs) != len(idx):
                    continue
                ch = {o: n for o, d, n in mux[e["addr"]] if d == t["addr"]}
                v = votes.setdefault(t.get("type"), {0: 0, 1: 0, "all": 0})
                for o, x in zip(outs, idx):
                    if o in ch:
                        v["all"] += 1
                        for off in (0, 1):
                            v[off] += x - off == ch[o]
    offset = {}
    for tt, v in votes.items():
        fits = [off for off in (0, 1) if v[off] >= AGREE * v["all"]]
        if len(fits) == 1:
            offset[tt] = fits[0]
    cases = {}
    for chip, bt, ba, c, tt, ta, listed, entries in ex:
        if tt in offset:
            by_sig = {}
            for s, n in entries:
                by_sig.setdefault(s, set()).add(n + offset[tt])
            cases.setdefault((bt, c), []).append(((chip, ba), listed, by_sig))
    shared = set()                               # (class, output) an example also wires to something not a DMA:
    for chip, device, R in chips:                # an interrupt line or a pin. Renode's F0 file sends USART IRQ and
        st = st_dma(device)                      # timer interrupts to the DMA as well; written elsewhere they would
        if not st:                               # start a transfer on every interrupt, DMA enabled or not. Only a
            continue                             # chip with ST's table can say which of its blocks are DMAs
        targets = _targets(st) | set(st_mux(device))
        for e in R.values():
            if e.get("type") is None:
                continue
            for c in e.get("irqs", {}):
                shared.add((e["type"], c))
            for c, tn, _ in e.get("links", []):
                if (R.get(tn.partition("#")[0]) or {}).get("addr") not in targets or "#" in tn:
                    shared.add((e["type"], c))
    # A signal is on an output when every example that has the signal lists one of its channels there, and it is
    # shown there when some example lists a number only that signal's channels have (USART1 TX on 4, RX on 5: both
    # shown). It must be shown by EXAMPLES different observations, a channel set with the numbers wired to it: F4
    # and F429, one table and one file, are one; F0's USARTs, one channel set wired three ways, are three.
    # A signal never shown apart from another (TIM1's COM and TRIG, always on one channel) is not written.
    out = {}
    for key, cs in cases.items():
        if key[1].startswith("[") or key in shared:   # a range of outputs, or one that is not only a DMA request
            continue
        every = set().union(*(set(bs) for _, _, bs in cs))
        c_ = {s for s in every if all(bs[s] & listed for _, listed, bs in cs if s in bs)}
        shown = set()
        for s in c_:
            proofs = {(frozenset(bs[s]), frozenset(listed)) for _, listed, bs in cs if s in bs
                      if any(not any(x in bs.get(t, ()) for t in c_ - {s}) for x in bs[s] & listed)}
            if len(proofs) >= EXAMPLES:
                shown.add(s)
        if shown:
            out[key] = shown
    unexplained = 0
    for key, cs in cases.items():
        sig = out.get(key, set())
        for _, listed, bs in cs:
            unexplained += len(listed - set().union(*(bs[s] for s in sig if s in bs)))
    return {"signals": out, "offset": offset, "unexplained": unexplained, "keys": len(cases),
            "seen": set(cases) | shared}


RX_WORDS, TX_WORDS = ("RECEIVE", "RECIEVE", "RX"), ("SEND", "TX", "TRANSMIT")   # RECIEVE: Renode's spelling (STM32WBA_SPI)


def by_name(cls: str, outputs, seen) -> dict:
    """For a class no example shows wiring a DMA output: {output: signals or None (every signal of the block)},
    from Renode's output names. An output named for DMA carries RX if its name says receive, TX if it says send
    or transmit; the class's only DMA output with neither carries the block's signals its name holds (OutDMA:
    OUT; links() decides, from ST's table), or else every signal the block has (STM32_UART's DMARequest: one
    request line for RX and TX, as Renode's F103 file wires it). Outputs an example shows (wired,
    or seen also driving an interrupt or a pin) are left to learn()."""
    dma = [o for o in outputs or () if "DMA" in o.upper() and (cls, o) not in seen]
    if any((cls, o) in seen for o in outputs or () if "DMA" in o.upper()):
        return {}
    out = {}
    for o in dma:
        u = o.upper().replace("DMA", "")
        rx, tx = any(w in u for w in RX_WORDS), any(w in u for w in TX_WORDS)
        if rx != tx:
            out[o] = {"RX"} if rx else {"TX"}
        elif not rx and len(dma) == 1:
            out[o] = None
    return out


_MODELS = {}


def model_for(known) -> dict:
    """learn() over the example chips behind svdrepl.learn's known blocks (each carries its repl and SVD path)."""
    if id(known) not in _MODELS:
        import svdrepl as G
        chips = {}
        for k in known:
            if k.get("repl_path") and k.get("svd_path"):
                chips.setdefault(k["chip"], (k["repl_path"], k["svd_path"]))
        ex = [(c, G.read_svd(s)["name"] or "", G.read_repl(r)) for c, (r, s) in sorted(chips.items())]
        _MODELS[id(known)] = (known, learn(ex))
    return _MODELS[id(known)][1]


def links(gen: dict, device: str, model: dict, catalogue=None) -> list:
    """Peripheral -> DMA/DMAMUX links for a generated chip from its ST DMA table, as the model learned them. On each
    block ST's table covers, the copied links into a DMA or DMAMUX block give way. A class no example shows wiring
    a DMA output gets its outputs' signals from their names (by_name; catalogue: Renode's classes and their
    outputs). Notes say what was done."""
    st = st_dma(device)
    if not st:
        return []
    at = {g.get("addr"): n for n, g in gen.items() if g.get("addr") is not None}
    targets = {at[t] for t in _targets(st) if t in at}
    made, dropped, skipped, disputed, by_names, senders = 0, 0, set(), set(), set(), {}
    for n, g in gen.items():
        a = g.get("addr")
        if a not in st or n in targets:
            continue
        old = g.get("links", [])
        keep = [l for l in old if l[1].partition("#")[0] not in targets]
        dropped += len(old) - len(keep)
        new = []
        if st[a] is None:                         # ST's parts give this block different channels: no copy stays
            disputed.add(n)                       # and none is written
        named = {}
        if st[a] is not None and catalogue:
            for c, sig in by_name(g["type"], (catalogue.get(g["type"]) or {}).get("outputs"),
                                  model.get("seen", set())).items():
                have = {s for s, _, _ in st[a]}
                if sig is None:                   # no RX/TX word: a signal of the block its name holds (OutDMA:
                    sig = {s for s in have if s and s.upper() in c.upper()} or have   # OUT), else every signal
                named[(g["type"], c)] = sig
                by_names.add(f"{n} {c}")
        for (bt, c), sig in list(model["signals"].items()) + list(named.items()):
            if bt != g["type"] or st[a] is None:
                continue
            nums = {}                             # target base -> numbers, per signal
            for s, ta, num in st[a]:
                nums.setdefault(s, {}).setdefault(ta, set()).add(num)
            want = {}                             # target base -> ST numbers this output takes
            for s in sig & set(nums):
                for ta, ns in nums[s].items():
                    want.setdefault(ta, set()).update(ns)
            for ta, ns in sorted(want.items()):
                t = at.get(ta)
                if t is None:
                    skipped.add(f"{n} {c} (target at {ta:#x} not generated)")
                    continue
                off = model["offset"].get(gen[t]["type"], OWN_OFFSET.get(gen[t]["type"]))
                if off is None:
                    skipped.add(f"{n} {c} ({gen[t]['type']}: numbering not learned)")
                    continue
                for num in sorted(ns):
                    link = (c, t, [num + off])
                    if link not in new:
                        new.append(link)
        made += len(new)
        g["links"] = keep + new
        for s, ta, num in sorted(st[a] or (), key=str):
            t = at.get(ta)
            if s == "TX" and g["type"] in READY_TO_SEND and t and gen[t]["type"] in OWN_OFFSET \
                    and not any(t == lt and num in ix for _, lt, ix in new):
                sees = ",".join(f"{a + o:#x}:{m:#x}" for o, m in READY_TO_SEND[g["type"]])
                senders.setdefault(t, []).append((num, f"{num}={sees}"))
    for t, lines in senders.items():
        gen[t]["props"]["transmitters"] = '"' + ";".join(x for _, x in sorted(lines)) + '"'
    mux = st_mux(device)
    muxed, mux_skip = 0, set()
    for ma, outs in sorted(mux.items(), key=lambda t: t[0]):   # DMAMUX output k -> the DMA channel ST says
        n = at.get(ma)                                          # it drives
        if n is None:
            continue
        g = gen[n]
        if outs is None:                          # ST's parts differ: the copied links give way, none written
            disputed.add(n)
            g["links"] = [l for l in g.get("links", []) if l[1].partition("#")[0] not in targets]
            continue
        dmas = {at[d] for _, d, _ in outs if d in at}
        new = []
        for o, d, ch in sorted(outs):
            t = at.get(d)
            off = model["offset"].get(gen[t]["type"]) if t else None
            if t is None or off is None:
                mux_skip.add(f"{n} -> {t or hex(d)}" + (f" ({gen[t]['type']}: numbering not learned)" if t else
                                                        " (not generated)"))
                continue
            new.append((str(o), t, [ch + off]))
        g["links"] = [l for l in g.get("links", []) if l[1].partition("#")[0] not in dmas | targets] + new
        muxed += len(new)
    notes = []
    if disputed:
        notes.append("DMA links not written, ST's parts of this line disagree on them: " + ", ".join(sorted(disputed)))
    if muxed:
        notes.append(f"DMAMUX -> DMA links: {muxed}, from ST's DMA channel table (each channel's DMAMUX output)")
    if mux_skip:
        notes.append("DMAMUX -> DMA links not written: " + ", ".join(sorted(mux_skip)))
    if made or dropped:
        notes.append(f"DMA request links: {made} from ST's DMA table (signals per output learned from the examples); "
                     f"{dropped} copied links into DMA/DMAMUX blocks gave way")
    if by_names:
        notes.append("DMA request outputs no example shows, their signals from the output's name (not verified "
                      "unless a firmware check covers them): " + ", ".join(sorted(by_names)))
    if skipped:
        notes.append("DMA request links not written: " + ", ".join(sorted(skipped)))
    return notes
