"""A design file is written whole or not at all, and an operation that fails (or is a dry run) leaves
every file of the project byte for byte as it was, whichever tools it used and wherever it failed.

Five faults made it worth stating: a board save that failed was reported as done, a failed write cut
the user's schematic short, the syntax check before writing accepted such a cut file, sch_apply put
back only the sheet it was given, and pcb_apply's refused net classes came back with the next save.
"""
from __future__ import annotations

import ast
import contextlib
import errno
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import warnings
from collections import Counter
from pathlib import Path

import pcbnew
from quality import properties as P

from kicad_mcp import _libedit as LE
from kicad_mcp import app, batch, board as BD, cli_tools as CT, hierarchy as HY, panelize as PZ, routing as RT, rules as RL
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
    for bad in ("(a))", "(a) b", "(a) (b)", "", " \n", "a"):
        _fails(lambda: S.parse(bad), ValueError)
        _fails(lambda: LE.parse(bad), ValueError)
    assert S.parse_all("(a) b (c)") == [["a"], "b", ["c"]] and S.parse_all("") == []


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
    """Fails if a write changes the mode, turns a link into a file, changes line ends, or leaves its temporary file."""
    f = work / "a.kicad_sch"
    storage.write_text(f, "(a\n)\n", newline="\r\n")     # (read-only files: see the test as another user)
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


def test_a_file_mounted_by_itself_is_written_in_place(work, monkeypatch):
    """os.replace refuses such a file (EBUSY). Fails if it can't be written, if a temporary file is left, or
    if a write that then fails half-way cuts it short."""
    f, real = work / "a.kicad_sch", os.replace
    f.write_text("(old)")

    def replace(src, dst):
        if Path(dst) == f:
            raise OSError(errno.EBUSY, "Device or resource busy")
        real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    storage.write_text(f, "(new)")
    assert f.read_text() == "(new)" and [p.name for p in work.iterdir()] == [f.name]
    with _files_up_to(3000):
        _fails(lambda: storage.write_text(f, "(" + "a" * 2900 + "é" * 100 + ")"), OSError)
    assert f.read_text() == "(new)" and [p.name for p in work.iterdir()] == [f.name]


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


def _undo_dirs() -> set:
    return set(Path(tempfile.gettempdir()).glob("kicad_mcp_undo_*"))


def _backup_in(message: str) -> Path:
    return Path(re.search(r"the original is in (.+?)\)", message).group(1))


def test_rollback_leaves_what_somebody_else_wrote(work):
    """Fails if undoing (after an error or a dry run) overwrites a version saved meanwhile by the user, or
    does so silently, or restores a file the transaction never changed."""
    a, b, c, new = (work / f"{n}.txt" for n in ("a", "b", "c", "new"))
    for f in (a, b, c):
        f.write_text(f"{f.stem}0")
    dirs = _undo_dirs()

    def edit(fail):
        with storage.transaction(dry_run=not fail):
            for f in (a, b, new):
                storage.write_text(f, "ours")
            with storage.external(c):       # recorded, not changed
                pass
            for f in (a, c, new):
                f.write_text("theirs")
            if fail:
                raise ValueError("op #3 failed")
    for fail in (True, False):
        e = _fails(lambda: edit(fail), storage.RollbackError)
        assert [f.read_text() for f in (a, b, c, new)] == ["theirs", "b0", "theirs", "theirs"], fail
        assert ("op #3 failed" in str(e)) == fail and str(a) in str(e) and str(new) in str(e) and str(c) not in str(e)
        assert _backup_in(str(e)).read_text() == ("a0" if fail else "a1")
        a.write_text("a1"), c.write_text("c1"), new.unlink()
    # an edit between two of our writes is somebody else's too; one before our first is the new original
    def between():
        with storage.transaction():
            storage.write_text(a, "ours")
            a.write_text("theirs")
            storage.write_text(a, "theirs and ours")
            raise ValueError
    _fails(between, storage.RollbackError)
    assert a.read_text() == "theirs and ours"

    def before():
        with storage.transaction():
            with storage.external(b):
                pass
            b.write_text("theirs")
            storage.write_text(b, "ours")
            raise ValueError
    _fails(before, ValueError)
    assert b.read_text() == "theirs"
    for d in _undo_dirs() - dirs:
        shutil.rmtree(d)


