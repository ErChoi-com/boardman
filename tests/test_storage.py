"""A design file is written whole or not at all, and an operation that fails (or is a dry run) leaves
every file of the project byte for byte as it was, whichever tools it used and wherever it failed.

Five faults made it worth stating: a board save that failed was reported as done, a failed write cut
the user's schematic short, the syntax check before writing accepted such a cut file, sch_apply put
back only the sheet it was given, and pcb_apply's refused net classes came back with the next save.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import unittest
from pathlib import Path

import pcbnew
from quality import properties as P

from kicad_mcp import _libedit as LE
from kicad_mcp import app, batch, board as BD, hierarchy as HY, routing as RT, rules as RL
from kicad_mcp import schematic as SC, sexpr as S, symbol_editor as SE

with contextlib.suppress(ImportError):  # the tests of the five faults also run on code without it
    from kicad_mcp import storage

R0805 = "Resistor_SMD:R_0805_2012Metric"


def _snap(folder) -> dict:
    """Every file under folder: its bytes, and its mode (what os.replace could change)."""
    return {p.relative_to(folder).as_posix(): (p.read_bytes(), p.stat().st_mode)
            for p in Path(folder).rglob("*") if p.is_file()}


def _same(folder, before: dict, what: str = ""):
    now = _snap(folder)
    diff = {k: "added" if k not in before else "removed" if k not in now else "changed"
            for k in before.keys() | now.keys() if before.get(k) != now.get(k)}
    assert not diff, f"files differ {what}: {diff}"


def _fails(fn, *errors):
    try:
        out = fn()
    except errors or Exception as e:
        return e
    raise AssertionError(f"reported success: {out}")


@contextlib.contextmanager
def _files_up_to(size: int):
    """Writes past `size` bytes of a file fail (File too large), in Python and in pcbnew: the closest
    thing to a full disk without filling one."""
    try:
        import resource
    except ImportError:
        raise unittest.SkipTest("no file size limit on this platform") from None
    old = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, old[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old)


# ------------------------------------------------------------------------------- the five faults
def test_a_board_save_that_failed_is_an_error_and_is_not_kept(project, work):
    """Fails if app.save ignores SaveBoard's False: the text would be reported as added, and stay on the
    cached board, to be saved by whatever comes next."""
    b = project["board"]
    before = _snap(work)
    with _files_up_to(1000):
        _fails(lambda: BD.add_text(b, "UNSAVED", 5, 5), OSError)
    _same(work, before)
    BD.add_text(b, "later", 5, 5)
    assert "UNSAVED" not in Path(b).read_text(encoding="utf-8")


def test_a_project_file_that_could_not_be_written_is_an_error(project, work):
    """SaveBoard returns True when only the .kicad_pro failed. Fails if set_design_rules then says the
    rule was saved."""
    b, pro = project["board"], Path(project["project"])
    size = Path(b).stat().st_size
    assert size * 2 < pro.stat().st_size, "the limit must let the board through and stop the project file"
    before = _snap(work)
    with _files_up_to(size * 2):
        _fails(lambda: RL.set_design_rules(b, min_track_width_mm=0.33), OSError)
    _same(work, before)
    assert RL.set_design_rules(b, min_track_width_mm=0.44)["min_track_width_mm"] == 0.44
    assert json.loads(pro.read_text(encoding="utf-8"))["board"]["design_settings"]["rules"]["min_track_width"] == 0.44


def test_a_project_file_kicad_leaves_alone_is_not_a_failed_save(project, work):
    """pcbnew does not write the .kicad_pro when no setting changed (here a file laid out differently, or
    edited since it was loaded), nor while the project manager has it open. Fails if a board edit is then
    refused, or a rule that was not written is reported as saved."""
    b, pro = project["board"], Path(project["project"])
    d = json.loads(pro.read_text(encoding="utf-8"))
    app.pcbnew.GetSettingsManager().UnloadProject(app.pcbnew.GetSettingsManager().GetProject(str(pro)), False)
    app.forget()
    pro.write_text(json.dumps(d), encoding="utf-8")
    BD.add_text(b, "one", 5, 5)
    pro.write_text(json.dumps(d | {"text_variables": {"A": "1"}}), encoding="utf-8")
    before = pro.read_bytes()
    BD.add_text(b, "two", 5, 5)
    assert pro.read_bytes() == before
    app.pcbnew.GetSettingsManager().UnloadProject(app.pcbnew.GetSettingsManager().GetProject(str(pro)), False)
    app.forget()
    pro.write_text('{"meta": {"filename": "t.kicad_pro", "version": 1}}', encoding="utf-8")
    (work / "~t.kicad_pro.lck").write_text('{"hostname": "other", "username": "other"}', encoding="utf-8")
    before = _snap(work)["t.kicad_pro"]
    BD.add_text(b, "three", 5, 5)
    assert all(t in Path(b).read_text(encoding="utf-8") for t in ("one", "two", "three"))
    _fails(lambda: RL.set_design_rules(b, min_track_width_mm=0.41), OSError)
    assert _snap(work)["t.kicad_pro"] == before


def test_a_failed_schematic_or_library_write_keeps_the_file(project, work):
    """Fails if a write that runs out of space leaves the file cut short, or its temporary file behind."""
    sch, lib = project["schematic"], work / "my.kicad_sym"
    for i in range(4):
        SC.add_symbol(sch, "Device:R", 50 + 10 * i, 50)
    shutil.copyfile(SC._lib_file("Device", None), lib)
    before = _snap(work)
    with _files_up_to(4000):
        _fails(lambda: SC.add_symbol(sch, "Device:C", 20, 90), OSError)
        _fails(lambda: LE.write(lib, lib.read_text(encoding="utf-8")), OSError)
    _same(work, before)


def test_text_cut_short_does_not_parse():
    """Fails if parse takes a truncated file for a whole one, so that the checks before a write let it
    through."""
    whole = '(kicad_sch (uuid "a(b") (symbol (at 1 2)))'
    assert S.parse(whole)[2][1] == ["at", "1", "2"]
    for k in range(1, len(whole)):
        _fails(lambda: S.parse(whole[:k]), ValueError)
    _fails(lambda: S.parse("(a))"), ValueError)


def test_a_failed_or_dry_run_sch_apply_leaves_every_sheet_alone(project, work):
    """Fails if a sheet op's new child file stays, or the reused child keeps the instances it was given."""
    sch = project["schematic"]
    HY.add_sheet(sch, "A", file="c.kicad_sch")
    SC.add_symbol(str(work / "c.kicad_sch"), "Device:R", 50, 50)
    before = _snap(work)
    new = {"op": "sheet", "name": "New", "at": [120, 50]}
    reuse = {"op": "sheet", "name": "B", "file": "c.kicad_sch", "at": [120, 100]}
    bad = {"op": "place", "lib_id": "Nope:Nope", "at": [10, 10]}
    for ops in ([new], [reuse], [new, reuse, {"op": "sheet_pin", "sheet": "B", "name": "IN"}]):
        assert batch.sch_apply(sch, ops, dry_run=True, verify=False)["dry_run"]
        _same(work, before, f"after a dry run of {ops}")
        _fails(lambda: batch.sch_apply(sch, ops + [bad], verify=False), RuntimeError)
        _same(work, before, f"after {ops} failed")
    batch.sch_apply(sch, [new], dry_run=True)       # with ERC and netlist on the way
    _same(work, before, "after a verified dry run")


