"""The core clock after reset, for the NVIC's SysTick: from the chip's reference manual (reset_clocks.json,
each value with the manual's own words, checked against the manual's text before it is used).

SysTick counts the core clock (CLKSOURCE = 1, as ST's HAL sets it). Renode's NVIC counts at its
systickFrequency, so HAL_Delay(1000) lasts 1000 * LOAD / systickFrequency seconds, with LOAD from the firmware's
idea of the clock. Unset, Renode's default makes the HAL tick far too fast (adc_proof.md). The reset clock is
right until the firmware changes clocks; a model whose RCC class takes the NVIC (Renode's STM32L0_RCC `systick`,
STM32H7_RCC and STM32WBA_RCC `nvic`) follows the firmware's clock changes too (svdrepl._build: core_refs, from classes.json nvic_params)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import stdata
from extilines import MANUALS

DATA = Path(__file__).parent / "reset_clocks.json"


@lru_cache(maxsize=None)
def _text(doc: str) -> str:
    p = MANUALS / f"{doc}.txt"
    return re.sub(r"\s+", " ", p.read_text(errors="replace")) if p.exists() else ""


def manual_of(device: str):
    """The one reference manual every part of this SVD's device that lists one names, or None."""
    names = set()
    for f in stdata.chips(device):
        rm = tuple(sorted(d["name"] for d in stdata._chip(f).get("docs", []) if d.get("type") == "reference_manual"))
        if rm:
            names.add(rm)
    return next(iter(names))[0] if len(names) == 1 and len(next(iter(names))) == 1 else None


def reset_clock(device: str, manual: str | None = None):
    """(hz, note) for the chip, or (None, why not). manual: the document to use when ST's data names none
    (familychips.json's reference_manual, with its source)."""
    doc = manual_of(device) or manual
    if doc is None:
        return None, "no reference manual named for this chip in ST's data"
    entry = json.loads(DATA.read_text()).get(doc)
    if entry is None:
        return None, f"no reset clock recorded for {doc}"
    text = _text(doc)
    if not text:
        return None, f"{entry['manual']} ({doc}) text not in dl/manuals"
    missing = [q for q in entry["quotes"] if re.sub(r"\s+", " ", q) not in text]
    if missing:
        return None, f"{entry['manual']} does not say {missing[0]!r}"
    return entry["hz"], f"the reset core clock, {entry['manual']}: " + "; ".join(f"'{q}'" for q in entry["quotes"])
