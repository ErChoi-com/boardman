"""Writing design files: each file whole or not at all, and several files together or not at all.

write_text / write_bytes / delete are for files this package writes itself; record() is for files
pcbnew or a worker process is about to write. Inside `with transaction():` every one of them, made by
any tool, is undone when the block fails (or was only a dry run). What else must be undone with the
files (app's loaded boards) registers itself with on_rollback, so this module needs no pcbnew.
"""
from __future__ import annotations

import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import sexpr as S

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
def _replace(target: Path, data: bytes, mode: int | None = None):
    """Put data at target in one step: a temporary file next to it, then os.replace. Until then the old
    file is untouched. mode: the file mode to give it (default: the old file's, else the umask's)."""
    old = target.stat() if target.exists() else None
    if old and not target.is_file():
        raise OSError(f"{target} is not a regular file")
    if old and mode is None and not os.access(target, os.W_OK):     # os.replace would not mind
        raise PermissionError(f"{target} is read-only")
    tmp = target.with_name(f".{target.name[:100]}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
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
    record(target)
    _replace(target, data)


def write_text(path: str | Path, text: str, newline: str | None = None, stock_guard: bool = False):
    """write_bytes for UTF-8 text. newline as in Path.write_text (None: the platform's line ends)."""
    nl = os.linesep if newline is None else newline
    write_bytes(path, (text.replace("\n", nl) if nl not in ("", "\n") else text).encode("utf-8"), stock_guard)


def delete(path: str | Path):
    """Delete a file (a link: the link)."""
    from . import app
    app.check_not_open(path)
    record(path, follow=False)
    Path(path).unlink()


# ----------------------------------------------------------------------------- several files
class _Transaction:
    def __init__(self):
        self.files: dict[Path, tuple | None] = {}   # path -> what was there: (bytes, mode), (link target,), None
        self.boards: set[str] = set()


_OPEN: list[_Transaction] = []      # innermost last
_ON_ROLLBACK: list = []


def on_rollback(fn):
    """Call fn(board paths used in the transaction) after its files are back."""
    _ON_ROLLBACK.append(fn)
    return fn


def _state(p: Path) -> tuple | None:
    if p.is_symlink():
        return (os.readlink(p),)
    return (p.read_bytes(), p.stat().st_mode) if p.exists() else None


def record(*paths: str | Path, follow: bool = True):
    """Remember these files as they are now, before something outside this module writes them (no
    effect outside a transaction)."""
    for path in paths if _OPEN else ():
        p = Path(os.path.realpath(path) if follow else os.path.abspath(path))
        if p not in _OPEN[-1].files:
            _OPEN[-1].files[p] = _state(p)


def use_board(board_path: str | Path):
    """Note that the running transaction works on this board: on rollback the board in memory and its
    project settings, which edits change before anything is saved, are dropped too."""
    if _OPEN:
        _OPEN[-1].boards.add(os.path.abspath(board_path))


def _restore(files: dict):
    """Put every file back; one that fails does not stop the others."""
    failed = []
    for p, old in sorted(files.items(), key=lambda i: i[1] is not None):  # deleting first frees disk space
        try:
            if _state(p) == old:
                continue
            if old is None:
                p.unlink()
            elif len(old) == 1:
                p.unlink(missing_ok=True)
                os.symlink(old[0], p)
            else:
                _replace(p, *old)
        except OSError as e:
            failed.append(f"{p} ({e})")
    if failed:
        raise RuntimeError("These files could not be put back as they were: " + "; ".join(failed))


@contextmanager
def transaction(dry_run: bool = False):
    """All the file changes made inside happen, or none: an exception (or dry_run, at the end) puts back
    every file written, created or deleted through this module or recorded with it, and drops the boards
    used. A transaction inside another is part of it: its failure undoes its own changes, and the
    outer one's failure undoes them all."""
    tx = _Transaction()
    _OPEN.append(tx)
    done = False
    try:
        yield
        done = not dry_run
    finally:
        _OPEN.pop()
        if _OPEN:
            _OPEN[-1].boards |= tx.boards
            for p, old in tx.files.items():
                _OPEN[-1].files.setdefault(p, old)
        if not done:
            try:
                _restore(tx.files)
            finally:
                for fn in _ON_ROLLBACK:
                    fn(tx.boards)