def test_a_failed_pcb_apply_leaves_no_project_settings_behind(project, work):
    """pcbnew keeps the project loaded apart from the board. Fails if a refused batch's net class,
    pattern, default width or design rule reaches the .kicad_pro with a later, unrelated save, or is
    still what the tools answer."""
    b, pro = project["board"], Path(project["project"])
    BD.add_text(b, "first", 5, 5)
    before, classes, rules = pro.read_bytes(), RL.list_net_classes(b), RL.get_design_rules(b)
    held = app.load(b)      # a board in use elsewhere while its project is dropped must stay usable
    for _ in range(2):
        e = _fails(lambda: batch.pcb_apply(b, [
            {"op": "net_class", "name": "LEAK", "track_width_mm": 0.7, "nets": ["LEAKNET"], "patterns": ["LEAK*"]},
            {"op": "net_class", "name": "Default", "track_width_mm": 0.61},
            {"op": "rules", "min_track_width_mm": 0.55, "min_clearance_mm": 0.31},
            {"op": "move", "ref": "NOPE", "x_mm": 1, "y_mm": 1}]), RuntimeError)
        assert "Nothing was saved" in str(e)
        assert (RL.list_net_classes(b), RL.get_design_rules(b)) == (classes, rules)
        BD.add_text(b, "unrelated", 5, 5)
        assert pro.read_bytes() == before
    held.SynchronizeNetsAndNetClasses(True)
    assert RL.net_class_widths(held, None) == RL.net_class_widths(app.load(b), None)
    # the settings still work, and the held board's do not come back over them
    RL.set_design_rules(b, min_track_width_mm=0.44)
    BD.add_text(b, "again", 5, 5)
    app.drop_boards([b]) if hasattr(app, "drop_boards") else app.forget()
    assert RL.get_design_rules(b)["min_track_width_mm"] == 0.44


