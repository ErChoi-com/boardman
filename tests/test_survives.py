"""What the user keeps outlives a kill, a full disk, a file another program holds and two servers at once.

Uses the templates of quality/failures.py and threads.py. Every design file is written by kicad_mcp/kicad/files.py;
KiCad writes boards and footprints itself, which the templates can't see, so those are looked at through a second name
of the old file.
"""
from __future__ import annotations

import ast
import contextlib
import json
import os
import stat
from pathlib import Path

import pytest

from quality import failures as F
from quality import properties as P
from quality import threads as T

from kicad_mcp.kicad import files


def _rnd(rng):
    return f"{rng.randrange(16 ** 8):08x}"


def _save_sheet(folder, x):
    from kicad_mcp.sch.schematic import Sch
    p = folder / "t.kicad_sch"
    p.touch()
    sch = Sch(str(p))
    sch.text = f"(kicad_sch (uuid {x}))"
    sch.save()


def _save_colours(folder, x):
    from kicad_mcp.pcb.pcb_more import _write_pro
    (folder / "t.kicad_pro").touch()
    _write_pro(folder / "t.kicad_pcb", {"net_settings": {"net_colors": {"GND": x}}})


def _save_rule(folder, x):
    from kicad_mcp.pcb.rules import set_custom_rules
    set_custom_rules(str(folder / "t.kicad_pcb"), f'(rule "r{x}" (constraint clearance (min 0.2mm)))', append=False)


def _save_library(folder, x):
    from kicad_mcp.lib._libedit import write
    write(folder / "t.kicad_sym", f'(kicad_symbol_lib (symbol "S{x}"))')


def _save_style(folder, x):
    from kicad_mcp.sch.style import set_schematic_style
    set_schematic_style(str(folder), {"clearance": int(x, 16) % 50})


SAVES = {"schematic": (_save_sheet, "t.kicad_sch"), "net colours": (_save_colours, "t.kicad_pro"),
         "rules": (_save_rule, "t.kicad_dru"), "symbol library": (_save_library, "t.kicad_sym"),
         "style": (_save_style, "kicad_mcp_style.json")}


@pytest.mark.parametrize("what", SAVES)
def test_a_design_file_is_the_old_or_the_new_one(what):
    """Fails if a design file is emptied and then written: a kill, a full disk or a file held open in between left an
    empty or half one (Sch.save and _write_pro did)."""
    save, name = SAVES[what]
    F.survives_faults(save, lambda folder: (folder / name).read_text(encoding="utf-8"),
                      lambda rng: (_rnd(rng), _rnd(rng)), seeds=range(3))


def test_every_design_file_is_written_by_the_one_writer(work):
    """Fails when a module writes a file of its own accord again: each such line is to go through kicad/files.py, or is
    named here with what it writes (a file made for this run, never the user's design)."""
    own = {("checks", "copper_check"): "a copy of the board", ("checks", "design_check"): "the record of what was checked",
           ("checks", "simulate"): "a job for its worker", ("design", "batch"): "a backup beside the sheet",
           ("design", "checkpoints"): "the copies of a checkpoint", ("explore", "explore_core"): "copies and jobs",
           ("kicad", "_fill_worker"): "KiCad's own save",
           ("kicad", "files"): "the writer", ("kicad", "older"): "copies for KiCad's converter, and the older file kept beside the new one",
           ("kicad", "workers"): "a job for a process of its own", ("kicad", "lib_config"): "a settings folder of our own",
           ("lib", "footprint_editor"): "KiCad's own save", ("lib", "pcm"): "an unpacked plugin",
           ("output", "cost"): "the price record, swapped in under its own lock",
           ("output", "exports"): "outputs and backups", ("output", "fab"): "the order package",
           ("output", "part_ranking"): "a table for the ranking", ("pcb", "layout_seeds"): "a job for its workers",
               ("pcb", "pcb_models_stackup"): "a new 3D model",
           ("pcb", "pcb_more"): "KiCad's own save", ("pcb", "specctra"): "a router session",
           ("sch", "nets_kept"): "a copy for KiCad to read", ("sch", "project_nets"): "a copy of the sheets for KiCad to read"}
    writers = {"write_text", "write_bytes", "copyfile", "copy2", "SaveBoard", "FootprintSave"}
    pkg, seen = Path(files.__file__).parents[1], set()
    for folder in ("kicad", "sch", "pcb", "lib", "checks", "output", "design", "explore"):
        for p in (pkg / folder).glob("*.py"):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(n, ast.Call) and (isinstance(n.func, ast.Attribute) and n.func.attr in writers or
                                                ast.unparse(n.func) == "shutil.copy" or
                                                ast.unparse(n.func) in ("open", "os.fdopen") and
                                                len(n.args) > 1 and set(str(getattr(n.args[1], "value", ""))) & set("wax")):
                    seen.add((folder, p.stem))
    assert seen == set(own), f"new: {sorted(seen - set(own))}; no longer needed here: {sorted(set(own) - seen)}"