def test_a_rollback_that_fails_says_so_and_keeps_the_originals(project, work, monkeypatch):
    """Fails if a file that could not be put back goes unreported, stops the others from being put back,
    hides the operation's own error, or if its original is lost; or if originals pile up on disk."""
    sch, dirs = project["schematic"], _undo_dirs()
    HY.add_sheet(sch, "A", file="c.kicad_sch")
    SC.add_symbol(str(work / "c.kicad_sch"), "Device:R", 50, 50)
    assert _undo_dirs() == dirs, "originals left behind after success"
    before, real = _snap(work), storage._replace
    for broken in ("t.kicad_sch", "c.kicad_sch"):       # whichever is restored first
        def replace(p, data, mode=None):
            if mode is not None and p.name == broken:
                raise OSError(28, "No space left on device")
            real(p, data, mode)
        monkeypatch.setattr(storage, "_replace", replace)
        e = _fails(lambda: batch.sch_apply(sch, [{"op": "sheet", "name": "B", "file": "c.kicad_sch"},
                                                 {"op": "sheet", "name": "N"}, {"op": "delete", "ref": "R99"}]))
        monkeypatch.setattr(storage, "_replace", real)
        assert "op #2" in str(e) and "R99" in str(e) and "No space left" in str(e)
        now = _snap(work)
        assert [k for k in before.keys() | now.keys() if before.get(k) != now.get(k)] == [broken]
        assert _backup_in(str(e)).read_bytes() == before[broken][0]
        real(work / broken, before[broken][0])
    for d in _undo_dirs() - dirs:
        shutil.rmtree(d)
    _fails(lambda: batch.sch_apply(sch, [{"op": "sheet", "name": "N"}, {"op": "delete", "ref": "R99"}]))
    assert _undo_dirs() == dirs, "originals left behind after a rollback that worked"


def test_ctrl_c_rolls_back_too(work, monkeypatch):
    """Fails if a KeyboardInterrupt skips the rollback, stops it half-way, or is turned into another error."""
    fs = [work / f"{i}.txt" for i in range(3)]
    for f in fs:
        f.write_text("old")

    def edit(error):
        with storage.transaction():
            for f in fs:
                storage.write_text(f, "new")
            storage.write_text(work / "created.txt", "new")
            raise error
    _fails(lambda: edit(KeyboardInterrupt()), KeyboardInterrupt)
    before = {f.name: f.read_text() for f in work.iterdir()}
    assert before == {f.name: "old" for f in fs}
    real, calls = storage._put_back, []

    def put_back(p, f):
        calls.append(p)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(p, f)
    monkeypatch.setattr(storage, "_put_back", put_back)
    _fails(lambda: edit(ValueError("op")), KeyboardInterrupt)
    assert {f.name: f.read_text() for f in work.iterdir()} == before and storage._OPEN == []


def test_an_impatient_ctrl_c_leaves_nothing_half_undone(work):
    """Ctrl-C again and again, at any moment of a batch. Fails if a file is left changed or a transaction
    open, if the operation carries on, or if Ctrl-C no longer works afterwards."""
    if os.name == "nt":
        raise unittest.SkipTest("needs a signal to one process")
    fs = [work / f"{i}.txt" for i in range(4)]
    for f in fs:
        f.write_text("old")
    before, dirs, main, raised = _snap(work), _undo_dirs(), threading.get_ident(), 0
    seen = Counter()
    warnings.simplefilter("ignore", ResourceWarning)    # a read cut short is closed by the garbage collector
    for n in range(300):
        stop = threading.Event()

        def nag():
            stop.wait(n % 60 / 10000)
            while not stop.is_set():
                signal.pthread_kill(main, signal.SIGINT)
                stop.wait(0.0002)
        t = threading.Thread(target=nag)
        done = False
        try:
            try:
                with storage.transaction():
                    t.start()
                    for _ in range(3):
                        for f in fs:
                            storage.write_text(f, f"new {n}")
                        with contextlib.suppress(ValueError), storage.transaction():
                            storage.write_text(fs[0], "inner")
                            storage.write_text(work / "created.txt", "new")
                            raise ValueError
                    done = True
            finally:
                while t.is_alive():     # the nagging must end before this loop goes on
                    with contextlib.suppress(KeyboardInterrupt):
                        stop.set()
                        t.join()
        except KeyboardInterrupt:
            raised += 1
        now = _snap(work)
        seen["kept" if done and now != before else "undone"] += 1
        whole = {f.name: (f"new {n}".encode(), before[f.name][1]) for f in fs}
        assert now == before or done and now == whole, (n, done, {k: v[0] for k, v in now.items()})
        assert not storage._OPEN and signal.getsignal(signal.SIGINT) is signal.default_int_handler
        for f in fs:
            f.write_text("old")
    assert raised > 250 and seen["undone"] > 100, (raised, seen)
    assert len(_undo_dirs() - dirs) <= 3       # removing one can itself be interrupted


