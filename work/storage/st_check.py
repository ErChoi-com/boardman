"""Writing design files: each file whole or not at all, and several files together or not at all.

write_text / write_bytes / delete are for files this package writes itself; `with external(paths):` goes
around a write by pcbnew, kicad-cli or a worker process. Inside `with transaction():` every one of them,
made by any tool, is undone when the block fails (or was only a dry run). Undoing never overwrites what
somebody else wrote meanwhile. Until the outermost transaction is over the original files are also kept
on disk outside the project, and they stay there when undoing was not complete.
What else must be undone with the files (app's loaded boards, the library cache) registers itself with
on_rollback, so this module needs no pcbnew.
"""
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import sch_labels, sexpr as S

_SEXPR = {".kicad_sch", ".kicad_pcb", ".kicad_sym", ".kicad_mod", ".kicad_wks", ".kicad_dru"}
_TABLES = {"sym-lib-table", "fp-lib-table", "design-block-lib-table"}
_REPLACE_TRIES, _REPLACE_WAIT_S = 5, 0.1    # Windows: a virus scanner or indexer holds new files briefly


# ----------------------------------------------------------------------------- checks
def check_syntax(path: str | Path, text: str):
    """Refuse text that is not a complete KiCad s-expression file, for the files that are one."""
    p = Path(path)
    if p.suffix not in _SEXPR and p.name not in _TABLES:
        return
    dru = p.suffix == ".kicad_dru"      # a list of (rule ...) after the version, with # comment lines
    try:
        S.check(re.sub(r"(?m)^[ \t]*#.*$", "", text) if dru else text, many=dru)
    except ValueError as e:
        raise ValueError(f"{p.name} was not written, the new text is not a valid KiCad file: {e}") from None