# ------------------------------------------------------------------------------- one file
def test_a_file_is_replaced_as_the_same_kind_of_file(work):
    """Fails if a write changes the mode, turns a link into a file, rewrites a read-only file, changes
    line ends, or leaves its temporary file."""
    f = work / "a.kicad_sch"
    storage.write_text(f, "(a\n)\n", newline="\r\n")
    assert f.read_bytes() == b"(a\r\n)\r\n"
    LE.write(f, "(b\n)\n")
    assert f.read_bytes() == b"(b\r\n)\r\n"
    if os.name != "nt":
        assert f.stat().st_mode & 0o777 == 0o666 & ~_umask()
        os.chmod(f, 0o640)
        link = work / "link.kicad_sch"
        link.symlink_to(f)
        storage.write_text(link, "(c)\n")
        assert link.is_symlink() and f.read_text(encoding="utf-8") == "(c)\n" and f.stat().st_mode & 0o777 == 0o640
        with storage.transaction(dry_run=True):
            storage.delete(link)
            assert f.exists() and not link.exists()
        assert link.is_symlink()
        link.unlink()
    assert [p.name for p in work.glob(".*")] == [] and f.exists()


def _umask() -> int:
    m = os.umask(0)
    os.umask(m)
    return m


def test_only_whole_files_are_written(work):
    """Fails if text that is not one complete expression replaces a design file, or a rules file, which
    holds several and may have comments, is refused."""
    f = work / "a.kicad_pcb"
    storage.write_text(f, "(ok)")
    for bad in ("", "(a", "(a))", "(a) (b)", "(a) b", "b (a)", '(a "b)', '(a "b\\")'):
        _fails(lambda: storage.write_text(f, bad), ValueError)
        _fails(lambda: storage.write_bytes(f, bad.encode()), ValueError)
        assert f.read_text() == "(ok)"
    storage.write_text(work / "a.kicad_dru", '(version 1)\n# don\'t :( "\n(rule "x" (constraint clearance (min 1mm)))\n')
    storage.write_text(work / "notes.txt", "(a")
    _fails(lambda: LE.write(app.KICAD_SHARE / "symbols" / "Device.kicad_sym", "(a)"), PermissionError)
    (work / "~a.kicad_pcb.lck").touch()     # open in KiCad
    _fails(lambda: storage.write_text(f, "(new)"), RuntimeError)
    _fails(lambda: storage.delete(f), RuntimeError)
    assert f.read_text() == "(ok)"


def test_a_file_another_program_holds_open_is_left_alone(work, monkeypatch):
    """On Windows os.replace fails while the target is open. Fails if that loses the file, hides the
    reason, gives up on a hold that ends by itself, or leaves the temporary file."""
    f = work / "a.kicad_sch"
    storage.write_text(f, "(old)")
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= busy:
            raise PermissionError(13, "Access is denied")
        real(src, dst)
    monkeypatch.setattr(storage.os, "replace", replace)
    monkeypatch.setattr(storage, "_REPLACE_WAIT_S", 0)
    busy = 99
    assert "another program has it open" in str(_fails(lambda: storage.write_text(f, "(new)"), PermissionError))
    assert [p.name for p in work.iterdir()] == ["a.kicad_sch"] and f.read_text() == "(old)"
    calls, busy = [], 2
    storage.write_text(f, "(new)")
    assert f.read_text() == "(new)"