_CRASH = """
import gc, os, sys, tempfile
sys.path.insert(0, {root!r})
from kicad_mcp import app, batch, board, project, rules
import pcbnew
b = project.create_project(tempfile.mkdtemp(), "a")["board"]
board.add_text(b, "x", 5, 5)
held = []
if "hold" in sys.argv[1]:
    ns = app.load(b).GetDesignSettings().m_NetSettings
    held = [ns, ns.GetDefaultNetclass(), pcbnew.NETCLASS("H"), ns.GetNetclasses(), app.load(b).GetDesignSettings()]
    ns.SetNetclass("H", held[2])
for n in range(3):
    try:
        if "save" in sys.argv[1]:
            real, pcbnew.SaveBoard = pcbnew.SaveBoard, lambda *a: False
            try:
                rules.set_net_class(b, "New", track_width_mm=0.7)
            finally:
                pcbnew.SaveBoard = real
        else:
            batch.pcb_apply(b, [{{"op": "net_class", "name": "Default" if n == 1 else "New", "track_width_mm": 0.7,
                                 "clearance_mm": 1e9}}])
    except (RuntimeError, OSError) as e:
        if "keep" in sys.argv[1]:
            held.append(e)      # its traceback holds set_net_class's net settings
    gc.collect()
    board.add_text(b, "y", 5, 5)
    [h.GetTrackWidth() for h in held[1:3] if "hold" in sys.argv[1]]
held.clear()
gc.collect()
board.add_text(b, "z", 5, 5)
print("END")
"""


def test_dropping_project_settings_does_not_crash_the_server(work):
    """Python may still hold a net class or the net settings when a rollback drops the project. Fails if
    that frees what they point into: a segfault, in some runs of some of these."""
    for case in ("plain", "keep", "save", "hold", "hold keep", "hold save"):
        r = subprocess.run([sys.executable, "-c", _CRASH.format(root=str(app.Path(app.__file__).parents[1])), case],
                           capture_output=True, text=True, env=os.environ | {"MALLOC_PERTURB_": "165"})
        assert r.returncode == 0 and "END" in r.stdout, (case, r.returncode, r.stderr[-800:])


def test_a_tool_that_fails_leaves_no_project_settings_behind(project):
    """Fails if a value set_net_class set before it refused another is saved by the next tool."""
    b, pro = project["board"], Path(project["project"])
    call = lambda tool, **kw: app._ALL[tool][0](board_path=b, **kw)     # as the server calls it
    call("add_text", text="x", x_mm=5, y_mm=5)
    before = pro.read_bytes()
    _fails(lambda: call("set_net_class", name="Default", track_width_mm=0.77, clearance_mm=1e9), ValueError)
    call("add_text", text="y", x_mm=5, y_mm=5)
    assert pro.read_bytes() == before


def _classes(pro) -> dict:
    return {c["name"]: c["track_width"] for c in json.loads(Path(pro).read_text(encoding="utf-8"))["net_settings"]["classes"]}


