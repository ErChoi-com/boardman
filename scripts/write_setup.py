"""Writes what is said elsewhere about boardman's dependencies from dependencies.json: README's Setup table, the whole table in
docs/setup.md, requirements.txt and requirements-test.txt. Run it after a change to that file; tests/test_install.py checks that it was.

    python scripts/write_setup.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from install import short, size  # noqa: E402

START, END = "<!-- from dependencies.json, by scripts/write_setup.py -->", "<!-- end of what is written from dependencies.json -->"
SYSTEMS = {"Ubuntu, Debian": ("ubuntu", "debian", "linux-x86_64", "ubuntu-24.04-x86_64", "linux"), "Windows": ("windows",)}
WORDS = {"download": "the maker's download", "deb": "the maker's package", "git": "git", "pip": "pip", "venv": "pip", "run": "its own command", "copy": "a copy of KiCad's"}


def on(item: dict, names: tuple) -> dict | None:
    """The item as it is on one of these systems, or None."""
    by_system = item.get("on")
    own = next((by_system[n] for n in names if n in by_system), None) if by_system else {}
    return None if own is None or not set(item.get("only", names)) & set(names) else {**item, **own}


def way(item: dict, names: tuple) -> str:
    """How it gets onto such a system, in a few words."""
    here = on(item, names)
    if here is None or not {"get", "comes_with", "packages"} & set(here):
        return "-"
    if "comes_with" in here:
        return f"comes with {here['comes_with']}"
    if "packages" in here:
        return "pip"
    said = []
    for g in here["get"]:
        for kind, what in g.items():
            if kind in ("apt", "choco", "brew"):
                said.append(f"{kind}: {' '.join(what)}")
            elif kind == "winget":
                said.append(f"winget: {what}")
            elif kind in WORDS and WORDS[kind] not in said and not (kind == "pip" and "venv" in g):
                said.append(WORDS[kind])
    only_ubuntu = "ubuntu" in names and "ubuntu" in item.get("on", {}) and "debian" not in item["on"]
    return ", or ".join(said) + (" (Ubuntu only)" if only_ubuntu else "")


def groups_table(d: dict) -> str:
    rows = ["| Group | Size on Ubuntu | For | Has (tested with) |", "|---|---|---|---|"]
    for name, g in d["groups"].items():
        items = [i for i in d["items"].values() if i["group"] == name]
        mb = sum((on(i, SYSTEMS["Ubuntu, Debian"]) or {}).get("mb", 0) for i in items)
        has = ", ".join(short(i) + (f" ({i['tested']})" if "tested" in i else "") for i in items)
        rows.append(f"| `{name}`{' (usual)' if g.get('default') else ''} | {size(mb)} | {g['for']} | {has} |")
    return "\n".join(rows)


def whole_table(d: dict) -> str:
    rows = [f"| Name | What | Needed for | Tested with | {' | '.join(SYSTEMS)} |", "|---|---|---|---|" + "---|" * len(SYSTEMS)]
    for name, i in d["items"].items():
        tested = " / ".join(dict.fromkeys(h["tested"] for n in SYSTEMS.values() if (h := on(i, n)) and "tested" in h))
        rows.append(f"| `{name}` | {i['title']} | {i['for']} | {tested} | {' | '.join(way(i, n) for n in SYSTEMS.values())} |")
    return "\n".join(rows)


def between(text: str, new: str) -> str:
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    if not rest or END not in rest:
        raise SystemExit(f"no place for the table: {START} ... {END}")
    return f"{head}{START}\n{new}\n{END}{tail}"


def texts(root: Path = ROOT) -> dict[Path, str]:
    """{file: what it should hold}"""
    d = json.loads((root / "dependencies.json").read_text(encoding="utf-8"))
    out = {root / name: between((root / name).read_text(encoding="utf-8"), table(d))
           for name, table in (("README.md", groups_table), ("docs/setup.md", whole_table))}
    written = "# Written from dependencies.json by scripts/write_setup.py: change it there\n"
    before = ""
    for i in d["items"].values():
        if "requirements" in i:
            out[root / i["requirements"]] = written + before + "\n".join(i["packages"]) + "\n"
            before = f"-r {i['requirements']}\n"
    return out


if __name__ == "__main__":
    for file, text in texts().items():
        file.write_text(text, encoding="utf-8", newline="\n")
        print(file.relative_to(ROOT))
