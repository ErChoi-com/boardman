import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
f='kicad_mcp/storage.py'
sub(f,('import shutil\nimport sys\n','import shutil\nimport signal\nimport sys\n'),('import tempfile\nimport time\n','import tempfile\nimport threading\nimport time\n'),
('''        self.foreign = False                    # somebody else wrote it between two of our writes
''','''        self.foreign = False                    # somebody else wrote it between two of our writes
        self.writing = False                    # a write has begun: what is there now is ours, whole or not
'''),
('''            f.foreign = True

    def after''','''            f.foreign = True
        self.files[p].writing = True

    def after'''),
('''        if f.last is not _UNWRITTEN or not _same(now, f.old):
            f.last = now

''','''        if f.last is not _UNWRITTEN or not _same(now, f.old):
            f.last = now
        f.writing = False

'''),
('''            if f.last is not _UNWRITTEN:
                g.last = f.last

''','''            if f.last is not _UNWRITTEN:
                g.last = f.last
            g.writing |= f.writing

'''),
('''    now = _state(p)[0]
    if _same(now, f.old) or f.last is _UNWRITTEN:
        return None
    if f.foreign or not _same(now, f.last):
''','''    now = _state(p)[0]
    if _same(now, f.old) or f.last is _UNWRITTEN and not f.writing:
        return None
    if f.foreign or not (f.writing or _same(now, f.last)):
'''),
('''@contextmanager
def external(''','''class _CtrlC:
    """Ctrl-C while a transaction is open. The first one stops the operation as always; later ones, and any
    that comes while a transaction is being ended, wait until that is done, or an impatient second one would
    stop the undoing half-way. Only in the main thread, where Python delivers them."""
    old, wait, held = None, False, False

    def start(self):
        old = signal.getsignal(signal.SIGINT)
        if callable(old) and threading.current_thread() is threading.main_thread():
            self.wait = self.held = False
            self.old = old
            signal.signal(signal.SIGINT, self.on)

    def on(self, num, frame):
        if self.wait:
            self.held = True
            return
        self.wait = True
        self.old(num, frame)        # raises KeyboardInterrupt, and from here on they wait
        self.wait = False           # ... or not: a handler of the server's own

    @contextmanager
    def waits(self):
        was, self.wait = self.wait, True
        try:
            yield
        finally:
            self.wait = was
            if self.held and not was:
                self.held = False
                self.on(signal.SIGINT, None)

    def stop(self):
        old, self.old = self.old, None
        if old:
            signal.signal(signal.SIGINT, old)
            if self.held and not isinstance(sys.exc_info()[1], KeyboardInterrupt):
                old(signal.SIGINT, None)


_CTRL_C = _CtrlC()


@contextmanager
def external('''),
('''    problems, interrupt = _undo(tx) if undo else ([], None)
    stale = []
    _OPEN.pop()
    tx.root.kept |= bool(problems)
    if _OPEN:
        _OPEN[-1].take_over(tx)
    elif tx.dir and not tx.kept:
        shutil.rmtree(tx.dir, ignore_errors=True)
    if undo:
''','''    problems, interrupt = _undo(tx) if undo else ([], None)
    stale = []
    tx.root.kept |= bool(problems)
    if undo:
'''),
('''                stale.append(f"{type(e).__name__}: {e}")
''','''                stale.append(f"{type(e).__name__}: {e}")
    if len(_OPEN) > 1:
        _OPEN[-2].take_over(tx)
    _OPEN.remove(tx)        # only now: interrupted before this, transaction() does it all again
    if not _OPEN and tx.dir and not tx.kept:
        shutil.rmtree(tx.dir, ignore_errors=True)
'''),
('''    tx = _Transaction(_OPEN[-1] if _OPEN else None)
    _OPEN.append(tx)
    try:
        yield
    except BaseException as e:
        _close(tx, True, e)
        raise
    _close(tx, dry_run, None)
''','''    outermost = not _OPEN
    tx = _Transaction(_OPEN[-1] if _OPEN else None)
    try:
        if outermost:
            _CTRL_C.start()
        _OPEN.append(tx)
        try:
            yield
        except BaseException as e:
            with _CTRL_C.waits():
                _close(tx, True, e)
            raise
        with _CTRL_C.waits():
            _close(tx, dry_run, None)
    finally:
        try:
            if tx in _OPEN:     # a Ctrl-C between two of the lines above
                with _CTRL_C.waits():
                    _close(tx, True, sys.exc_info()[1])
        finally:
            if outermost:
                _CTRL_C.stop()
'''))
before('tests/test_storage.py','_CRASH = """','''def test_an_impatient_ctrl_c_leaves_nothing_half_undone(work):
    """Ctrl-C again and again, at any moment of a batch. Fails if a file is left changed or a transaction
    open, if the operation carries on, or if Ctrl-C no longer works afterwards."""
    if os.name == "nt":
        raise unittest.SkipTest("needs a signal to one process")
    fs = [work / f"{i}.txt" for i in range(4)]
    for f in fs:
        f.write_text("old")
    before, dirs, main, raised = _snap(work), _undo_dirs(), threading.get_ident(), 0
    seen = Counter()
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


''')
sub('tests/test_storage.py',('import shutil\nimport subprocess\n','import shutil\nimport signal\nimport subprocess\n'),('import unittest\nfrom pathlib','import unittest\nfrom collections import Counter\nfrom pathlib'))