def test_a_board_and_a_footprint_are_swapped_in_by_kicad(work):
    """Fails if this KiCad writes a board or footprint over the old one: the old file's second name would then show the
    new content, and a crash halfway would leave neither."""
    import pcbnew
    from kicad_mcp.app import load, load_footprint, save
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.sch_project_more import copy_library_footprint
    pcb = create_project(str(work / "p"), "t")["board"]
    b = load(pcb)
    lib = Path(copy_library_footprint("Resistor_SMD:R_0603_1608Metric", pcb, "a", "R")["path"]).parent
    fp = pcbnew.FootprintLoad(str(lib), "R")
    for p, again in ((Path(pcb), lambda: (b.Add(load_footprint("Resistor_SMD:R_0402_1005Metric", work / "p")), save(b, pcb))),
                     (lib / "R.kicad_mod", lambda: (fp.SetLibDescription("changed"), pcbnew.FootprintSave(str(lib), fp)))):
        old, kept = p.read_bytes(), work / f"{p.name}.old"
        os.link(p, kept)
        again()
        assert p.read_bytes() != old and kept.read_bytes() == old, p


def test_a_board_kicad_could_not_save_is_an_error(work):
    """Fails if KiCad's answer to a save is not looked at: a board lost to a full disk was reported as saved."""
    from kicad_mcp.app import load
    from kicad_mcp.design.project import create_project
    b = load(create_project(str(work / "p"), "t")["board"])
    with pytest.raises(OSError):
        files.save_board(b, work / "no such folder" / "t.kicad_pcb", skip_settings=True)


def test_a_file_another_program_holds_is_left_alone_and_said(work, monkeypatch):
    """Windows refuses to replace a file that KiCad has open. Fails if the error is a bare one, the old file is touched,
    or the new one is left lying about."""
    p = work / "t.kicad_sch"
    p.write_text("(kicad_sch old)", encoding="utf-8")

    def held(src, dst):
        raise PermissionError(13, "Access is denied", str(src))
    monkeypatch.setattr(files, "_WAIT_S", 0)
    monkeypatch.setattr(files, "_OPEN_REFUSES", True)
    monkeypatch.setattr(files.os, "replace", held)
    with pytest.raises(PermissionError, match="another program has the file open"):
        files.write_text(p, "(kicad_sch new)")
    assert p.read_text(encoding="utf-8") == "(kicad_sch old)" and [q.name for q in work.iterdir()] == [p.name]


