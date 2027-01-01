"""Design files that an older KiCad wrote, read as if KiCad 10 had saved them.

The tools find their way in a schematic, a symbol library or a footprint by the text KiCad writes since version 8. KiCad 6
and 7 write the same things otherwise (names without quotes, two spaces for a tab), and KiCad 6 keeps the references of
all sheets in the root's file. files.read_text therefore gives such a file in today's form, converted by kicad-cli and kept
in a cache; the file itself is only changed when a tool writes it. Then all sheets of the project are brought forward at
once, as KiCad does at the first save: the references left in the root's old file would be lost otherwise. What was there
is kept in outputs/upgrade_backup/, and the tool's answer says so."""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import os
import re
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import sexpr as S
from .paths import project_root

# the first version written in today's form, by kind of file: KiCad 8's
FIRST = {".kicad_sch": 20231120, ".kicad_sym": 20231120, ".kicad_mod": 20240108, ".kicad_pcb": 20240108}
POWER_BY_VALUE = 20230221       # from this schematic format on a power symbol joins the net its value names
KEPT_DAYS, KEPT = 30, 400       # how long a converted file stays in the cache unused, and how many
TOLD: contextvars.ContextVar[list | None] = contextvars.ContextVar("brought_forward", default=None)     # [(file, its old version)]
_VERSION = re.compile(r"\(version\s+(\d+)\)")
_MEMORY: dict = {}              # {(file, its time and size, the root's): text in today's form}


def version(head: str) -> int:
    """The format version in a file's first lines; 0 where there is none."""
    m = _VERSION.search(head[:400])
    return int(m[1]) if m else 0


def is_older(path: Path, head: str) -> bool:
    """Was this file written in the form before KiCad 8's? head: its text, or the beginning of it."""
    return 0 < version(head) < FIRST.get(path.suffix, 0)