def test_a_board_save_keeps_what_others_wrote_to_the_project(project, work):
    """pcbnew keeps a project once loaded, and writes it with every board save. Fails if a save after a
    restore, or after a tool or a person edited the .kicad_pro as text, brings the old settings back."""
    from kicad_mcp import checkpoints as CK, drawing_sheet as DS, pcb_more as PM
    from kicad_mcp import sch_graphics_variants as GV, sch_project_more as SM
    b, pro, sch = project["board"], Path(project["project"]), project["schematic"]
    RL.set_net_class(b, "Old", track_width_mm=0.3)
    cp = CK.checkpoint(str(work))["id"]
    was = _classes(pro)
    for _ in range(2):
        RL.set_net_class(b, "Old", track_width_mm=0.9)
        RL.set_net_class(b, "New", track_width_mm=0.7)
        CK.restore_checkpoint(str(work), cp)
        BD.add_text(b, "x", 5, 5)
        assert _classes(pro) == was
    sheet = Path(app.KICAD_SHARE) / "template" / "pagelayout_default.kicad_wks"
    shutil.copy(sheet, work / "own.kicad_wks")
    BD.place_footprint(b, R0805, "R1", "1k", 20, 20)
    RT.assign_net(b, "GND", ["R1.1"])
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1", value="1k", footprint="x")

    def by_hand():
        d = json.loads(pro.read_text(encoding="utf-8"))
        d["net_settings"]["classes"][0]["track_width"] = 0.45
        pro.write_text(json.dumps(d), encoding="utf-8")
    for edit, kept in ((lambda: DS.assign_drawing_sheet(str(pro), str(work / "own.kicad_wks")), "own.kicad_wks"),
                       (lambda: GV.create_variant(sch, "Lite"), "Lite"),
                       (lambda: SM.add_netclass_directive(sch, "Directive", pin="R1.1"), "Directive"),
                       (lambda: PM.set_net_color(b, "GND", "#112233"), "17, 34, 51"), (by_hand, "0.45")):
        edit()
        BD.add_text(b, "y", 5, 5)
        assert kept in pro.read_text(encoding="utf-8"), f"the board save lost {kept}"


def test_a_restore_that_fails_changes_nothing(project, work, monkeypatch):
    """Fails if a restore that cannot write every file leaves the project half restored."""
    from kicad_mcp import checkpoints as CK
    cp = CK.checkpoint(str(work))["id"]
    BD.add_text(project["board"], "x", 5, 5)
    SC.add_symbol(project["schematic"], "Device:R", 50.8, 50.8, ref="R1", value="1k", footprint="x")
    (work / "n.kicad_dru").write_text("(version 1)\n")
    names = ("t.kicad_sch", "t.kicad_pcb", "t.kicad_pro", "n.kicad_dru")
    before, real, n = {f: (work / f).read_bytes() for f in names}, shutil.copyfile, [0]

    def copy(src, dst, **kw):
        if Path(dst).parent == work:
            n[0] += 1
            if n[0] == 2:
                Path(dst).write_bytes(b"half")
                raise OSError(28, "No space left on device")
        return real(src, dst, **kw)
    monkeypatch.setattr(CK.shutil, "copyfile", copy)
    _fails(lambda: CK.restore_checkpoint(str(work), cp), OSError)
    assert n[0] == 2 and {f: (work / f).read_bytes() for f in names} == before


def test_a_rollback_needs_no_temp_folder_and_runs_every_handler(project, work, monkeypatch):
    """Fails if refused project settings stay in pcbnew when no temporary folder can be used, or if one
    on_rollback handler that fails keeps the others from running or goes unreported."""
    b, pro = project["board"], Path(project["project"])
    BD.add_text(b, "x", 5, 5)
    before, real = pro.read_bytes(), tempfile.mkdtemp

    def none(*a, **kw):
        raise FileNotFoundError(2, "No usable temporary directory found")
    monkeypatch.setattr(tempfile, "mkdtemp", none)
    _fails(lambda: RL.set_net_class(b, "Default", track_width_mm=0.77), OSError)
    _fails(lambda: app._ALL["set_net_class"][0](b, "Default", track_width_mm=0.77, clearance_mm=1e9), ValueError)
    monkeypatch.setattr(tempfile, "mkdtemp", real)
    BD.add_text(b, "y", 5, 5)
    assert pro.read_bytes() == before
    ran = []
    monkeypatch.setattr(storage, "_ON_ROLLBACK", [lambda _: 1 / 0, ran.append])

    def edit():
        with storage.transaction():
            raise ValueError("op")
    e = _fails(edit, storage.RollbackError)
    assert len(ran) == 1 and "op" in str(e) and "division by zero" in str(e)


