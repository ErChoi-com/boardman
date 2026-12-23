import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
f='kicad_mcp/storage.py'
sub(f,('''        with open(target, "r+b") as f:
            f.write(data)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
        return
    try:
''','''        return _in_place(target, data)
    try:
'''),('''                time.sleep(_REPLACE_WAIT_S)
''','''                time.sleep(_REPLACE_WAIT_S)
            except OSError as e:
                if not old or e.errno != errno.EBUSY:
                    raise
                tmp.unlink()
                return _in_place(target, data)      # a file mounted by itself (a container's volume)
'''),('''    file is untouched. In a folder where we may not create files, an existing file is written in place.
''','''    file is untouched. An existing file that cannot be replaced, because we may not create files in its
    folder or it is a mount of its own, is written in place.
'''))
before(f,'def _replace(target','''def _in_place(target: Path, data: bytes):
    with open(target, "r+b") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


''')
before('tests/test_storage.py','def test_only_whole_files_are_written(','''def test_a_file_mounted_by_itself_is_written_in_place(work, monkeypatch):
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


''')
sub('tests/test_storage.py',('import contextlib\nimport json\n','import contextlib\nimport errno\nimport json\n'))
