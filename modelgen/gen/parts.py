"""A generated chip in files of their own: the main chip (processor, interrupt controller, memory) in <chip>.repl, and each kind of block beside it (ADC, timers,
radio ...) in <chip>/<part>.repl, which the main file uses, with its registers in <chip>/<part>.json where the chip's are kept as data. Together they are the chip; where a part stands changes nothing about it.

    python3 -I parts.py <chip.repl>                    # says which parts the chip has, and which are inside the main file
    python3 -I parts.py <chip.repl> inside=ecb,ccm     # these in the main file, every other one outside
    python3 -I parts.py <chip.repl> inside=            # every one outside; inside=all: one file

The generators (../nrf/build.py, newchip.py, ../adc/build.py) write a chip this way and take the same `inside=`. A part is what shares a model: all timers of a chip are one part.
Where the model is boardman's own, the part has the name of its C# file (BoardmanNrfSaadc.cs: saadc). Standard library only.
"""
from __future__ import annotations

import json
import re
import sys
from functools import cache
from pathlib import Path

MODELS = Path(__file__).resolve().parents[2] / "kicad_mcp" / "data" / "renode"
MAIN = re.compile(r"(Memory|CPU)\.|IRQControllers\.(NVIC|CoreLevelInterruptor|PlatformLevelInterruptController)")
HEAD = re.compile(r"^(\w+)[ \t]*:(?:[ \t]*([A-Za-z_][\w.]*))?", re.M)
USES = re.compile(r'^using "\./(.+\.repl)"\n', re.M)


@cache
def homes() -> dict:
    """Class of boardman's -> the C# file that has it."""
    return {c: f.stem for f in MODELS.glob("Boardman*.cs") for c in re.findall(r"^    public .*?\bclass (\w+)", f.read_text(encoding="utf-8"), re.M)}


def part_of(kind: str) -> str | None:
    """The part that a block of this class belongs to, or None for the main chip."""
    if MAIN.match(kind):
        return None
    name = kind.rsplit(".", 1)[-1]
    name = homes().get(name, name)
    return (re.sub(r"^(Boardman(Nrf\d*)?|[A-Z]+\w*?\d\w*?_|STM32_?)(?=\w)", "", name) or name).lower()


def entries(text: str) -> list[tuple[str | None, str | None, str]]:
    """(name, class, its text with the comments above it) of each entry; the text before the first one has neither."""
    out = []
    for block in re.split(r"\n(?:[ \t]*\n)+", text.strip("\n")):
        m = HEAD.search(re.sub(r"^//.*$", "", block, flags=re.M))
        if m or not out or not block.startswith((" ", "\t")):
            out.append((m and m[1], m and m[2], block))
        else:                                       # an empty line inside an entry
            out[-1] = (*out[-1][:2], out[-1][2] + "\n\n" + block)
    return out


def names(text: str) -> list[str]:
    """The parts that a text has blocks of."""
    return sorted({p for _, kind, _ in entries(text) if kind and (p := part_of(kind))})


def split(text: str, chip: str, inside=()) -> tuple[str, dict[str, str]]:
    """(the main file, {part: the text of its file}). inside: the parts that stay in the main file, or "all"."""
    main, out, at = [], {}, {}
    for name, kind, block in entries(text):
        if kind:
            at[name] = part_of(kind)
        part = at.get(name)
        if part is None or inside == "all" or part in inside:
            main.append(block)
        else:
            out.setdefault(part, []).append(block)
    if inside != "all" and (unknown := set(inside) - set(at.values())):
        raise ValueError(f"{chip} has no part {', '.join(sorted(unknown))}; it has {', '.join(names(text))}")
    uses = "\n".join(f'using "./{chip}/{p}.repl"' for p in out)
    if uses:
        main.insert(1 if main and main[0].startswith("//") and not HEAD.search(re.sub(r"^//.*$", "", main[0], flags=re.M)) else 0, uses)
    return "\n\n".join(main) + "\n", {p: f"// Part of {chip}, used by ../{chip}.repl.\n\n" + "\n\n".join(b) + "\n" for p, b in out.items()}


def whole(path) -> str:
    """The chip's text in one piece, as if nothing were outside."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    parts = [re.sub(r"\A// Part of .*\n\n", "", (path.parent / f).read_text(encoding="utf-8")) for f in USES.findall(text)]
    return re.sub(r"\n{3,}", "\n\n", USES.sub("", text)).rstrip("\n") + "\n" + "".join("\n" + p for p in parts)


def write(path, text: str, inside=()) -> dict[str, str]:
    """Writes the chip, and takes away files of parts that are inside now; returns {part: text} of those outside."""
    path = Path(path)
    main, out = split(text, path.stem, inside)
    folder = path.parent / path.stem
    if folder.is_dir():
        for f in folder.glob("*.repl"):
            if f.stem not in out:
                f.unlink()
    if out:
        folder.mkdir(exist_ok=True)
    for part, t in out.items():
        (folder / f"{part}.repl").write_text(t, encoding="utf-8", newline="\n")
    path.write_text(main, encoding="utf-8", newline="\n")
    return out


def registers(path) -> dict:
    """The chip's register data in one piece: <chip>.json and the files that it names."""
    path = Path(path)
    d = json.loads(path.read_text(encoding="utf-8"))
    for f in d.pop("parts", ()):
        d["blocks"] |= json.loads((path.parent / f).read_text(encoding="utf-8"))["blocks"]
    return d


def write_registers(path, d: dict):
    """Writes <chip>.json, the registers of each part beside its .repl where that is outside. The .repl has to be there already."""
    path = Path(path)
    folder, at = path.parent / path.stem, {}
    for f in sorted(folder.glob("*.repl")):
        for base in re.findall(r"^\w+: \S+ @ sysbus <?(0x[0-9a-fA-F]+)", f.read_text(encoding="utf-8"), re.M):
            at[int(base, 16) & ~0xFFF] = f.stem         # blocks of one address are one part: whichever is switched on answers there
    files: dict = {None: {}}
    for n, b in d["blocks"].items():
        files.setdefault(at.get(b["base"] & ~0xFFF), {})[n] = b
    for f in folder.glob("*.json"):
        if f.stem not in files:
            f.unlink()
    for part, blocks in files.items():
        text = ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in d.items() if k != "blocks") + ",\n"
        if not part and len(files) > 1:
            text += '"parts": ' + json.dumps([f"{path.stem}/{p}.json" for p in files if p]) + ",\n"
        rows = ",\n".join(json.dumps(n) + ": " + json.dumps(b, separators=(",", ":")) for n, b in blocks.items())
        (folder / f"{part}.json" if part else path).write_text("{" + text + '"blocks": {\n' + rows + "\n}}\n", encoding="utf-8", newline="\n")


def chosen(argv: list) -> tuple[list, tuple | str]:
    """(the other arguments, what inside=... says)"""
    said = [a[len("inside="):] for a in argv if a.startswith("inside=")]
    return [a for a in argv if not a.startswith("inside=")], (said[-1] if said[-1] == "all" else tuple(filter(None, said[-1].split(",")))) if said else ()


def main(argv) -> int:
    (path, *_), inside = chosen(argv[1:])
    if len(argv) > 2:
        data = Path(path).with_suffix(".json")
        have = registers(data) if data.is_file() and '"blocks"' in data.read_text(encoding="utf-8") else None
        write(path, whole(path), inside)
        if have:
            write_registers(data, have)
    here = names(Path(path).read_text(encoding="utf-8"))
    for p in names(whole(path)):
        print(p, "inside" if p in here else "outside")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