def test_a_place_that_refuses_the_swap_is_written_in_place(work, monkeypatch):
    """A file mounted by itself into a container (EBUSY), another's file in a shared folder with the sticky bit (EPERM), a mount that refuses chmod, a
    folder that takes no new file; with a disk that fills up while it is written. Catches: 'Device or resource busy' or 'KiCad?' where writing in place
    works, a longer old text's end left behind, half a file left after a full disk, the temporary file left lying about."""
    import errno
    swap, change, start, sync = os.replace, os.chmod, open, os.fsync
    p = work / "t.kicad_sch"

    def write(c):
        p.write_bytes(c["old"])
        full = [c["full"]]

        def refuse(*a, **k):
            raise OSError(c["errno"], os.strerror(c["errno"]))

        def opened(f, mode="r", *a, **k):
            return refuse() if "x" in mode and c["what"] == "folder" else start(f, mode, *a, **k)

        def synced(fd):
            if full[0] and os.path.sameopenfile(fd, other.fileno()):
                full[0] = False
                raise OSError(errno.ENOSPC, "No space left on device")
            return sync(fd)
        with start(p, "rb") as other, monkeypatch.context() as m:
            m.setattr(files, "_OPEN_REFUSES", False)
            m.setattr(files, "open", opened, raising=False)
            m.setattr(files.os, "fsync", synced)
            m.setattr(files.os, "replace", refuse if c["what"] == "swap" else swap)
            m.setattr(files.os, "chmod", refuse if c["what"] == "chmod" else change)
            try:
                files.write_bytes(p, c["new"])
                said = None
            except OSError as e:
                said = e.errno
        return said, p.read_bytes(), [q.name for q in work.iterdir()]

    def gen(rng):
        what = rng.choice(["swap", "chmod", "folder"])
        return {"what": what, "errno": rng.choice([errno.EBUSY, errno.EPERM, errno.EACCES] if what == "swap" else [errno.EPERM] if what == "chmod" else [errno.EACCES]),
                "full": what != "chmod" and rng.random() < 0.3, "old": rng.randbytes(rng.randint(0, 5000)), "new": rng.randbytes(rng.randint(0, 5000))}
    P.postcondition(write, gen, lambda c, out: out == ((errno.ENOSPC, c["old"], [p.name]) if c["full"] else (None, c["new"], [p.name])), seeds=range(120))


@pytest.mark.parametrize("back", [True, False])
def test_writing_in_place_that_is_stopped_loses_nothing(work, monkeypatch, back):
    """Catches: Ctrl-C between the write and the cut leaving the file half new; and, where putting back fails as well, the temporary file with the whole
    new text deleted, so neither version is left, or the answer not saying where it is."""
    import errno
    p, sync, calls = work / "t.kicad_sch", os.fsync, []
    p.write_bytes(b"old" * 900)

    def refuse(*a):
        raise OSError(errno.EBUSY, "Device or resource busy")

    def synced(fd):
        calls.append(fd)
        if len(calls) == 2:         # 1: the temporary file, 2: in place, 3: putting back
            raise KeyboardInterrupt
        if len(calls) == 3 and not back:
            raise OSError(errno.EIO, "Input/output error")
        sync(fd)
    monkeypatch.setattr(files.os, "replace", refuse)
    monkeypatch.setattr(files.os, "fsync", synced)
    with pytest.raises(KeyboardInterrupt if back else files.HalfWritten) as e:
        files.write_bytes(p, b"new")
    beside = [q for q in work.iterdir() if q != p]
    if back:
        assert p.read_bytes() == b"old" * 900 and not beside
    else:
        assert [q.read_bytes() for q in beside] == [b"new"] and beside[0].name in str(e.value)


def test_a_long_name_in_any_script_and_text_with_its_line_ends(work):
    """Catches: a name of 78 Japanese characters refused as too long, since the temporary one was cut by characters; CR CR LF where the text already
    ends its lines as the file does."""
    def save(c):
        p = work / c["name"]
        p.write_bytes(("a" + c["end"]).encode())
        files.write_text(p, c["text"])
        got = p.read_bytes()
        p.unlink()
        return got.decode()

    def gen(rng):
        name = "".join(rng.choice(["a", "é", "板", "基"]) for _ in range(300)).encode()[:rng.randint(1, 245)].decode("utf-8", "ignore") or "x"
        return {"name": name + ".kicad_sch"[:255 - len(name.encode())], "end": rng.choice(["\n", "\r\n"]), "text": "".join(rng.choice(["x", "\n", "\r\n"]) for _ in range(20))}
    P.matches_reference(save, lambda c: c["text"].replace("\r\n", "\n").replace("\n", "\r\n") if c["end"] == "\r\n" else c["text"], gen, seeds=range(80))