def _under(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def guard_writable(path: Path) -> Path:
    """Refuse KiCad's installed (stock) libraries and files open in the GUI."""
    from . import app
    for root in (app.KICAD_SHARE, app.KICAD_BIN.parent):
        if _under(path, root):
            raise PermissionError(f"{path} is part of KiCad's installed libraries; copy the part into a project "
                                  "library first (copy_library_symbol / copy_library_footprint)")
    app.check_not_open(path)
    return path


# ----------------------------------------------------------------------------- one file
def _in_place(target: Path, data: bytes):
    with open(target, "r+b") as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def _replace(target: Path, data: bytes, mode: int | None = None):
    """Put data at target in one step: a temporary file next to it, then os.replace. Until then the old
    file is untouched. An existing file that cannot be replaced, because we may not create files in its
    folder or it is a mount of its own, is written in place.
    mode: the file mode to give it (default: the old file's, else the umask's)."""
    old = target.stat() if target.exists() else None
    if old and not target.is_file():
        raise OSError(f"{target} is not a regular file")
    if old and mode is None and not os.access(target, os.W_OK):     # os.replace would not mind
        raise PermissionError(f"{target} is read-only")
    tmp = target.with_name(f".{target.name[:100]}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    except OSError as e:
        if not old or e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise
        return _in_place(target, data)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if old and hasattr(os, "chown"):
            new = tmp.stat()
            if (new.st_uid, new.st_gid) != (old.st_uid, old.st_gid):
                try:
                    os.chown(tmp, old.st_uid, old.st_gid)
                except OSError:
                    pass
        if old or mode is not None:
            os.chmod(tmp, (old.st_mode if mode is None else mode) & 0o7777)
        for n in range(_REPLACE_TRIES):
            try:
                os.replace(tmp, target)
                break
            except PermissionError as e:
                if n == _REPLACE_TRIES - 1:
                    raise PermissionError(f"{target} could not be replaced: another program has it open. "
                                          "It is unchanged; close it there and try again.") from e
                time.sleep(_REPLACE_WAIT_S)
            except OSError as e:
                if not old or e.errno != errno.EBUSY:
                    raise
                tmp.unlink()
                return _in_place(target, data)      # a file mounted by itself (a container's volume)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_bytes(path: str | Path, data: bytes, stock_guard: bool = False):
    """Write a file whole or not at all. A link is followed: the file it points to is replaced.
    stock_guard also refuses KiCad's installed libraries."""
    from . import app
    given, target = Path(path), Path(os.path.realpath(path))
    for p in {given, target}:
        guard_writable(p) if stock_guard else app.check_not_open(p)
    if target.suffix in _SEXPR or target.name in _TABLES:
        check_syntax(target, data.decode("utf-8"))
    # a transaction of its own: writing in place can fail half-way
    with transaction(), external(target), _CTRL_C.waits():
        _replace(target, data)
        if target.suffix == ".kicad_sch":
            _OPEN[-1].sheets.add(target)


def write_text(path: str | Path, text: str, newline: str | None = None, stock_guard: bool = False):
    """write_bytes for UTF-8 text with \\n line ends. They are written as newline; None: as the file has
    them now (CRLF stays CRLF, on every platform), \\n in a new file."""
    if newline is None:
        try:
            with open(path, "rb") as f:
                newline = "\r\n" if b"\r\n" in f.read(4096) else "\n"
        except FileNotFoundError:
            newline = "\n"
    write_bytes(path, text.replace("\n", newline).encode("utf-8"), stock_guard)


def delete(path: str | Path):
    """Delete a file (a link: the link)."""
    from . import app
    app.check_not_open(path)
    with external(path, follow=False):
        Path(path).unlink()


# ----------------------------------------------------------------------------- several files
class RollbackError(RuntimeError):
    """An operation failed (or was a dry run) and not every file could be put back."""


_UNWRITTEN = object()


class _File:
    def __init__(self, old: tuple | None, backup: Path | None):
        self.old, self.backup = old, backup     # what was there first, and where its content is kept
        self.last = _UNWRITTEN                  # what the transaction wrote last
        self.foreign = False                    # somebody else wrote it between two of our writes
        self.writing = False                    # a write has begun: what is there now is ours, whole or not


class _Transaction:
    def __init__(self, outer: "_Transaction | None"):
        self.files: dict[Path, _File] = {}
        self.boards: set[str] = set()
        self.sheets: set[Path] = set()          # schematics written here: checked at the end
        self.root = outer.root if outer else self
        self.dir: Path | None = None            # of the outermost one: where the originals are
        self.kept = False                       # ... and that they must stay

    def backup(self, p: Path, data: bytes) -> Path:
        r = self.root
        if r.dir is None:
            r.dir = Path(tempfile.mkdtemp(prefix="kicad_mcp_undo_"))
        b = r.dir / f"{len(list(r.dir.iterdir()))}_{p.name[-100:]}"
        b.write_bytes(data)
        return b

    def before(self, p: Path):
        """Something in this transaction is about to write p."""
        now, data = _state(p)
        f = self.files.get(p)
        if f is None or f.last is _UNWRITTEN and not _same(now, f.old):  # changed by others before we began
            self.files[p] = _File(now, None if data is None else self.backup(p, data))
        elif f.last is not _UNWRITTEN and not _same(now, f.last):
            f.foreign = True
        self.files[p].writing = True

    def after(self, p: Path):
        f, now = self.files[p], _state(p)[0]
        if f.last is not _UNWRITTEN or not _same(now, f.old):
            f.last = now
        f.writing = False

    def take_over(self, inner: "_Transaction"):
        """The changes of an inner transaction are part of this one now."""
        self.boards |= inner.boards
        self.sheets |= inner.sheets
        for p, f in inner.files.items():
            g = self.files.get(p)
            if g is None or g.last is _UNWRITTEN and not _same(f.old, g.old):
                self.files[p] = f
                continue
            g.foreign |= f.foreign or g.last is not _UNWRITTEN and not _same(f.old, g.last)
            if f.last is not _UNWRITTEN:
                g.last = f.last
            g.writing |= f.writing


_OPEN: list[_Transaction] = []      # innermost last
_ON_ROLLBACK: list = []


def on_rollback(fn):
    """Call fn(board paths used in the transaction) after its files are back."""
    _ON_ROLLBACK.append(fn)
    return fn


def _state(p: Path) -> tuple[tuple | None, bytes | None]:
    """(what p is now, comparable; its content if it is a file)."""
    if p.is_symlink():
        return ("link", os.readlink(p)), None
    try:
        data = p.read_bytes()
        return ("file", hashlib.sha256(data).hexdigest(), p.stat().st_mode), data
    except FileNotFoundError:
        return None, None


def _same(a: tuple | None, b: tuple | None) -> bool:
    return a == b or bool(a and b) and a[:2] == b[:2]


class _CtrlC:
    """Ctrl-C while a transaction is open. The first one stops the operation as always; later ones, and any
    that comes while one file is copied or written or a transaction is being ended, wait until that is done, or an
    impatient second one would stop the undoing half-way. Only in the main thread, where Python delivers them."""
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
def external(*paths: str | Path, follow: bool = True):
    """Around a write by something outside this module: remember these files as they are, and afterwards
    what was written, so that the transaction can undo it. No effect outside a transaction."""
    tx = _OPEN[-1] if _OPEN else None
    ps = [Path(os.path.realpath(p) if follow else os.path.abspath(p)) for p in paths] if tx else []
    with _CTRL_C.waits():
        for p in ps:
            tx.before(p)
    try:
        yield
    finally:
        with _CTRL_C.waits():
            for p in ps:
                tx.after(p)


def use_board(board_path: str | Path):
    """Note that the running transaction works on this board: on rollback the board in memory and its
    project settings, which edits change before anything is saved, are dropped too."""
    if _OPEN:
        _OPEN[-1].boards.add(os.path.abspath(board_path))


def _put_back(p: Path, f: _File) -> str | None:
    """Undo what the transaction did to p. Returns why not, if it must not."""
    now = _state(p)[0]
    if _same(now, f.old) or f.last is _UNWRITTEN and not f.writing:
        return None
    if f.foreign or not (f.writing or _same(now, f.last)):
        return "another program changed it meanwhile; that newer version was left alone"
    if f.old is None:
        p.unlink()
    elif f.old[0] == "link":
        p.unlink(missing_ok=True)
        os.symlink(f.old[1], p)
    else:
        _replace(p, f.backup.read_bytes(), f.old[2])
    return None


def _undo(tx: _Transaction) -> tuple[list[str], KeyboardInterrupt | None]:
    """Put every file back. One that fails does not stop the others, nor does Ctrl-C: it is returned, to
    be raised when the files are back."""
    problems, interrupt, tries = [], None, 0
    todo = sorted(tx.files, key=lambda p: tx.files[p].old is None)  # from the end: deleting frees disk space
    while todo:
        p = todo[-1]
        f = tx.files[p]
        try:
            why = _put_back(p, f)
        except KeyboardInterrupt as e:
            interrupt, tries = e, tries + 1
            if tries < 5:
                continue
            why = "interrupted"
        except OSError as e:
            why = str(e)
        if why:
            problems.append(f"{p}: {why}" + (f" (the original is in {f.backup})" if f.backup else
                                             " (it did not exist before)" if f.old is None else ""))
        else:
            del tx.files[p]
        todo.pop()
        tries = 0
    return problems, interrupt


def _close(tx: _Transaction, undo: bool, error: BaseException | None):
    """End the innermost transaction. Raises only when undoing it was not complete or was interrupted;
    the operation's own error is then named first."""
    problems, interrupt = _undo(tx) if undo else ([], None)
    stale = []
    tx.root.kept |= bool(problems)
    if undo:
        for fn in _ON_ROLLBACK:
            try:
                fn(tx.boards)
            except Exception as e:      # the others still have to run
                stale.append(f"{type(e).__name__}: {e}")
    if len(_OPEN) > 1:
        _OPEN[-2].take_over(tx)
    _OPEN.remove(tx)        # only now: interrupted before this, transaction() does it all again
    if not _OPEN and tx.dir and not tx.kept:
        shutil.rmtree(tx.dir, ignore_errors=True)
    text = "\n".join(["Not every file could be put back as it was: " + "; ".join(problems)] * bool(problems)
                     + ["What KiCad holds in memory could not be undone, restart the server before the next "
                        "change: " + "; ".join(stale)] * bool(stale))
    stop = interrupt or (error if error is not None and not isinstance(error, Exception) else None)
    if stop is not None:            # Ctrl-C stays Ctrl-C
        if text:
            stop.add_note(text)
            print(text, file=sys.stderr)
        if stop is not error:
            raise stop from error
    elif text:
        raise RollbackError(f"{error}\n{text}" if error is not None else text) from error


def _check_labels(tx: _Transaction):
    for p in sorted(tx.sheets & tx.files.keys()):
        if p.exists():
            old = tx.files[p].backup
            sch_labels.refuse_new_pairs(old.read_text(encoding="utf-8") if old else "",
                                        p.read_text(encoding="utf-8"), f"this change to {p.name}")


@contextmanager
def transaction(dry_run: bool = False):
    """All the file changes made inside happen, or none: an exception (or dry_run, at the end) puts back
    every file written, created or deleted through this module or inside external(), and drops the boards
    used. A file somebody else changed after us is left alone and named in a RollbackError, with where our
    original is. A transaction inside another is part of it: its failure undoes its own changes, and the
    outer one's failure undoes them all.
    At the end of the outermost one a schematic that now has a point with two label names, where it had
    none, counts as a failure: a step in between may, and a pair that was there before stays editable."""
    outermost = not _OPEN
    tx = _Transaction(_OPEN[-1] if _OPEN else None)
    try:
        if outermost:
            _CTRL_C.start()
        _OPEN.append(tx)
        try:
            yield
            if outermost:
                _check_labels(tx)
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