# ------------------------------------------------------------------------------- transactions
def test_an_inner_failure_undoes_its_own_part_and_an_outer_one_everything(work):
    """Fails if a tool that catches another's error keeps half of that one's files, or the outer
    transaction forgets what an inner one that succeeded has written."""
    a, b, c = (work / f"{n}.txt" for n in "abc")
    a.write_text("a0")

    def outer(fail):
        with storage.transaction():
            storage.write_text(a, "a1")
            with contextlib.suppress(ZeroDivisionError), storage.transaction():
                storage.write_text(a, "a2")
                storage.write_text(b, "b2")
                1 / 0
            assert a.read_text() == "a1" and not b.exists()
            with storage.transaction():
                storage.delete(a)
                storage.write_text(c, "c2")
            if fail:
                raise KeyError
    _fails(lambda: outer(True), KeyError)
    assert a.read_text() == "a0" and not b.exists() and not c.exists()
    outer(False)
    assert not a.exists() and c.read_text() == "c2" and not b.exists()


def test_a_failed_zone_fill_undoes_the_batch(board, work, monkeypatch):
    """The fill runs in another process, after the save. Fails if the board keeps the zone, or what the
    worker wrote before it failed."""
    worker = work.parent / f"{work.name}_worker.py"
    worker.write_text("import sys\nopen(sys.argv[1], 'w').write('half')\nsys.exit('no fill')\n", encoding="utf-8")
    run = RT.subprocess.run
    monkeypatch.setattr(RT.subprocess, "run", lambda cmd, **kw: run([cmd[0], str(worker), *cmd[2:]], **kw))
    before = _snap(work)
    try:
        _fails(lambda: batch.pcb_apply(board, [{"op": "zone", "net": "GND", "layer": "B.Cu"}]), RuntimeError)
        _same(work, before)
        _fails(lambda: batch.pcb_apply(board, [], fill=True), RuntimeError)
        _same(work, before)
    finally:
        worker.unlink()


# ------------------------------------------------------------------------------- any tools, any failure
def _steps(d: Path) -> dict:
    """Edits by tools of different modules, each safe to run any number of times on the project in d."""
    sch, pcb, child, lib = str(d / "t.kicad_sch"), str(d / "t.kicad_pcb"), str(d / "c.kicad_sch"), str(d / "l.kicad_sym")
    at = lambda rng: (round(rng.randrange(10, 80) * 1.27, 2), round(rng.randrange(10, 80) * 1.27, 2))
    n = lambda rng: f"N{rng.randrange(10 ** 9)}"

    def on_a_sheet(fn):
        def step(rng):
            names = [b["name"] for b in HY.sheet_blocks(Path(sch).read_text(encoding="utf-8"))]
            return names and fn(rng, rng.choice(names))
        return step
    return {
        "place": lambda rng: SC.add_symbol(sch, "Device:R", *at(rng)),
        "place on child": lambda rng: Path(child).exists() and SC.add_symbol(child, "Device:R", *at(rng)),
        "new sheet": lambda rng: HY.add_sheet(sch, n(rng), *at(rng)),
        "reuse sheet": lambda rng: HY.add_sheet(sch, n(rng), *at(rng), file="c.kicad_sch"),
        "sheet pin": on_a_sheet(lambda rng, name: HY.add_sheet_pin(sch, name, n(rng), offset_mm=5.08)),
        "remove sheet": on_a_sheet(lambda rng, name: HY.remove_sheet(sch, name, delete_file=True)),
        "library pin": lambda rng: SE.sym_add_pin(lib, "R", n(rng)),
        "sch batch": lambda rng: batch.sch_apply(sch, [{"op": "sheet", "name": n(rng), "file": "c.kicad_sch"},
                                                       {"op": "place", "lib_id": "Device:C", "at": at(rng), "as": "c"},
                                                       {"op": "connect", "pin": "$c.1", "net": "GND"}], verify=False),
        "text": lambda rng: BD.add_text(pcb, n(rng), *at(rng)),
        "rules": lambda rng: RL.set_design_rules(pcb, min_track_width_mm=rng.randrange(100, 300) / 1000),
        "net class": lambda rng: RL.set_net_class(pcb, n(rng), track_width_mm=0.5, patterns=[n(rng)]),
        "pcb batch": lambda rng: batch.pcb_apply(pcb, [
            {"op": "net_class", "name": n(rng), "clearance_mm": 0.3},
            {"op": "place", "footprint": R0805, "ref": n(rng), "value": "1k", "x_mm": 110, "y_mm": 110},
            {"op": "rules", "min_clearance_mm": rng.randrange(100, 300) / 1000}]),
    }


