import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
f='kicad_mcp/app.py'
sub(f,('''            with tempfile.TemporaryDirectory(prefix="kicad_mcp_") as td:    # it is written there first
                sm.SaveProjectAs(str(Path(td) / "dropped.kicad_pro"), project)
''','''            # below the project file no file can be made, so nothing is written; the rename works all the same
            quiet = wx.LogNull()
            sm.SaveProjectAs(f"{pro}/{uuid.uuid4().hex}.kicad_pro", project)
            del quiet
'''),('import tempfile\nimport weakref\n','import tempfile\nimport uuid\nimport weakref\n'))
f='kicad_mcp/storage.py'
sub(f,('''        for fn in _ON_ROLLBACK:
            fn(tx.boards)
    text = "Not every file could be put back as it was: " + "; ".join(problems)
''','''        for fn in _ON_ROLLBACK:
            try:
                fn(tx.boards)
            except Exception as e:      # the others still have to run
                stale.append(f"{type(e).__name__}: {e}")
    text = "\\n".join(["Not every file could be put back as it was: " + "; ".join(problems)] * bool(problems)
                     + ["What KiCad holds in memory could not be undone, restart the server before the next "
                        "change: " + "; ".join(stale)] * bool(stale))
'''),('''    problems, interrupt = _undo(tx) if undo else ([], None)
''','''    problems, interrupt = _undo(tx) if undo else ([], None)
    stale = []
'''),('''        if problems:
            stop.add_note''','''        if text:
            stop.add_note'''),('''    elif problems:
        raise RollbackError''','''    elif text:
        raise RollbackError'''))
f='tests/test_storage.py'
before(f,'def test_a_full_disk_leaves_no_lock_on','''def test_a_rollback_needs_no_temp_folder_and_runs_every_handler(project, work, monkeypatch):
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


''')
