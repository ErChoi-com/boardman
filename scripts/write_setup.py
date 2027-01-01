"""Writes what is said elsewhere about boardman's dependencies from dependencies.json: what README says is needed, the
groups and the whole table in docs/setup.md, requirements.txt and requirements-test.txt. Run it after a change to that file; tests/test_install.py checks that it was.

    python scripts/write_setup.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from install import Dependencies, short, size, sizes, system_names  # noqa: E402

START, END = "<!-- from dependencies.json, by scripts/write_setup.py -->", "<!-- end of what is written from dependencies.json -->"
GROUPS_START, GROUPS_END = "<!-- the groups, from dependencies.json, by scripts/write_setup.py -->", "<!-- end of the groups -->"
UBUNTU, WINDOWS = ("Linux", "x86_64", {"ID": "ubuntu", "VERSION_ID": "24.04", "ID_LIKE": "debian"}), ("Windows", "AMD64")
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


def usual(d: dict, *system) -> tuple[Dependencies, list[dict]]:
    deps = Dependencies(d, system_names(*system), {})
    return deps, deps.chosen([])


def in_readme(d: dict) -> str:
    """What the usual install takes, in a sentence."""
    (down, mb), (windows, _), kicad = sizes(usual(d, *UBUNTU)[1]), sizes(usual(d, *WINDOWS)[1]), [sizes([i for i in usual(d, *s)[1] if i["name"] == "kicad"])[0] for s in (UBUNTU, WINDOWS)]
    return (f"**Everyone needs** [KiCad 10](https://www.kicad.org), ngspice and a few Python packages. The script gets them: {size(round(down, -1))} to download on Ubuntu\n"
            f"({size(mb)} on the disk) and {size(windows)} on Windows, most of it KiCad ({size(round(kicad[0], -1))} and {size(round(kicad[1], -1))}).\n\n"
            "**Only some work needs** one of these. Boardman asks when yours first does, and installs it after your yes. Downloads on Ubuntu, and on Windows in brackets:\n\n"
            + "\n".join(f"- **{j['job']}:** {j['brings']}, {takes(d, j['items'], j.get('beside'))}" for j in d["jobs"])
            + f"\n\n**To work on boardman itself,** `python3 install.py dev` gets what its tests need: {takes(d, ['dev'])}.")


def takes(d: dict, items: list[str], beside: list[str] | None = None) -> str:
    """What these download on top of the usual install, and of what is there `beside` it, on both systems."""
    said = []
    for system in (UBUNTU, WINDOWS):
        deps, there = usual(d, *system)
        have = {"git", *(i["name"] for i in [*there, *(deps.chosen(beside) if beside else [])])}        # git: boardman came with it
        new = [i for i in deps.chosen(items) if i["name"] not in have]
        said.append(size(sizes(new)[0]) if all({"packages", "comes_with"} & set(i) or i.get("get") for i in new) else "Linux only")
    return f"{said[0]}{' more' if beside else ''} ({said[1]})"


def groups_table(d: dict) -> str:
    """What each group is for, and what it adds to the usual ones."""
    deps, there = usual(d, *UBUNTU)
    rows = ["| Group | Download | On the disk | For |", "|---|---|---|---|"]

    def row(names: str, items: list[dict], what: str):
        down, mb = sizes(items)
        rows.append(f"| {names} | {size(down)} | {size(mb)} | {what} |")
    default = [n for n, g in d["groups"].items() if g.get("default")]
    row(f"the usual: {', '.join(f'`{n}`' for n in default)}", there, "; ".join(d["groups"][n]["for"] for n in default))
    for name, g in d["groups"].items():
        if name not in default:
            row(f"`{name}`", [i for i in deps.chosen([name]) if i not in there], g["for"])
    return "\n".join(rows)


def whole_table(d: dict) -> str:
    rows = [f"| Name | Group | What | Needed for | Tested with | {' | '.join(SYSTEMS)} |", "|---|---|---|---|---|" + "---|" * len(SYSTEMS)]
    for name, i in d["items"].items():
        tested = " / ".join(dict.fromkeys(h["tested"] for n in SYSTEMS.values() if (h := on(i, n)) and "tested" in h))
        rows.append(f"| `{name}` | `{i['group']}` | {i['title']} | {i['for']} | {tested} | {' | '.join(way(i, n) for n in SYSTEMS.values())} |")
    return "\n".join(rows)


def between(text: str, new: str, start: str = START, end: str = END) -> str:
    head, _, rest = text.partition(start)
    _, _, tail = rest.partition(end)
    if not rest or end not in rest:
        raise SystemExit(f"no place for it: {start} ... {end}")
    return f"{head}{start}\n{new}\n{end}{tail}"


def texts(root: Path = ROOT) -> dict[Path, str]:
    """{file: what it should hold}"""
    d = json.loads((root / "dependencies.json").read_text(encoding="utf-8"))
    setup = between((root / "docs/setup.md").read_text(encoding="utf-8"), groups_table(d), GROUPS_START, GROUPS_END)
    out = {root / "README.md": between((root / "README.md").read_text(encoding="utf-8"), in_readme(d)), root / "docs/setup.md": between(setup, whole_table(d))}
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
