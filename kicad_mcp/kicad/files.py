"""Writing a design file: whole, or not at all.

write_text / write_bytes put the new content in a file beside the old one and then swap the two, so a kill, a full disk
or a crash halfway leaves the old file as it was. Every tool that writes a schematic, board, project, library, rules or
settings file of the user's goes through here; KiCad saves a board the same way itself (save_board looks at its answer).
Inside `with held_back():` the writes wait in memory until the block has ended without an error: a tool that changes a
sheet in many steps writes it once, or not at all. What reads a design file in such a tool uses read_text: another program
and a thread started inside see the old file, and what such a thread writes goes to the disk at once.
"""
from __future__ import annotations

import contextvars
import errno
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import older
from .own_names import own_names
from .paths import KICAD5

_TRIES, _WAIT_S = 5, 0.1        # Windows: a virus scanner or indexer holds a new file for a moment
_OPEN_REFUSES = os.name == "nt"        # there a file that another program has open can't be replaced; elsewhere a refusal is the folder's
_HELD: contextvars.ContextVar[dict | None] = contextvars.ContextVar("held", default=None)     # {file: its new content}


def _real(path) -> Path:
    return Path(os.path.realpath(path))         # through a link: the file it points to is replaced, not the link


def read_text(path: str | Path) -> str:
    """The file's text, with what held_back() keeps for it already in, in today's form if an older KiCad wrote it, and a sheet's parts under
    the names they have in this design."""
    held = _HELD.get()
    if held and (data := held.get(_real(path))) is not None:
        return data.decode("utf-8").replace("\r\n", "\n")
    text = Path(path).read_text(encoding="utf-8")
    if text.startswith("EESchema-LIBRARY"):
        return older.today(Path(path), text)
    if text.startswith("EESchema"):
        raise ValueError(f"{Path(path).name}: {KICAD5}")
    text = older.today(Path(path), text) if older.is_older(Path(path), text[:400]) else text
    return own_names(Path(path), text) if str(path).endswith(".kicad_sch") else text


def write_text(path: str | Path, text: str, newline: str | None = None) -> None:
    """write_bytes for text, in UTF-8. newline: how a line ends in the file; None: as the file has it now, \\n in a new
    one."""
    if newline is None:
        try:
            with open(path, "rb") as f:
                newline = "\r\n" if b"\r\n" in f.read(4096) else "\n"
        except OSError:             # not there yet, or not to be read: writing says what is wrong
            newline = "\n"
    write_bytes(path, text.replace("\r\n", "\n").replace("\n", newline).encode("utf-8") if newline != "\n" else text.encode("utf-8"))


def write_bytes(path: str | Path, data: bytes) -> None:
    """Make data the content of the file: all of it, or an error and the file as it was. The file keeps its permissions. The first
    write to a schematic that an older KiCad wrote takes its other sheets along (older.py)."""
    held = _HELD.get()
    if not (held and _real(path) in held) and (more := {f: t for f, t in older.beside(_real(path)).items() if not held or f not in held}):
        with held_back():
            _HELD.get().update({f: t.encode("utf-8") for f, t in more.items()})
            _HELD.get()[_real(path)] = data
        return
    if held is not None:
        held[_real(path)] = data
    else:
        _swap(_real(path), data)


@contextmanager
def held_back():
    """Writes made inside go to the disk when the block ends, each file once; after an error none does. A block inside another one hands its writes
    to that one when it ends, and after an error takes only its own back."""
    outer = _HELD.get()
    held = dict(outer or {})
    token = _HELD.set(held)
    try:
        yield
    finally:
        _HELD.reset(token)
    if outer is not None:
        outer.update(held)
        return
    done: list = []             # [(file, what it held before; None: it wasn't there)]
    try:
        for path, data in held.items():
            before = path.read_bytes() if path.is_file() else None
            _swap(path, data)
            done.append((path, before))
    except BaseException as e:
        for path, before in reversed(done):
            try:
                path.unlink() if before is None else _swap(path, before)
            except OSError as again:
                _add(e, f"{path} was changed before this and could not be put back: {again}")
        raise