def test_a_file_keeps_its_permissions_line_ends_and_link(work):
    """Fails if swapping the file in gives it the rights of a new one, turns CRLF into LF, or puts a file where a link
    was."""
    def save(case):
        mode, crlf, linked, text = case
        real, end = work / "real.kicad_sch", "\r\n" if crlf else "\n"
        real.unlink(missing_ok=True)
        real.write_bytes(("(old" + end + ")").encode())
        os.chmod(real, mode)
        p = work / "link.kicad_sch"
        p.unlink(missing_ok=True)
        if linked:
            p.symlink_to(real)
        files.write_text(p if linked else real, text)
        return real.read_bytes().decode(), stat.S_IMODE(real.stat().st_mode), p.is_symlink()

    posix = os.name != "nt"         # Windows knows only read-only, and its links need a right of their own
    P.matches_reference(save, lambda c: (c[3].replace("\n", "\r\n" if c[1] else "\n"), c[0], c[2]),
                        lambda rng: (rng.choice([0o600, 0o640, 0o664, 0o755]) if posix else 0o666, rng.random() < 0.5,
                                     posix and rng.random() < 0.5, f"(new {_rnd(rng)}\n)\n"), seeds=range(20))


def test_held_back_writes_come_all_at_the_end_or_not_at_all(work):
    """Fails if a write inside held_back reaches the disk before the end or after an error, or if what reads the file in
    between gets the old text."""
    p = work / "t.kicad_sch"
    p.write_text("a", encoding="utf-8")
    with pytest.raises(ZeroDivisionError):
        with files.held_back():
            files.write_text(p, "b")
            assert files.read_text(p) == "b" and p.read_text(encoding="utf-8") == "a"
            1 / 0
    assert files.read_text(p) == p.read_text(encoding="utf-8") == "a"
    with files.held_back():
        with files.held_back():
            files.write_text(p, "c")
        assert p.read_text(encoding="utf-8") == "a"
    assert p.read_text(encoding="utf-8") == "c"


def test_blocks_of_held_back_writes_behave_like_a_ledger(work, monkeypatch):
    """Random writes to three files in blocks inside blocks, some of which fail and are caught, with a disk that may refuse the n-th swap at the end; against
    a plain model with dicts. Catches: the half-done writes of an inner block kept after its error, the first of several files left changed when a later
    one can't be written, a file made by a failed block left behind."""
    names = ("a", "b", "c")

    def steps(rng, depth=0):
        return [("block", steps(rng, depth + 1), rng.random() < 0.4) if depth < 3 and rng.random() < 0.4 else ("write", rng.choice(names), rng.randbytes(4)) for _ in range(rng.randint(1, 4))]

    def run(todo, write, block):
        for step in todo:
            if step[0] == "write":
                write(step[1], step[2])
            else:
                try:
                    with block():
                        run(step[1], write, block)
                        if step[2]:
                            raise KeyError("half way")
                except KeyError:
                    pass

    def real(c):
        for n in names:
            (work / n).unlink(missing_ok=True)
        for n, data in c["there"].items():
            (work / n).write_bytes(data)
        left, swap = [c["refused"]], files._swap

        def counted(path, data):
            left[0] -= 1
            if left[0] == 0:
                raise OSError(28, "No space left on device")
            swap(path, data)
        with monkeypatch.context() as m:
            m.setattr(files, "_swap", counted)
            try:
                with files.held_back():
                    run(c["steps"], lambda n, d: files.write_bytes(work / n, d), files.held_back)
                failed = False
            except OSError:
                failed = True
        return failed, {p.name: p.read_bytes() for p in work.iterdir()}

    def model(c):
        stack = [{}]

        @contextlib.contextmanager
        def block():
            stack.append(dict(stack[-1]))
            try:
                yield
            except KeyError:
                stack.pop()
                raise
            top = stack.pop()
            stack[-1] = top
        run(c["steps"], lambda n, d: stack[-1].__setitem__(n, d), block)
        failed = 0 < c["refused"] <= len(stack[0])
        return failed, c["there"] if failed else {**c["there"], **stack[0]}
    P.matches_reference(real, model, lambda rng: {"there": {n: rng.randbytes(3) for n in names if rng.random() < 0.6}, "steps": steps(rng), "refused": rng.choice([0, 0, 1, 2, 3])}, seeds=range(150))


