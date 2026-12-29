"""Shortcuts for circuits people know: which changes bake.py tries first. It works without them and gives the same kind of model,
checked the same way; with them it only finds it sooner. Nothing in bake.py, equations.py or logic.py imports this file."""
from __future__ import annotations

import re

SUPPLY = re.compile(r"n_+(\d+v\d*|v(cc|dd|bus|sys|bat|in|out)\w*)(_[0-9a-f]{8})?")


def rails(ck, todo: list) -> list:
    """A board falls apart well at its supplies, and seldom elsewhere: of the cuts, only those are tried, if there are any."""
    named = [t for t in todo if t[0] == "cut" and SUPPLY.fullmatch(t[1])]
    return named + [t for t in todo if t[0] != "cut"] if named else todo
