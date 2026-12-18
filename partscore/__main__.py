"""python -m partscore REQUIREMENTS [--config FILE ...] [--boards N] [--as-of DATE] [--json OUT] [--md OUT]"""
from __future__ import annotations

import argparse
import json
import sys

from .config import ConfigError, load_config
from .report import markdown
from .score import run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="partscore", description=__doc__)
    ap.add_argument("requirements")
    ap.add_argument("--config", action="append", default=[], help="config layer, merged in order over the built-ins")
    ap.add_argument("--boards", type=float)
    ap.add_argument("--as-of")
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    try:
        res = run(load_config(*a.config), a.requirements, boards=a.boards, as_of=a.as_of)
    except ConfigError as e:
        print(f"partscore: {e}", file=sys.stderr)
        return 1
    md = markdown(res)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, default=str)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(md)
    if not a.md:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
