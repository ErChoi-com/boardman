"""A chip's config: what a microcontroller is made of, in a file that someone can read, and the Renode platform that it gives.

boardman's own are data/renode/chips/configs/<chip>.jsonc. A project has its own beside its board, for instance:

    {
     "like": "nrf52840",                          // starts from that chip; only what differs is said
     "memory": {"ram": {"size": "0x20000"}},
     "blocks": {
      "saadc": {"reference_v": 0.61},             // another figure for one of boardman's models
      "pwm3": null,                               // a block that this chip hasn't got
      "temp": {"code": "MyThermometer.cs"},       // your own C# in place of boardman's, with the registers that are there
      "steps": {                                  // a block of your own, registers and all
       "code": "StepCounter.cs", "at": "0x40030000", "irq": 48,
       "tasks": {"START": "0x000"}, "events": {"FULL": "0x100"},
       "registers": {"COUNT": {"at": "0x504", "access": "r", "what": "steps so far"}}
      }
     }
    }

It is JSON with // comments, and a comma may follow the last entry. What each setting does, its unit and what it may be is in configs/settings.json, against which every config is
checked before anything is built. Hexadecimal numbers stand in quotes.

    python3 -I chip_config.py new nrf52840 pad.jsonc   # a config with every setting of that chip, its value now, unit and limits, as comments to start from
    python3 -I chip_config.py check pad.jsonc          # reads it and says what it gives, or what is wrong with it

No register file of the maker is needed: the shipped chips' layouts are in ../data/renode/chips. modelgen/nrf/build.py makes those from it, with assemble() here.
Standard library only, and no other module of the package: modelgen loads it by path.
"""
from __future__ import annotations

import copy
import difflib
import json
import re
import sys
from functools import cache
from pathlib import Path

CHIPS = Path(__file__).resolve().parents[1] / "data" / "renode" / "chips"
CONFIGS = CHIPS / "configs"
MODELS = CHIPS.parent
SUFFIX = ".jsonc"
ROOT = "Antmicro.Renode.Peripherals."
PAGE = 0x1000
TASKS, EVENTS, SHORTS, INTEN, REGISTERS = 0x000, 0x100, 0x200, 0x300, 0x300       # where a block of Nordic's kind has them
OWN = ("at", "irq", "registers", "tasks", "events", "shorts")           # what only a block without the maker's registers says


class Wrong(ValueError):
    """A config that can't be built: the message says where and why."""