def test_a_full_disk_leaves_no_lock_on_the_project(project, work):
    """KiCad locks the project while it loads it, and on a full disk leaves the lock file there empty.
    Fails if that stays (nothing can save a project setting any more, not even after a restart), if a lock
    that was there before is removed, or if the error does not name an empty one."""
    b, lock = project["board"], work / "~t.kicad_pro.lck"
    BD.add_text(b, "x", 5, 5)
    with _files_up_to(0):
        for _ in range(2):
            _fails(lambda: RL.set_net_class(b, "Full", track_width_mm=0.7), OSError)
            assert not lock.exists()
        for run in (lambda: RT._fill(b), lambda: app.run_cli("pcb", "drc", "-o", os.devnull, b)):
            with contextlib.suppress(RuntimeError, OSError):
                run()
            assert not lock.exists()
    RL.set_net_class(b, "Later", track_width_mm=0.7)
    text = Path(project["project"]).read_text(encoding="utf-8")
    assert "Later" in text and "Full" not in text
    for content in ("", '{"hostname": "other", "username": "u"}'):
        lock.write_text(content)
        app.drop_boards([b])
        e = _fails(lambda: RL.set_net_class(b, "Locked", track_width_mm=0.7), OSError)
        assert lock.read_text() == content and (str(lock) in str(e) and "delete that file" in str(e)) == (not content), e
        lock.unlink()
    RL.set_net_class(b, "Unlocked", track_width_mm=0.7)


def test_kicad_cli_leaves_no_kicad_prl(project, work):
    """kicad-cli writes <project>.kicad_prl beside any project it reads. Fails if a tool that only reads
    leaves it there or rewrites the user's, also with two runs at once, or takes away the one KiCad
    itself is using."""
    sch, b, prl = project["schematic"], project["board"], work / "t.kicad_prl"
    SC.add_symbol(sch, "Device:R", 50, 50)
    old = b'{"meta": {"filename": "t.kicad_prl", "version": 3}}'
    ops = [{"op": "place", "lib_id": "Device:C", "at": [80, 50], "as": "c"}]
    for content in (None, old):
        prl.unlink(missing_ok=True)
        if content:
            prl.write_bytes(content)
        app.forget()
        before = _snap(work)
        assert batch.sch_apply(sch, ops, dry_run=True)["erc_violations"]
        _same(work, before, f"after a dry run with {content} as .kicad_prl")
        for run in (CT.run_erc, CT.run_drc):
            Path(run(sch if run is CT.run_erc else b)["report"]).unlink()
            _same(work, before, f"after {run.__name__} with {content} as .kicad_prl")
        ts = [threading.Thread(target=app.run_cli, args=("sch", "export", "netlist", "-o", str(work.parent / f"{work.name}.{i}"), sch))
              for i in range(3)]
        for t in ts:
            t.start()
        for i, t in enumerate(ts):
            t.join()
            (work.parent / f"{work.name}.{i}").unlink()
        _same(work, before, "after three runs at once")
    prl.unlink()
    (work / "~t.kicad_pro.lck").write_text("{}")
    Path(CT.run_erc(sch)["report"]).unlink()
    assert prl.exists()


def test_what_kicad_writes_itself_is_undone(board, work):
    """Fails if a board save's new .kicad_prl, or the board that kicad-cli saves in a DRC with refilled
    zones, is not recorded."""
    RT.add_zone(board, "GND", "B.Cu")
    Path(CT.run_drc(board)["report"]).unlink()
    (work / "t.kicad_prl").unlink(missing_ok=True)
    before = _snap(work)
    with storage.transaction(dry_run=True):
        b = app.load(board)
        shown = b.GetVisibleLayers()
        shown.RemoveLayer(pcbnew.F_SilkS)
        b.SetVisibleLayers(shown)       # kept in the .kicad_prl
        app.save(b, board)
        assert (work / "t.kicad_prl").exists()
    _same(work, before, "after a save")
    text = Path(board).read_text(encoding="utf-8")
    Path(board).write_text(re.sub(r"\(filled_polygon.*?\n\t\t\)", "", text, flags=re.S), encoding="utf-8")
    before = _snap(work)
    with storage.transaction(dry_run=True):
        CT.run_drc(board, refill_zones=True)
        assert Path(board).read_bytes() != before["t.kicad_pcb"][0], "the DRC did not save the board"
    _same(work, before, "after a DRC that refills")