class _Broken(Exception):
    pass


@contextlib.contextmanager
def _write_fails(nth: int):
    """The nth write from now fails once, half-way: one of ours, or one of pcbnew's."""
    count = [0]
    replace, save = storage.os.replace, pcbnew.SaveBoard

    def hit():
        count[0] += 1
        return count[0] == nth

    def bad_replace(src, dst):
        if hit():
            raise OSError(28, "No space left on device")
        replace(src, dst)

    def bad_save(path, board, *a):
        ok = save(path, board, *a)
        if hit():       # the worst case: some of its files are written, some cut short
            Path(path).write_text("(kicad_pcb", encoding="utf-8")
            return False
        return ok
    storage.os.replace, pcbnew.SaveBoard = bad_replace, bad_save
    try:
        yield
    finally:
        storage.os.replace, pcbnew.SaveBoard = replace, save


def test_whatever_fails_the_project_is_byte_identical(project, work):
    """Random edits by random tools, stopped by a failing write, by a later error, or run dry. Fails if any
    file of the project differs afterwards, or a later save brings back what was undone."""
    d = work / "p"
    d.mkdir()
    for p in work.glob("t.*"):
        p.rename(d / p.name)
    sch, pcb = str(d / "t.kicad_sch"), str(d / "t.kicad_pcb")
    HY.add_sheet(sch, "A", file="c.kicad_sch")
    SC.add_symbol(str(d / "c.kicad_sch"), "Device:R", 50.8, 50.8)
    storage.write_text(d / "l.kicad_sym", "(kicad_symbol_lib\n\t(version 20241209)\n\t"
                       + SC._resolve_symbol("Device:R", None).replace("Device:R", "R") + "\n)\n")
    BD.add_text(pcb, "start", 100, 100)
    steps = _steps(d)
    seen = {"undone": 0, "write": 0}

    def case(rng):
        how = rng.choice(["write", "write", "write", "error", "error", "dry"])
        return how, [rng.choice(sorted(steps)) for _ in range(rng.randrange(1, 5))], rng.randrange(1, 7), rng

    def check(c):
        how, names, nth, rng = c
        before = _snap(d)
        if how == "write":      # each tool alone: it fails and changes nothing, or it succeeds
            with _write_fails(nth):
                for name in names:
                    before = _snap(d)
                    try:
                        steps[name](rng)
                    except (OSError, RuntimeError) as e:
                        assert "No space left" in str(e) or "could not write" in str(e), f"{name}: {e}"
                        seen["write"] += 1
                        break
                else:
                    return
        else:                   # several tools in one transaction
            with contextlib.suppress(_Broken), storage.transaction(dry_run=how == "dry"):
                for name in names:
                    steps[name](rng)
                if how == "error":
                    raise _Broken
        seen["undone"] += 1
        _same(d, before)
        if any(n in ("text", "rules", "net class", "pcb batch") for n in names):    # nothing left in memory
            BD.add_text(pcb, "later", 100, 100)
            assert (d / "t.kicad_pro").read_bytes() == before["t.kicad_pro"][0], "undone settings were saved later"

    P.for_all(case, check, seeds=range(80))
    assert seen["undone"] > 40 and seen["write"] > 10, f"too few failures to mean anything: {seen}"