def test_assigning_a_drawing_sheet_keeps_the_project_file_whole(work):
    """Fails if the .kicad_pro is emptied before its new text is on the disk, or an error is hidden: a project file
    cut short loses the design rules and net classes."""
    from kicad_mcp.output import drawing_sheet as DS

    sheets = ["a.kicad_wks", "b.kicad_wks"]
    for name in sheets:         # outside the folder where things go wrong: only the project file is under test
        (work / name).write_text("(kicad_wks (version 20231118) (generator pl_editor))\n", encoding="utf-8")

    def save(folder, sheet):
        pro = folder / "t.kicad_pro"
        if not pro.exists():
            pro.write_text(json.dumps({"net_settings": {"classes": [{"name": "Default"}]}}), encoding="utf-8")
        DS.assign_drawing_sheet(str(pro), str(work / sheet))

    def load(folder):
        data = json.loads((folder / "t.kicad_pro").read_text(encoding="utf-8"))
        assert data["net_settings"] == {"classes": [{"name": "Default"}]}
        return data["schematic"]["page_layout_descr_file"]

    F.survives_faults(save, load, lambda rng: tuple(rng.sample(sheets, 2)))


def _record(store, part, price):
    from kicad_mcp.output import cost as C
    C.record_price(part, "lcsc", [[1, price]], "a product page", store=str(store))


def _prices(store):
    from kicad_mcp.output import cost as C
    return {part: C.lookup_price(part, store=str(store))["found"][0]["unit_price"]
            for part in json.loads(store.read_text(encoding="utf-8"))}


def test_the_price_record_survives_a_save_that_breaks_off(monkeypatch):
    """Fails if the price file is rewritten in place, so a kill or a full disk loses every price, or if saving one
    part drops another. record_price writes its new file through a descriptor, which the template can't see:
    here the same calls open it by name."""
    from kicad_mcp.output import cost as C

    def mkstemp(dir, prefix, suffix):       # noqa: A002  (tempfile's own argument names)
        path = str(dir / f"{prefix}new{suffix}")
        return path, path
    monkeypatch.setattr(C.tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(C.os, "fdopen", lambda path, *a, **k: open(path, *a, **k))

    def save(folder, price):
        store = folder / "prices.json"
        if not store.exists():
            _record(store, "C2", 0.25)
        _record(store, "C1", price)

    def load(folder):
        prices = _prices(folder / "prices.json")
        assert prices["C2"] == 0.25
        return prices

    F.survives_faults(save, load, lambda rng: (rng.randint(1, 50) / 100, rng.randint(51, 99) / 100))


def test_two_servers_recording_prices_lose_none(work):
    """Fails if a price is read, changed and written back without the lock: two at once would keep only one."""
    stores = iter(range(10**6))

    def new_store():
        d = work / f"s{next(stores)}"
        d.mkdir()
        return d / "prices.json"

    T.safe_under_threads(new_store, lambda store, part, inside: _record(store, part, 0.5),
                         lambda rng: [f"C{n}" for n in rng.sample(range(100), 4)],
                         holds=lambda store, parts, _: _prices(store) == dict.fromkeys(parts, 0.5),
                         seeds=range(6), timeout=60)


def test_a_symbol_library_is_searched_once(monkeypatch):
    """Fails if each symbol looked up scans the whole library again, as it did until e4863ab: a test that looks
    up every derived symbol then ran past CI's 10 minutes on Windows."""
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.kicad import sexpr as S

    def use(names, counted):
        lib = "(kicad_symbol_lib\n" + "".join(f'\t(symbol "{n}"\n\t)\n' for n in sorted(set(names))) + ")\n"
        SC._lib_index.cache_clear()
        blocks, scan = S.top_level_blocks, counted(lambda text, head: list(blocks(text, head)))
        monkeypatch.setattr(S, "top_level_blocks", scan)
        try:
            for n in names:
                assert SC._lib_block(lib, n).startswith(f'(symbol "{n}"')
        finally:
            monkeypatch.setattr(S, "top_level_blocks", blocks)
            SC._lib_index.cache_clear()

    F.calls_at_most(use, lambda rng: [f"P{rng.randint(0, 5)}" for _ in range(8)], seeds=range(30))