def test_saves_outside_app_save_are_checked_too(board, work, monkeypatch):
    """Fails if the zone fill worker or panelize reports a save that failed as done."""
    b = app.load(board)
    for i in range(60):     # a board file larger than the project file
        t = pcbnew.PCB_TEXT(b)
        t.SetText(f"text {i}")
        t.SetPosition(app.pt(101 + i / 2, 105))
        b.Add(t)
    app.save(b, board)
    RT.add_zone(board, "GND", "B.Cu", fill=False)
    app.forget()
    before = _snap(work)
    with _files_up_to(max(len(v[0]) for v in before.values()) + 100):   # room for the backup, not for the fill
        _fails(lambda: RT._fill(board), RuntimeError)
    _same(work, before)
    monkeypatch.setattr(pcbnew, "SaveBoard", lambda *a: False)
    _fails(lambda: PZ.panelize(board, str(work / "panel.kicad_pcb"), rows=1, cols=2), OSError)
    monkeypatch.undo()
    _same(work, before)


def test_an_undone_library_edit_is_not_in_the_cache(project, work):
    """Fails if a symbol placed after the rollback still has the pin that was taken back."""
    lib = work / "l.kicad_sym"
    storage.write_text(lib, "(kicad_symbol_lib\n\t(version 20241209)\n\t"
                       + SC._resolve_symbol("Device:R", None).replace("Device:R", "R") + "\n)\n")
    assert "UNDONE" not in SC._lib_text(str(lib))
    with storage.transaction(dry_run=True):
        SE.sym_add_pin(str(lib), "R", "UNDONE")
        assert "UNDONE" in SC._lib_text(str(lib))
    assert "UNDONE" not in SC._lib_text(str(lib))


def test_schematic_line_ends_are_kept_on_every_platform(project, work, monkeypatch):
    """Fails if an edit turns a CRLF schematic into LF (Linux) or an LF one into CRLF (Windows)."""
    f = Path(project["schematic"])
    for eol, n in ((b"\r\n", 0), (b"\n", 2)):
        for platform in ("\n", "\r\n"):
            monkeypatch.setattr(os, "linesep", platform)
            f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", eol))
            SC.add_symbol(str(f), "Device:R", 50, 50)
            HY.add_sheet(str(f), f"S{n + len(platform)}", file="c.kicad_sch")
            data = f.read_bytes()
            assert (data.count(b"\r\n") == data.count(b"\n")) == (eol == b"\r\n") and b"\r\r" not in data
            assert b"\r" in data or eol == b"\n"


def test_custom_rules_are_written_whole(project, work):
    """Fails if a write that runs out of space cuts the rules file short."""
    b, rule = project["board"], '(rule "R%d" (constraint clearance (min 1mm)))'
    RL.set_custom_rules(b, "\n".join(rule % i for i in range(50)))
    before = _snap(work)
    with _files_up_to(1000):
        _fails(lambda: RL.set_custom_rules(b, rule % 99), OSError)
    _same(work, before)


_AS_USER = """
import os, sys
sys.path.insert(0, {root!r})
from pathlib import Path
from kicad_mcp import storage
d = Path(sys.argv[1])
def attempt(f):
    try:
        storage.write_text(d / f, "(new)")
        return "ok"
    except Exception as e:
        return type(e).__name__
print(attempt("ro/w.kicad_sch"), attempt("ro/r.kicad_sch"), attempt("ro/new.kicad_sch"), attempt("rw/r.kicad_sch"))
try:            # an in-place write that fails half-way
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (3000, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
    storage.write_text(d / "ro/big.kicad_sch", "(" + "b" * 5000 + ")")
except OSError as e:
    print("failed")
"""