class HalfWritten(OSError):
    """The file holds part of the new content, and what it held before could not be put back."""


def _add(e: BaseException, what: str) -> None:
    """Into the error's own text where it has one: a note is not in what a tool answers."""
    if isinstance(e, OSError) and e.strerror:
        e.strerror += "; " + what
    else:
        e.add_note(what)


def _over(path: Path, data: bytes) -> None:
    """Write over the file where it is, for a place that lets no other file take its name. If that fails, what it held is put back."""
    with open(path, "r+b", buffering=0) as f:
        def put(content: bytes) -> None:
            f.seek(0)
            left = memoryview(content)
            while left:
                left = left[f.write(left):]
            f.truncate()
            os.fsync(f.fileno())
        before = f.readall()
        try:
            put(data)
        except BaseException as e:          # a stop from the keyboard too
            try:
                put(before)
            except OSError as again:
                raise HalfWritten(errno.EIO, f"the file could be neither written ({str(e) or type(e).__name__}) nor put back ({again})", str(path)) from e
            raise


def _swap(path: Path, data: bytes) -> None:
    if path.suffix == ".lib":
        raise ValueError(f"{path.name} is a KiCad 5 symbol library, which can be read here and not written: save it as .kicad_sym in KiCad "
                         "(Manage Symbol Libraries, Migrate Libraries) and edit that")
    old = path.stat() if path.exists() else None
    if old and not path.is_file():
        raise IsADirectoryError(f"{path} is not a file")
    if old and not os.access(path, os.W_OK):        # the swap itself would not mind
        raise PermissionError(errno.EACCES, "the file is read-only", str(path))
    if old:
        older.keep(path, data)
    short = path.name.encode("utf-8", "ignore")[:100].decode("utf-8", "ignore")      # a folder's limit for a name is in bytes
    new = path.with_name(f".{short}.{uuid.uuid4().hex[:12]}.tmp")
    try:
        f = open(new, "xb")
    except PermissionError:
        if not old:
            raise
        _over(path, data)       # a folder that takes no new files
        return
    try:
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if old:
            try:
                os.chmod(new, old.st_mode & 0o7777)
            except OSError:             # a mount without permissions of its own
                pass
            if hasattr(os, "chown") and (old.st_uid, old.st_gid) != (new.stat().st_uid, new.stat().st_gid):
                try:
                    os.chown(new, old.st_uid, old.st_gid)
                except OSError:         # only the administrator may give a file away
                    pass
        for n in range(_TRIES):
            try:
                os.replace(new, path)
                return
            except OSError as e:
                if old and (e.errno in (errno.EBUSY, errno.EXDEV) or not _OPEN_REFUSES and isinstance(e, PermissionError)):
                    _over(path, data)   # one file mounted into a container, or a shared folder whose files only their owner may replace
                    os.unlink(new)
                    return
                if not isinstance(e, PermissionError):
                    raise
                if n == _TRIES - 1:
                    raise PermissionError(errno.EACCES, "another program has the file open (KiCad?), so it can't be "
                                          "replaced; nothing in it was changed. Close it there and try again",
                                          str(path)) from e
                time.sleep(_WAIT_S)
    except HalfWritten as e:
        _add(e, f"the whole new content is in {new}")
        raise
    except BaseException:
        try:
            os.unlink(new)
        except OSError:
            pass
        raise


def save_board(board, path: str | Path, skip_settings: bool = False) -> None:
    """Save a board with KiCad, which writes beside the file and swaps too (seen in 10.0.9), and says False when it
    could not. skip_settings: leave the project file alone. A copy of a board that an older KiCad wrote is kept (older.py)."""
    import pcbnew
    written = older.keep(Path(os.path.realpath(path)))
    if not pcbnew.SaveBoard(str(path), board, skip_settings):
        raise OSError(errno.EIO, "KiCad could not save the board (is the disk full, or the file open or read-only?); "
                      "the file is as it was", str(path))
    written()
