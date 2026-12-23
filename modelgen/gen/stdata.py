"""ST's own interrupt and DMA tables per chip, from embassy-rs/stm32-data-generated (data/chips/*.json,
fetched under dl/ like the SVDs, not committed; the commit used is recorded in the report).

An SVD names one interrupt per line and declares it under one peripheral; ST's data says, per peripheral and
per signal, which line it raises: DMA1 CH2 and CH3 -> DMA1_Channel2_3 (9, 10, 10, ...), TIM1 BRK ->
TIM1_BRK_TIM9.  for_device() gives, for an SVD's device name, {base address: {"name", "irqs": {interrupt:
line}, "signals": {signal: line}}} for the peripherals on which every ST chip the name can stand for, and
that has the peripheral, agrees
(an SVD names a group: STM32H7x5 is H745 and H755, its x matching any one character)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from common import CORE_SUFFIX, MODELGEN

ROOT = MODELGEN / "dl" / "stm32-data-generated" / "data" / "chips"
FLASH_LETTER = re.compile(r"^(STM32[A-Z]+[0-9?]{3})([A-Z])$")   # STM32L15xC: a line, then a flash-size letter


def device_pattern(device: str):
    """An SVD's device name as a pattern over ST part names, and the core it is one view of:
    STM32F091x -> ^STM32F091 (a trailing x: any part of the line); STM32L0x3 -> ^STM32L0.3;
    STM32H7x5_CM4 -> ^STM32H7.5, core cm4; STM32L15xC -> ^STM32L15..C (a part name is line, pin-count letter,
    flash letter: the one letter after a full line is the flash letter, the pin count any).
    (None, None) when the name is no STM32 part.  The x wildcard is svdrepl.wildcard's."""
    from svdrepl import wildcard
    m = CORE_SUFFIX.search(device or "")
    core = m.group(0)[1:].lower() if m else None
    d = wildcard(device[: m.start()] if m else device or "").rstrip("?")
    if not d.startswith("STM32"):
        return None, None
    f = FLASH_LETTER.match(d)
    if f:
        d = f.group(1) + "?" + f.group(2)
    return re.compile("^" + re.escape(d).replace(r"\?", ".").replace("?", ".")), core


@lru_cache(maxsize=None)
def _chip(path: Path) -> dict:
    return json.loads(path.read_text())


def chips(device: str, root: Path = ROOT) -> list[Path]:
    """The ST parts an SVD's device name stands for; with a core suffix only parts that have that core
    (STM32H7x5_CM4: H745 and H755, not the single-core H725, H735 and H7P5 the pattern also matches)."""
    pat, core = device_pattern(device)
    if pat is None or not root.is_dir():
        return []
    files = sorted(f for f in root.glob("STM32*.json") if pat.match(f.stem.upper()))
    if core:
        files = [f for f in files if any(c["name"].lower() == core for c in _chip(f)["cores"])]
    return files


def _core(chip: dict, core: str | None):
    cores = chip["cores"]
    if core:
        named = [c for c in cores if c["name"].lower() == core]
        if named:
            return named[0]
    return cores[0]


def for_device(device: str, root: Path = ROOT) -> dict:
    """{base: {"name", "irqs", "signals"}} where every matching chip that has a peripheral there puts each signal
    on the same line (a line's name may differ: TIM1_BRK on F103xB, TIM1_BRK_TIM9 on F103xG; the most detailed
    naming is kept, the one with the most lines and then the longest names); {} when none matches."""
    files = chips(device, root)
    if not files:
        return {}
    _, core = device_pattern(device)
    seen = []
    for f in files:
        c = _core(_chip(f), core)
        num = {i["name"]: i["number"] for i in c["interrupts"]}
        per = {}
        for p in c["peripherals"]:
            if p.get("address") is None or not p.get("interrupts"):
                continue
            sig = {i["signal"]: num[i["interrupt"]] for i in p["interrupts"] if i["interrupt"] in num}
            irqs = {i["interrupt"]: num[i["interrupt"]] for i in p["interrupts"] if i["interrupt"] in num}
            if sig:
                per[p["address"]] = {"name": p["name"], "irqs": irqs, "signals": sig}
        seen.append(per)
    out = {}
    for a in {a for s in seen for a in s}:        # a part without the peripheral says nothing against it
        vals = [s[a] for s in seen if a in s]
        if all(v["signals"] == vals[0]["signals"] for v in vals):    # each signal on the same line everywhere;
            out[a] = max(vals, key=lambda v: (len(v["irqs"]), sum(map(len, v["irqs"]))))   # names may differ
    return out


SECURE = "_S"     # TrustZone: X_S is the secure view's line, X the non-secure one's (RM0438: RTC 2, RTC_S 3)


def _non_secure(d: dict, svd_irqs: dict) -> dict:
    """ST files some non-secure blocks only under their secure line (L552 RTC at 0x40002800: RTC_S 3 alone).
    When every line ST gives the block is an X_S and the SVD declares, on the same block, that X_S with the same
    line and its twin X, the block is the non-secure view: X's line, as the SVD states, for X_S's.  Otherwise
    ST's data as it is."""
    twin = {}
    for iname, v in d["irqs"].items():
        named = [k for k, sv in svd_irqs.items() if sv == v and k.upper().endswith(SECURE)]
        plain = [k[: -len(SECURE)] for k in named if k[: -len(SECURE)] in svd_irqs]
        if not iname.upper().endswith(SECURE) or len(plain) != 1:
            return d
        twin[v] = (plain[0], svd_irqs[plain[0]])
    return {**d, "irqs": dict(twin.values()),
            "signals": {s: twin[v][1] for s, v in d["signals"].items()}}


def apply(svd: dict, root: Path = ROOT) -> int:
    """The interrupts of the SVD's peripherals from ST's data where it covers them (the per-signal lines go to
    "signals"), plus the SVD's own lines that ST gives to no other peripheral; a line ST files under another
    peripheral is the SVD's mistake (L0x3's LPUSART1 declares TIM22's).  The number of peripherals changed."""
    data = for_device(svd.get("name") or "", root)
    n = 0
    for p in svd["peripherals"].values():
        d = data.get(p["base"])
        if d:
            st_lines = set(d["irqs"].values())          # ST's own lines, the secure ones too, are not the SVD's to keep
            d = _non_secure(d, p["irqs"])
            others = {v for a, o in data.items() if a != p["base"] for v in o["irqs"].values()}
            keep = {k: v for k, v in p["irqs"].items()     # an SVD line ST gives to no other peripheral stays
                    if v not in others and v not in st_lines and v not in d["irqs"].values()}
            p["irqs"], p["signals"] = {**d["irqs"], **keep}, dict(d["signals"])
            n += 1
    return n