def test_files_and_folders_without_write_access(work):
    """As an ordinary user (root may write anywhere). Fails if a read-only file is replaced, a writable file
    in a folder where we may not create files is refused, or is cut short when that write fails."""
    if os.name == "nt":
        raise unittest.SkipTest("POSIX permissions")
    for name, mode in (("ro/w", 0o666), ("ro/r", 0o444), ("ro/big", 0o666), ("rw/r", 0o444)):
        f = work / f"{name}.kicad_sch"
        f.parent.mkdir(exist_ok=True)
        f.write_text("(" + "a" * 2000 + ")")
        f.chmod(mode)
    os.chmod(work, 0o755), os.chmod(work / "rw", 0o777), os.chmod(work / "ro", 0o555)
    home = Path(tempfile.mkdtemp())
    home.chmod(0o777)
    who = {"user": 65534, "group": 65534, "extra_groups": []} if os.getuid() == 0 else {}
    r = subprocess.run([sys.executable, "-c", _AS_USER.format(root=str(app.Path(app.__file__).parents[1])), str(work)],
                       capture_output=True, text=True, cwd=home, env=os.environ | {"HOME": str(home), "TMPDIR": str(home)}, **who)
    os.chmod(work / "ro", 0o755)
    assert r.stdout.split() == ["ok", "PermissionError", "PermissionError", "PermissionError", "failed"], (r.stdout, r.stderr[-800:])
    assert (work / "ro/w.kicad_sch").read_text() == "(new)" and not (work / "ro/new.kicad_sch").exists()
    for f in ("ro/r", "ro/big", "rw/r"):
        assert (work / f"{f}.kicad_sch").read_text() == "(" + "a" * 2000 + ")", f
    assert not list(home.glob("kicad_mcp_undo_*"))
    shutil.rmtree(home, ignore_errors=True)


# Modules that still write files directly, with how many such calls. The list may only get shorter: a
# design file goes through kicad_mcp/storage.py. (Reports, pictures and copies in temporary folders count
# too; those may stay.)
DIRECT_WRITERS = {
    "_fill_worker.py": 1, "app.py": 1, "bench.py": 2, "bench_web.py": 1, "checkpoints.py": 7, "circuit_tests.py": 2,
    "copper_check.py": 2, "cost.py": 2, "custom_parts.py": 4, "drawing_sheet.py": 3, "explore_core.py": 4,
    "explore_pcb.py": 1, "exports.py": 8, "design_check.py": 1, "fab.py": 8, "firmware.py": 5, "footprint_editor.py": 2, "fw_props.py": 2,
    "guided_route.py": 1, "image_convert.py": 4, "layout.py": 1, "netlist_design.py": 3,
    "panelize.py": 3, "pcb_models_stackup.py": 2, "pcb_more.py": 7, "pcb_vias_arcs.py": 1, "pcm.py": 4,
    "project.py": 2, "renode_stub.py": 2, "sch_graphics_variants.py": 4, "sch_nets.py": 1, "sch_project_more.py": 9,
    "sch_tidy.py": 1, "schematic_extra.py": 1, "simulate.py": 3, "specctra.py": 1, "style.py": 1,
}


def _direct_writes(source: str) -> int:
    n = 0
    for c in ast.walk(ast.parse(source)):
        if not isinstance(c, ast.Call) or not isinstance(c.func, (ast.Attribute, ast.Name)):
            continue
        name = c.func.attr if isinstance(c.func, ast.Attribute) else c.func.id
        owner = getattr(getattr(c.func, "value", None), "id", "")
        if name == "open":
            modes = [a.value for a in (*c.args, *(k.value for k in c.keywords)) if isinstance(a, ast.Constant)]
            n += any(isinstance(m, str) and re.fullmatch(r"[wax]b?\+?|r\+b?|rb\+", m) for m in modes)
        else:
            n += owner != "storage" and (name in ("write_text", "write_bytes", "SaveBoard", "FootprintSave", "unlink",
                                                  "copy2", "copyfile", "copytree")
                                         or owner in ("os", "shutil") and name in ("replace", "rename", "remove", "copy", "move"))
    return n


def test_direct_writes_only_get_fewer():
    """Fails if a module writes a file past the storage module that did not before, or stopped doing so
    without the list above being shortened."""
    root = Path(app.__file__).parent
    now = {p.relative_to(root).as_posix(): _direct_writes(p.read_text(encoding="utf-8")) for p in root.rglob("*.py")
           if not p.relative_to(root).parts[0].startswith(("_copper", "_mixelpixx", "legacy")) and p.name != "storage.py"
           and p != root / "kicad" / "cli.py"}      # it tidies up after kicad-cli
    now = {k: n for k, n in now.items() if n}
    assert now == DIRECT_WRITERS, {k: (DIRECT_WRITERS.get(k, 0), now.get(k, 0)) for k in now.keys() | DIRECT_WRITERS.keys()
                                   if now.get(k, 0) != DIRECT_WRITERS.get(k, 0)}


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