@cache
def settings() -> dict:
    return json.loads((CONFIGS / "settings.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------- reading
def plain(text: str) -> str:
    """JSON out of JSON with // comments and commas before a closing bracket; every line stays where it is."""
    out = re.sub(r'("(?:\\.|[^"\\\n])*")|//[^\n]*', lambda m: m[1] or "", text)
    return re.sub(r'("(?:\\.|[^"\\\n])*")|,(\s*[}\]])', lambda m: m[1] or m[2], out)


def _once(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Wrong(f"{k!r} is there twice")
        out[k] = v
    return out


def raw(path) -> dict:
    """One config file as it stands; its `code` files as whole paths."""
    path = Path(path)
    if not path.is_file():
        raise Wrong(f"no chip config at {path}")
    try:
        d = json.loads(plain(path.read_text(encoding="utf-8")), object_pairs_hook=_once)
    except json.JSONDecodeError as e:
        raise Wrong(f"{path.name}, line {e.lineno}: {e.msg}") from None
    except Wrong as e:
        raise Wrong(f"{path.name}: {e}") from None
    if not isinstance(d, dict):
        raise Wrong(f"{path.name}: a chip config is {{...}}")
    _check(d, path.name)
    for name, b in (d.get("blocks") or {}).items():
        if b and "code" in b:
            b["code"] = str((path.parent / b["code"]).resolve())
            if not Path(b["code"]).is_file():
                raise Wrong(f"{path.name}: blocks.{name}.code: there is no {b['code']}")
    return d


def over(a, b):
    """b laid over a; null takes an entry away"""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return b
    out = {k: over(a[k], b[k]) if k in b and k in a else a.get(k, b.get(k)) for k in [*a, *(k for k in b if k not in a)]}
    return {k: v for k, v in out.items() if not (k in b and b[k] is None)}


def read(path, seen=()) -> dict:
    """The whole config: what it is like, with what it says laid over that. "from": boardman's own chip at the bottom, whose registers it has."""
    path = Path(path).resolve()
    if path in seen:
        raise Wrong(f"{path.name}: `like` goes round in a circle")
    d = raw(path)
    if "like" not in d:
        return {**d, "from": path.stem}
    like = str(d["like"])
    own = CONFIGS / f"{like.lower()}.jsonc"
    there = own if own.is_file() else path.parent / like
    if not there.is_file():
        raise Wrong(f"{path.name}: like: there is no chip {like!r}: boardman has {', '.join(shipped())}; or give the path of another config")
    base = read(there, (*seen, path))
    for name, b in (d.get("blocks") or {}).items():
        have = base["blocks"].get(name)
        if b is None and not have:
            raise Wrong(f"{path.name}: blocks.{name}: null takes a block out, and {like} has none of that name{_near(name, base['blocks'])}")
        if b and have and "svd" in have and (given := [k for k in OWN[2:] + ("at",) if k in b]):
            raise Wrong(f"{path.name}: blocks.{name}.{given[0]}: {like} has this block with the maker's registers. Name yours otherwise to add one, or leave {', '.join(given)} out")
        if b and not have and "svd" not in b and not {"code", "at"} <= set(b):
            raise Wrong(f"{path.name}: blocks.{name}: {like} has no such block{_near(name, base['blocks'])}. To add one of your own, give `code` and `at`")
    whole = over(base, {k: v for k, v in d.items() if k != "like"}) | ({"from": path.stem} if path.parent == CONFIGS else {})
    for name, b in whole["blocks"].items():
        _check_block(b, f"{path.name}: blocks.{name}", b.get("model"))
    return whole


def shipped() -> list[str]:
    return sorted(p.stem for p in CONFIGS.glob("*.jsonc"))


# ---------------------------------------------------------------------------- checking
def _near(word: str, known) -> str:
    like = difflib.get_close_matches(str(word), [str(k) for k in known], 1, 0.6)
    return f" (is {like[0]!r} meant?)" if like else ""


def _known(given: dict, known, where: str, what: str = "setting"):
    for k in given:
        if k not in known:
            raise Wrong(f"{where}: there is no {what} {k!r}{_near(k, known)}; there are {', '.join(known)}")


def number(v) -> int:
    return int(v, 16) if isinstance(v, str) else v


def _value(v, s: dict, where: str):
    """Whether a value is one that the setting takes."""
    kind, what = s.get("kind", "number"), f"{s['what']}{', in ' + s['unit'] if s.get('unit') else ''}"
    good = {"number": lambda: isinstance(v, (int, float)) and not isinstance(v, bool) and (not s.get("whole") or isinstance(v, int)),
            "address": lambda: isinstance(v, int) and not isinstance(v, bool) and v >= 0 or isinstance(v, str) and re.fullmatch(r"0x[0-9A-Fa-f]{1,8}", v),
            "text": lambda: isinstance(v, str), "block": lambda: isinstance(v, str), "yes or no": lambda: isinstance(v, bool), "list": lambda: isinstance(v, list),
            "map": lambda: isinstance(v, dict), "text or list": lambda: isinstance(v, (str, list))}[kind]()
    wants = {"number": "a whole number" if s.get("whole") else "a number", "address": 'a number, as "0x1000" or 4096', "text": "text in quotes", "block": "a block's name in quotes",
             "yes or no": "true or false", "list": "a list, [...]", "map": "{...}", "text or list": "a name or a list of names"}[kind]
    if not good:
        raise Wrong(f"{where} ({what}): {wants} is wanted, not {json.dumps(v)}")
    if kind == "number" and not s.get("least", v) <= v <= s.get("most", v) or v not in s.get("may_be", [v]):
        raise Wrong(f"{where} ({what}): {json.dumps(v)} isn't possible: {limits(s)}")


def limits(s: dict) -> str:
    """What a setting may be, in words; nothing for one that has no limits."""
    return " or ".join(map(str, s["may_be"])) if "may_be" in s else f"{s['least']} to {s['most']}" if "least" in s else ""


def _each(given: dict, known: dict, where: str, what: str = "setting"):
    _known(given, known, where, what)
    for k, v in given.items():
        if v is not None:
            _value(v, known[k], f"{where}.{k}" if where[-1:] != ":" else f"{where} {k}")


def _check(d: dict, file: str):
    """What one file says, by itself: names, kinds and limits. Blocks are checked again when it is known what they start from."""
    s = settings()
    _each(d, s["chip"], file + ":")
    for name, m in (d.get("memory") or {}).items():
        if m is not None:
            _value(m, {"what": "a memory", "kind": "map"}, f"{file}: memory.{name}")
            _each(m, s["memory"], f"{file}: memory.{name}")
    _each(d.get("io") or {}, s["io"], f"{file}: io")
    for name, b in (d.get("blocks") or {}).items():
        where = f"{file}: blocks.{name}"
        if not re.fullmatch(r"[a-z]\w*", name):
            raise Wrong(f"{where}: a block's name is small letters and digits, a letter first")
        if b is None:
            continue
        _value(b, {"what": "a block", "kind": "map"}, where)
        for k, v in b.items():
            if k in s["block"]:
                _value(v, s["block"][k], f"{where}.{k}")
        for r, v in (b.get("registers") or {}).items():
            _value(v, {"what": "a register", "kind": "map"}, f"{where}.registers.{r}")
            _each(v, s["register"], f"{where}.registers.{r}", "entry")
            if "at" not in v:
                raise Wrong(f"{where}.registers.{r}: `at` is missing: {s['register']['at']['what']}")
        for kind, low, high in (("tasks", TASKS, EVENTS), ("events", EVENTS, SHORTS)):
            for n, v in (b.get(kind) or {}).items():
                _value(v, {"what": "an offset", "kind": "address"}, f"{where}.{kind}.{n}")
                if number(v) % 4 or not low <= number(v) < (high if kind == "tasks" else EVENTS + 128):
                    raise Wrong(f"{where}.{kind}.{n}: {kind} are at {low:#x} to {(high if kind == 'tasks' else EVENTS + 128) - 4:#x}, in steps of 4, not at {v}")


def _check_block(b: dict, where: str, model: str | None):
    s = settings()
    if model is not None and model not in s["models"]:
        raise Wrong(f"{where}.model: there is no model {model!r}{_near(model, s['models'])}; for one of your own, give its file as `code`")
    own = s["models"][model]["settings"] if model else {}
    allowed = {**own, **s["block"]}
    for k in b:
        if k not in allowed:
            mine = ". Figures for your own code go in `settings`" if "code" in b else ""
            have = f"{where}: there is no setting {k!r}{_near(k, allowed)}; {model or 'a block of your own'} has {', '.join(own) or 'none of its own' if model else ', '.join(s['block'])}"
            raise Wrong(have + mine)
        if k in own:
            _value(b[k], own[k], f"{where}.{k}")
    if "code" not in b and (stray := [k for k in ("class", "settings", "arguments") if k in b]):
        raise Wrong(f"{where}.{stray[0]}: that is for `code` of your own, and this block has none")


# ---------------------------------------------------------------------------- C#
@cache
def _types(path: str, stamp: int) -> dict:
    """{class: (name for the platform file, constructor's arguments, what it is built on)} of a C# file's public classes."""
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", Path(path).read_text(encoding="utf-8-sig"), flags=re.S)
    out, space = {}, ""
    for m in re.finditer(r"\bnamespace\s+([\w.]+)|\bpublic\s+(?:sealed\s+|partial\s+|unsafe\s+)*class\s+(\w+)(?:\s*:\s*([\w.]+))?", text):
        if m[1]:
            space = m[1]
            continue
        made = re.search(rf"\bpublic\s+{m[2]}\s*\(([^)]*)\)", text)
        args = [a.split("=")[0].split()[-1] for a in (made[1].split(",") if made else ()) if a.strip()]
        out[m[2]] = (f"{space}.{m[2]}".removeprefix(ROOT), args, (m[3] or "").rsplit(".", 1)[-1])
    return out


def types(path) -> dict:
    return _types(str(path), Path(path).stat().st_mtime_ns)


@cache
def _ours() -> dict:
    return {c: t for f in MODELS.glob("Boardman*.cs") for c, t in types(f).items()}


def class_of(b: dict, where: str) -> tuple[str, list, bool]:
    """(the name that the platform file calls a block's class by, its constructor's arguments, whether it is `model` or built on it)"""
    if "code" not in b:
        name, args, _ = _ours()[b["model"]]
        return name, args, True
    have, file = types(b["code"]), Path(b["code"])
    if not have:
        raise Wrong(f"{where}.code: {file.name} has no public class")
    name = b.get("class") or (next(iter(have)) if len(have) == 1 else file.stem)
    if name not in have:
        raise Wrong(f"{where}.{'class' if 'class' in b else 'code'}: {file.name} has no public class {name}; it has {', '.join(have)}")
    if twice := set(have) & set(_ours()):
        raise Wrong(f"{where}.code: {file.name}: the class {min(twice)} is boardman's already: give yours another name")
    chain, at = {**_ours(), **have}, name
    while at in chain and at != b.get("model"):
        at = chain[at][2]
    return have[name][0], have[name][1], at == b.get("model") and "model" in b


def _named(path, one: dict, where: str):
    """A task, event or register that the code names and the config hasn't got would do nothing, without a word."""
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", Path(path).read_text(encoding="utf-8-sig"), flags=re.S)
    for call, kind, have in (("On", "task", one["tasks"]), ("Event", "event", one["events"]), ("Reg", "register", one["regs"]), ("Field", "register", one["regs"])):
        for name in re.findall(rf'\bregs\.{call}\(\s*"([^"]+)"', text):
            if name not in have:
                raise Wrong(f"{where}: {Path(path).name} uses the {kind} {name!r}, which this block hasn't got{_near(name, have)}; it has {', '.join(have) or 'none'}")


def faults(text: str, code: list) -> str | None:
    """What the compiler said of a project's own C# files, out of Renode's log: file, line and fault, or None."""
    text, out = text.replace("\\", "/"), []
    for f in code:
        for line, why in re.findall(re.escape(Path(f).as_posix()) + r"\((\d+),\d+\): error \w+: ([^\r\n]*)", text, re.I):
            out.append(f"{Path(f).name}, line {line}: {why.strip()}")
    return f"{', '.join(dict.fromkeys(Path(f).name for f in code))}: doesn't compile. " + "; ".join(list(dict.fromkeys(out))[:5]) if out else None


# ---------------------------------------------------------------------------- building
def layout(b: dict) -> dict:
    """The registers of a block that the config itself describes, in the form of the maker's (modelgen/nrf/layout.py). Interrupts are switched as in Nordic's blocks: INTEN,
    INTENSET and INTENCLR at 0x300 to 0x308, a bit for each event in the order of their addresses."""
    events = {n: number(v) for n, v in b.get("events", {}).items()}
    return {"base": number(b["at"]), "irq": b.get("irq"), "tasks": {n: number(v) for n, v in b.get("tasks", {}).items()}, "events": events,
            "shorts": b.get("shorts", {}), **({"shorts_at": SHORTS} if b.get("shorts") else {}),
            "regs": {n: [number(r["at"]), number(r.get("reset", 0)), r.get("access", "rw"), r.get("fields", {})] for n, r in b.get("registers", {}).items()},
            "ints": [{"bits": {n: (at - EVENTS) // 4 for n, at in events.items()}, "inten": INTEN, "set": INTEN + 4, "clr": INTEN + 8}] if events else []}


def _own_layout(name: str, b: dict, where: str, taken: dict) -> dict:
    one = layout(b)
    if one["base"] % PAGE:
        raise Wrong(f"{where}.at: {one['base']:#x}: a block starts at a multiple of {PAGE:#x}")
    if one["base"] in taken:
        raise Wrong(f"{where}.at: {one['base']:#x} is {taken[one['base']]}'s: choose another address, or take that block out with null")
    used = {INTEN: "INTEN", INTEN + 4: "INTENSET", INTEN + 8: "INTENCLR"} if b.get("events") else {}
    for n, r in one["regs"].items():
        if r[0] % 4 or not REGISTERS <= r[0] < PAGE:
            raise Wrong(f"{where}.registers.{n}.at: {r[0]:#x}: registers are at {REGISTERS:#x} to {PAGE - 4:#x}, in steps of 4")
        if r[0] in used:
            raise Wrong(f"{where}.registers.{n}.at: {r[0]:#x} is {used[r[0]]}'s already")
        used[r[0]] = n
        for f, at in r[3].items():
            if not (isinstance(at, list) and len(at) == 2 and all(isinstance(x, int) for x in at) and at[0] >= 0 < at[1] and sum(at) <= 32):
                raise Wrong(f"{where}.registers.{n}.fields.{f}: [first bit, how many bits] of 32 is wanted, not {json.dumps(at)}")
    for bit, pair in one["shorts"].items():
        if not (str(bit).isdigit() and int(bit) < 32 and isinstance(pair, list) and len(pair) == 2 and pair[0] in one["events"] and pair[1] in one["tasks"]):
            raise Wrong(f"{where}.shorts.{bit}: {{bit: [one of its events, one of its tasks]}} is wanted, not {json.dumps(pair)}")
    return one


def _merged(blocks: list, names: list) -> dict:
    """Two functions on one address that are on together (CLOCK and POWER): one block with the registers of both."""
    first = blocks[0]
    for i, b in enumerate(blocks[1:], 1):
        for k in ("tasks", "events", "regs", "shorts", "links"):
            if b.get(k):
                have = first.setdefault(k, {})
                have.update({f"{names[i]}.{n}" if n in have else n: v for n, v in b[k].items()})
        for mine, more in zip(first["ints"], b["ints"]):
            mine["bits"].update(more["bits"])
        first["ints"] += b["ints"][len(first["ints"]):]
    return first


def _words(v):
    """Hexadecimal text inside a setting as the number that it is."""
    if isinstance(v, dict):
        return {k: _words(x) for k, x in v.items()}
    return [_words(x) for x in v] if isinstance(v, list) else int(v, 16) if isinstance(v, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", v) else v


def _argument(name: str, v, s: dict | None) -> str:
    text = str(v).lower() if isinstance(v, bool) else v if s and s.get("kind") == "block" else json.dumps(v)
    return f"    {name}: {text}"


def assemble(config: dict, find, there: dict, renamed=None) -> tuple[dict, str, dict]:
    """(the blocks' registers and settings, the platform's text with {data} for where those are, the chip's entry for chip_platforms) of a whole config.
    find(name of the maker's block): its layout. there: {address: what the real chip has there}. renamed(layout, names): gives registers their older names; None where that is done."""
    models, blocks, text, of, code, taken = settings()["models"], {}, [], {}, [], {}
    for name, b in config["blocks"].items():
        where = f"{config['from']}: blocks.{name}" if "from" in config else f"blocks.{name}"
        kind, takes, kept = class_of(b, where)
        own = models[b["model"]]["settings"] if "model" in b else {}
        if "svd" in b:
            names = [b["svd"]] if isinstance(b["svd"], str) else list(b["svd"])
            one = copy.deepcopy(_merged([copy.deepcopy(find(n)) for n in names], names) if renamed else find(names[0]))
            if "names" in b and renamed:
                renamed(one, config["names"][b["names"]])
        else:
            names, one = [name.upper()], _own_layout(name, b, where, taken)
        if "svd" not in b:
            _named(b["code"], one, where)
        one["options"] = {k: _words(v) for k, v in b.items() if k in own and not own[k].get("argument") and k != "from"}
        one["options"] |= {k: v[0] if isinstance(v, list) else v for k, v in b.get("settings", {}).items()}
        for to, source in (b["from"] if "from" in own and "from" in b else {}).items():                     # factory copies of another block's reset values
            other = find(source.split(".")[0])
            one["options"].setdefault("values", {}).update(
                {r: other["regs"][r[len(to):]][1] for r in one["regs"] if r.startswith(to) and r[len(to):] in other["regs"]})
        one["irq"] = b.get("irq", one["irq"])
        blocks[names[0]] = one
        for extra in b.get("with", []):
            blocks[extra] = copy.deepcopy(find(extra))
            if "names" in b and renamed:
                renamed(blocks[extra], config["names"][b["names"]])
            blocks[extra]["options"] = one["options"]
        page = one["base"] - one["base"] % PAGE
        taken.setdefault(page, name)
        at = f"<{one['base'] + b['window'][0]:#x}, +{b['window'][1]:#x}>" if "window" in b else f"{one['base']:#x}"
        lines = [f"{name}: {kind} @ sysbus {at}"]
        lines += ['    data: "{data}"'] if "data" in takes else []
        lines += [f'    block: "{names[0]}"'] if "block" in takes else []            # the others find their blocks themselves
        for k, v in b.items():
            if k in own and own[k].get("argument"):
                if own[k].get("kind") == "block" and v not in config["blocks"]:
                    raise Wrong(f"{where}.{k}: there is no block {v!r}")
                if k in takes:
                    lines.append(_argument(k, v, own[k]))
        for k, v in b.get("arguments", {}).items():
            if k not in takes:
                raise Wrong(f"{where}.arguments.{k}: the constructor of {kind.rsplit('.', 1)[-1]} has no such argument{_near(k, takes)}; it has {', '.join(takes) or 'none'}")
            lines.append(_argument(k, v, None))
        if one["irq"] is not None:
            lines += [f"    IRQ{i or ''} -> nvic@{n}" for i, n in enumerate(one.get("irqs", [one["irq"]]))]
        text.append("\n".join(lines))
        if kept:                    # what boardman joins to the board: pins, buses, serial ports. Another class has to be built on the model for that
            of.setdefault(b["model"], {})[name] = b
        if "code" in b:
            code.append(b["code"])
    head = f"// {config['chip']}, made from its config ({config['from']}) by boardman. Don't edit."
    repl = "\n\n".join([config.get("head", head), *_core(config), *_memory(config), *text, *config.get("renode", [])]) + "\n"
    return blocks, repl, {**_about(config, of, there), **({"code": list(dict.fromkeys(code))} if code else {})}


def _core(c: dict) -> list[str]:
    bits = c.get("priority_bits", 3)
    return [f"nvic: IRQControllers.NVIC @ sysbus 0xE000E000\n    priorityMask: {0xFF & 0xFF << 8 - bits:#X}".replace("0X", "0x")
            + f"\n    systickFrequency: {c['clock_mhz'] * 1000000}\n    IRQ -> cpu@0",
            f"cpu: CPU.CortexM @ sysbus\n    cpuType: \"{c['core']}\"\n    nvic: nvic\n    PerformanceInMips: {c['mips']}"]


def _memory(c: dict) -> list[str]:
    out = []
    for name, m in c["memory"].items():
        if lack := [k for k in ("at", "size") if k not in m]:
            raise Wrong(f"{c['from']}: memory.{name}: `{lack[0]}` is missing: {settings()['memory'][lack[0]]['what']}")
        by = m.get("written_by")
        if by and by not in c["blocks"]:
            raise Wrong(f"{c['from']}: memory.{name}.written_by: there is no block {by!r}")
        at, size = (f"0x{number(m[k]):X}" for k in ("at", "size"))
        out.append("\n    ".join([f"{name}: Memory.{'BoardmanNrfFlash' if by else 'MappedMemory'} @ sysbus {at}", f"size: {size}", *([f"nvmc: {by}"] if by else [])]))
    return out


def _about(c: dict, of: dict, there: dict) -> dict:
    """The chip's entry in index.json"""
    saadc = of.get("BoardmanNrfSaadc", {})
    own = {number(b["at"]): n.upper() for n, b in c["blocks"].items() if "svd" not in b}
    return {
        "chip": c["chip"], "parts": c["parts"], "clock_hz": c["clock_mhz"] * 1000000, "mips": c["mips"],
        "radio": [*of.get("BoardmanNrfRadio", {})], "usb": [*of.get("BoardmanNrfUsbd", {})], "uarts": [*of.get("BoardmanNrfUart", {})], "ports": [*of.get("BoardmanNrfGpio", {})],
        "io": c["io"],
        "buses": {n: "i2c spi" if b.get("i2c", True) else "spi" for n, b in of.get("BoardmanNrfSerial", {}).items()},
        "wires": "Miscellaneous.BoardmanNrfWires",            # any pin can be any serial line: what parts hang on
        "adc": {"at": [*saadc][0], "pins": {f"P{p // 32}.{p % 32}": p for b in saadc.values() for p in b["pins"]}} if saadc else None,
        # where the chip has something, for what has no model here; unlisted: where Nordic's errata write to registers that are in no manual
        "unlisted": c["unlisted"],
        "blocks": {f"{at:#x}": n for at, n in sorted({**there, **own}.items())},
        **({"supply_v": c["supply_v"]} if "supply_v" in c else {})}


@cache
def known(chip: str) -> tuple[dict, dict]:
    """(the layouts of a shipped chip's blocks, {address: what the real chip has there})"""
    main = json.loads((CHIPS / f"{chip}.json").read_text(encoding="utf-8"))
    blocks = dict(main["blocks"])
    for f in main.get("parts", ()):
        blocks |= json.loads((CHIPS / f).read_text(encoding="utf-8"))["blocks"]
    there = json.loads((CHIPS / "index.json").read_text(encoding="utf-8"))[chip]["blocks"]
    return blocks, {int(a, 16): n for a, n in there.items()}


def build(path) -> tuple[dict, str, dict]:
    """assemble() of a config file, with the registers that boardman ships for the chip that it starts from."""
    config = read(path)
    layouts, there = known(config["from"])

    def find(name):
        if name not in layouts:
            raise Wrong(f"{Path(path).name}: boardman has no registers of {name} for {config['from']}: describe them here (at, registers ...), or build it with the maker's file "
                        f"(modelgen/nrf/build.py). It has {', '.join(sorted(layouts))}")
        return layouts[name]
    config["from"] = Path(path).name if Path(path).stem != config["from"] else config["from"]
    return assemble(config, find, there)


# ---------------------------------------------------------------------------- writing
def _say(s: dict) -> str:
    most = ", ".join(filter(None, (s.get("unit", ""), limits(s))))
    return f"// {most}: {s['what']}" if most else f"// {s['what']}"


def _lined(rows: list, indent: str) -> list[str]:
    """(text, comment) rows with their comments under each other, where the text isn't too long for that."""
    wide = max((len(t) for t, c in rows if c and len(t) <= 60), default=0)
    return [f"{indent}{t:{wide}}  {c}" if c else indent + t for t, c in rows]


def starter(chip: str) -> str:
    """A config to start from: every setting of a shipped chip with its value now, behind //."""
    if chip not in shipped():
        raise Wrong(f"there is no chip {chip!r}: boardman has {', '.join(shipped())}")
    c, s = read(CONFIGS / f"{chip}.jsonc"), settings()
    out = ["{", f' "like": "{chip}",', f' "chip": "{c["chip"]}",  // {s["chip"]["chip"]["what"]}', "",
           f" // What follows is the {c['chip']} as it is. Take the // from the front of a line to change what it says; what stays behind // stays as it is."]
    row = lambda k, v, d: (f"// {json.dumps(k)}: {json.dumps(v)},", _say(d))  # noqa: E731
    out += _lined([row(k, c.get(k, s["chip"][k].get("default", 3)), s["chip"][k]) for k in ("core", "clock_mhz", "mips", "priority_bits", "supply_v")], " ")
    out += [' "memory": {']
    for name, m in c["memory"].items():
        out += [f'  "{name}": {{', *_lined([row(k, v, s["memory"][k]) for k, v in m.items()], "   "), "  },"]
    out += [" },", ' "io": {', *_lined([row(k, v, s["io"][k]) for k, v in c["io"].items()], "  "), " },", ' "blocks": {',
            "  // null in place of {...} takes a block out. \"code\": \"Mine.cs\" in one puts your own C# in its place. A new one: see docs/chip-configs.md."]
    for name, b in c["blocks"].items():
        m = s["models"][b["model"]]
        rows = [row(k, b.get(k, d.get("default")), d) for k, d in m["settings"].items() if not d.get("argument") and (k in b or "default" in d)]
        out += [f'  "{name}": {{  // {m["what"]}', *_lined(rows, "   "), "  },"] if rows else [f'  "{name}": {{}},  // {m["what"]}']
    return "\n".join([*out, " }", "}"]) + "\n"


def main(argv) -> int:
    try:
        if argv[1:2] == ["new"] and len(argv) == 4:
            if Path(argv[3]).exists():
                raise Wrong(f"{argv[3]} is there already")
            Path(argv[3]).write_text(starter(argv[2]), encoding="utf-8", newline="\n")
        elif argv[1:2] == ["check"] and len(argv) == 3:
            config, (_, _, about) = read(argv[2]), build(argv[2])
            print(f"{config['chip']}, from {config['from']}: {config['core']} at {config['clock_mhz']} MHz, "
                  + ", ".join(f"{n} {number(m['size']) // 1024} KB" for n, m in config["memory"].items()))
            print(f"{len(config['blocks'])} blocks; of your own: " + (", ".join(f"{n} ({Path(b['code']).name})" for n, b in config["blocks"].items() if "code" in b) or "none"))
            print(f"on the board: ports {', '.join(about['ports'])}; serial {', '.join(about['uarts'])}; buses {', '.join(about['buses'])}; ADC {about['adc']['at'] if about['adc'] else 'none'}")
        else:
            print(__doc__)
            return 2
    except Wrong as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