def _raw(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _head(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(400)
    except OSError:
        return ""


def _sheets(tree: list) -> list[tuple[str, str]]:
    """(uuid, file) of each sheet drawn on a sheet."""
    out = []
    for s in S.find(tree, "sheet"):
        props = {p[1]: p[2] for p in S.find(s, "property") if len(p) > 2}
        name, at = props.get("Sheetfile") or props.get("Sheet file"), S.first(s, "uuid")
        if name and at:
            out.append((str(at[1]), name))
    return out


def _project(path: Path) -> tuple[Path, dict[Path, list[str]], dict[Path, str]]:
    """(root, {sheet file: the places it is drawn at, as KiCad 6 names them: "/sheet/sheet"}, {sheet file: text})."""
    root, places, texts, below = project_root(path), {}, {}, {}

    def walk(f: Path, at: str, above: tuple):
        if f not in below:
            texts[f] = _raw(f) if f.is_file() else ""
            below[f] = _sheets(S.parse(texts[f])) if texts[f] else []
        places.setdefault(f, []).append(at)
        for uid, name in below[f]:
            child = Path(os.path.normpath(f.parent / name))
            if child not in above and len(above) < 20:
                walk(child, f"{at}/{uid}", (*above, child))
    walk(root, "", (root,))
    if path not in places:          # a sheet that the project beside it doesn't use stands for itself
        root, places, below = path, {}, {}
        walk(path, "", (path,))
    return root, places, texts


def _cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return Path(base or Path.home() / ".cache") / "boardman" / "older"


def _kicad(path: Path, text: str) -> str:
    """The text as kicad-cli saves it today."""
    from .cli import output, series
    key = hashlib.sha256(f"{series()}\0{path.suffix}\0{text}".encode()).hexdigest()
    kept = _cache_dir() / f"{key}{path.suffix}"
    try:
        out = kept.read_text(encoding="utf-8")
        os.utime(kept)
        return out
    except OSError:
        pass
    with tempfile.TemporaryDirectory(prefix="boardman_older_") as tmp:
        f = Path(tmp) / path.name
        kind = {".kicad_sch": "sch", ".kicad_pcb": "pcb", ".kicad_sym": "sym", ".kicad_mod": "fp", ".lib": "sym"}[path.suffix]
        if kind == "fp":
            f = Path(tmp) / "one.pretty" / path.name
            f.parent.mkdir()
        f.write_text(text, encoding="utf-8")
        to, more = f, []
        if path.suffix == ".lib":       # a KiCad 5 library: its descriptions are beside it, and what comes out is another file
            to = f.with_suffix(".kicad_sym")
            more = ["-o", str(to)]
            if path.with_suffix(".dcm").is_file():
                shutil.copyfile(path.with_suffix(".dcm"), f.with_suffix(".dcm"))
        try:
            output(kind, "upgrade", *more, str(f.parent if kind == "fp" else f), timeout=900)
            out = to.read_text(encoding="utf-8")
        except (RuntimeError, OSError) as e:
            raise ValueError(f"{path.name} was written by an older KiCad (format {version(text)}), and KiCad {series()} could not "
                             f"bring it to today's form: {e}") from e
        if is_older(path, out):
            raise ValueError(f"{path.name} was written by an older KiCad (format {version(text)}), and kicad-cli left it that way: open "
                             "it in KiCad and save it once")
    try:
        kept.parent.mkdir(parents=True, exist_ok=True)
        new = kept.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        new.write_text(out, encoding="utf-8")
        os.replace(new, kept)
        _tidy(kept.parent)
    except OSError:             # no room or no right to keep it: converted again next time
        pass
    return out


def _tidy(folder: Path) -> None:
    files = sorted(((f.stat().st_mtime, f) for f in folder.iterdir()), reverse=True)
    for n, (at, f) in enumerate(files):
        if n >= KEPT or time.time() - at > KEPT_DAYS * 86400:
            f.unlink(missing_ok=True)


def _uuid_of(text: str) -> str:
    """The file's own uuid. The first builds of KiCad 6 wrote none: then one that stays the same as long as the text does."""
    for s, e in S.top_level_blocks(text, "uuid"):
        return str(S.parse(text[s:e])[1])
    return str(uuid.uuid5(uuid.NAMESPACE_OID, text))


def _with_field(block: str, name: str, value: str) -> str:
    """A placed symbol's text with one field's value changed."""
    for s, e in S.top_level_blocks(block, "property"):
        m = re.match(r'\(property\s+("(?:[^"\\]|\\.)*")\s+("(?:[^"\\]|\\.)*")', block[s:e])
        if m and m[1] == S.q(name):
            return block[:s + m.start(2)] + S.q(value) + block[s + m.end(2):]
    return block


def _hidden_names(new: str) -> dict[str, str]:
    """{library symbol: the name of its hidden supply pin} of a sheet's power symbols."""
    out = {}
    for s, e in S.top_level_blocks(new, "lib_symbols"):
        for sym in S.find(S.parse(new[s:e]), "symbol"):
            pin = next(S.walk(sym, "pin"), None) if S.first(sym, "power") else None
            if pin and pin[1] == "power_in" and (S.first(pin, "hide") or [0, "no"])[1] == "yes":
                out[sym[1]] = S.first(pin, "name")[1]
    return out


def with_aliases(new: str, old: str) -> str:
    """new with the names for lists of bus members that old has: KiCad 10 keeps them in the project file, and kicad-cli, which converts a sheet
    alone, drops them. KiCad 10 still reads them on a sheet."""
    lost = [old[s:e] for s, e in S.top_level_blocks(old, "bus_alias")]
    if not lost or any(True for _ in S.top_level_blocks(new, "bus_alias")):
        return new
    at = next((e for _, e in S.top_level_blocks(new, "lib_symbols")), None) or new.rstrip().rfind(")")
    return new[:at] + "".join(f"\n\t{b}" for b in lost) + new[at:]


def _completed(new: str, old: str, root_uuid: str, project: str, places: list[str], top: dict, pages: dict) -> str:
    """A converted sheet with what kicad-cli leaves out, as it converts one file at a time. Of KiCad 6, whose root holds it for all sheets
    (top: {place/symbol: its entry there}): each part's reference and value and each sheet's page, for every place the sheet is drawn at. Of both: a
    value or footprint kept with the reference, and the net of a power symbol, which was its hidden pin's name and is now its value."""
    before = S.parse(old)
    kept = {str(S.first(s, "uuid")[1]): s for s in S.find(before, "symbol") if S.first(s, "uuid")}
    hidden = _hidden_names(new) if version(old) < POWER_BY_VALUE else {}
    done, pos = [], 0
    for s, e in sorted(x for head in ("symbol", "sheet") for x in S.top_level_blocks(new, head)):
        block, rows = new[s:e], []
        tree = S.parse(block)
        uid, part = str(S.first(tree, "uuid")[1]), tree[0] == "symbol"
        if part:
            mine = [top[f"{at}/{uid}"] for at in places if f"{at}/{uid}" in top] or \
                [p for i in S.find(kept.get(uid, []), "instances") for p in S.walk(i, "path")]
            for field, head in (("Value", "value"), ("Footprint", "footprint")):
                said = next((v[1] for p in mine if (v := S.first(p, head)) and v[1]), None)
                if said:
                    block = _with_field(block, field, said)
            name = (S.first(tree, "lib_name") or S.first(tree, "lib_id") or [0, ""])[1]
            if name in hidden:
                block = _with_field(block, "Value", hidden[name])
        if top:
            for a, b in reversed(list(S.top_level_blocks(block, "instances"))):
                block = block[:a].rstrip() + block[b:]
            own = next((p[2] for p in S.find(tree, "property") if p[1] == "Reference"), "?")
            for at in places:
                path = f"\t\t\t\t(path {S.q(f'/{root_uuid}{at}')}\n"
                if part:
                    row = top.get(f"{at}/{uid}", [])
                    ref, unit = S.first(row, "reference") or [0, own], S.first(row, "unit") or S.first(tree, "unit") or [0, "1"]
                    rows.append(f"{path}\t\t\t\t\t(reference {S.q(ref[1])})\n\t\t\t\t\t(unit {unit[1]})\n\t\t\t\t)\n")
                elif f"{at}/{uid}" in pages:
                    rows.append(f"{path}\t\t\t\t\t(page {S.q(pages[f'{at}/{uid}'])})\n\t\t\t\t)\n")
        if rows:
            block = f"{block[:-1].rstrip()}\n\t\t(instances\n\t\t\t(project {S.q(project)}\n{''.join(rows)}\t\t\t)\n\t\t)\n\t)"
        done += [new[pos:s], block]
        pos = e
    new = "".join(done) + new[pos:]
    for s, e in S.top_level_blocks(new, "uuid"):
        new = f'{new[:s]}(uuid "{_uuid_of(old)}"){new[e:]}'
        break
    if top and places == [""] and not any(True for _ in S.top_level_blocks(new, "sheet_instances")):
        at = next((s for s, _ in S.top_level_blocks(new, "embedded_fonts")), new.rstrip().rfind(")"))
        new = (new[:at].rstrip() + f'\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page {S.q(pages.get("/", "1"))})\n\t\t)\n\t)\n'
               + ("\t" if new[at] == "(" else "") + new[at:])
    return with_aliases(new, old)


def whole_project(path: Path) -> dict[Path, str]:
    """{sheet file: its text in today's form}, for every older sheet of the project that the sheet path belongs to."""
    root, places, texts = _project(path)
    old = [f for f in places if is_older(f, texts[f])]
    with ThreadPoolExecutor(min(4, len(old) or 1)) as pool:
        new = dict(zip(old, pool.map(lambda f: _kicad(f, texts[f]), old)))
    tree = S.parse(texts[root])
    top = {str(p[1]): p for p in S.find(S.first(tree, "symbol_instances") or [], "path")}
    pages = {str(p[1]).rstrip("/") or "/": S.first(p, "page")[1] for p in S.find(S.first(tree, "sheet_instances") or [], "path")}
    return {f: _completed(t, texts[f], _uuid_of(texts[root]), root.stem, places[f], top, pages) for f, t in new.items()}


def _stamp(path: Path) -> tuple:
    try:
        st = path.stat()
    except OSError:
        return ()
    return str(path), st.st_mtime_ns, st.st_size


def today(path: Path, text: str) -> str:
    """The text of an older file in today's form; a KiCad 5 symbol library (.lib) as today's library."""
    path = Path(os.path.realpath(path))
    key = (_stamp(path), _stamp(project_root(path)) if path.suffix == ".kicad_sch" else None)
    if key not in _MEMORY:
        if len(_MEMORY) > 200:
            _MEMORY.clear()
        if path.suffix == ".kicad_sch":
            for f, t in whole_project(path).items():
                _MEMORY[(_stamp(f), _stamp(project_root(f)))] = t
        else:
            _MEMORY[key] = _kicad(path, text)
    return _MEMORY[key]


def beside(path: Path) -> dict[Path, str]:
    """The other files to bring forward when path is written: {file: text}. Empty when path is no older schematic."""
    if path.suffix != ".kicad_sch" or not is_older(path, _head(path)):
        return {}
    return {f: t for f, t in whole_project(path).items() if f != path}


def keep(path: Path, data: bytes | None = None):
    """Before an older file is replaced by one in a newer form (data; None: KiCad is about to write it): a copy of it, and a word for
    the answer. Gives what to call after KiCad has written it: where the form came out the same, the copy and the word are taken back."""
    if path.suffix not in FIRST or not (was := version(_head(path))):
        return lambda: None
    if data is not None and version(data[:400].decode("utf-8", "replace")) <= was:
        return lambda: None
    folder = path.parent / "outputs" / "upgrade_backup" / f"format_{was}"
    copy, made = folder / path.name, False
    if not (copy.exists() and copy.read_bytes() == path.read_bytes()):
        new = [d for d in (folder, *folder.parents) if not d.exists()]
        folder.mkdir(parents=True, exist_ok=True)
        if copy.exists():
            copy = copy.with_name(f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
        shutil.copy2(path, copy)
        made = True
    told, word = TOLD.get(), (str(path), was, str(folder))
    if told is not None:
        told.append(word)

    def written():
        if version(_head(path)) != was:
            return
        if told is not None and word in told:
            told.remove(word)
        if made:
            copy.unlink(missing_ok=True)
            for d in new:
                with contextlib.suppress(OSError):      # something else is in it
                    d.rmdir()
    return written


def said(told: list) -> dict:
    """What a tool's answer says of the files it brought forward."""
    return {"files": sorted({Path(f).name for f, _, _ in told}), "from_format": sorted({v for _, v, _ in told}), "copies_in": sorted({d for _, _, d in told}),
            "note": "KiCad 10 writes these in a newer form, which the KiCad that they came from can't open; the copies are as they were"}
