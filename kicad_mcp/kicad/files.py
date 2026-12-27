"""Writing a design file: whole, or not at all.

write_text / write_bytes put the new content in a file beside the old one and then swap the two, so a kill, a full disk
or a crash halfway leaves the old file as it was. Every tool that writes a schematic, board, project, library, rules or
settings file of the user's goes through here; KiCad saves a board the same way itself (save_board looks at its answer).
Inside `with held_back():` the writes wait in memory until the block has ended without an error: a tool that changes a
sheet in many steps writes it once, or not at all. What reads a design file in such a tool uses read_text.
"""
from __future__ import annotations

import contextvars
import errno
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_TRIES, _WAIT_S = 5, 0.1        # Windows: a virus scanner or indexer holds a new file for a moment
_HELD: contextvars.ContextVar[dict | None] = contextvars.ContextVar("held", default=None)     # {file: its new content}


def _real(path) -> Path:
    return Path(os.path.realpath(path))         # through a link: the file it points to is replaced, not the link


def read_text(path: str | Path) -> str:
    """The file's text, with what held_back() keeps for it already in."""
    held = _HELD.get()
    if held and (data := held.get(_real(path))) is not None:
        return data.decode("utf-8").replace("\r\n", "\n")
    return Path(path).read_text(encoding="utf-8")


def write_text(path: str | Path, text: str, newline: str | None = None) -> None:
    """write_bytes for text, in UTF-8. newline: how a line ends in the file; None: as the file has it now, \\n in a new
    one."""
    if newline is None:
        try:
            with open(path, "rb") as f:
                newline = "\r\n" if b"\r\n" in f.read(4096) else "\n"
        except OSError:             # not there yet, or not to be read: writing says what is wrong
            newline = "\n"
    write_bytes(path, text.replace("\n", newline).encode("utf-8") if newline != "\n" else text.encode("utf-8"))


def write_bytes(path: str | Path, data: bytes) -> None:
    """Make data the content of the file: all of it, or an error and the file as it was. The file keeps its permissions."""
    held = _HELD.get()
    if held is not None:
        held[_real(path)] = data
    else:
        _swap(_real(path), data)


@contextmanager
def held_back():
    """Writes made inside go to the disk when the block ends, each file once; after an error none does."""
    if _HELD.get() is not None:     # inside another one: that one writes
        yield
        return
    held: dict = {}
    token = _HELD.set(held)
    try:
        yield
    finally:
        _HELD.reset(token)
    for path, data in held.items():
        _swap(path, data)


def _swap(path: Path, data: bytes) -> None:
    old = path.stat() if path.exists() else None
    if old and not path.is_file():
        raise IsADirectoryError(f"{path} is not a file")
    if old and not os.access(path, os.W_OK):        # the swap itself would not mind
        raise PermissionError(errno.EACCES, "the file is read-only", str(path))
    new = path.with_name(f".{path.name[:100]}.{uuid.uuid4().hex[:12]}.tmp")
    try:
        f = open(new, "xb")
    except PermissionError:
        if not old:
            raise
        with open(path, "r+b") as f:    # a folder that takes no new files: all that is left is to write over the old one
            f.write(data)
            f.truncate()
        return
    try:
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if old:
            os.chmod(new, old.st_mode & 0o7777)
            if hasattr(os, "chown") and (old.st_uid, old.st_gid) != (new.stat().st_uid, new.stat().st_gid):
                try:
                    os.chown(new, old.st_uid, old.st_gid)
                except OSError:         # only the administrator may give a file away
                    pass
        for n in range(_TRIES):
            try:
                os.replace(new, path)
                return
            except PermissionError as e:
                if n == _TRIES - 1:
                    raise PermissionError(errno.EACCES, "another program has the file open (KiCad?), so it can't be "
                                          "replaced; nothing in it was changed. Close it there and try again",
                                          str(path)) from e
                time.sleep(_WAIT_S)
    except BaseException:
        try:
            os.unlink(new)
        except OSError:
            pass
        raise


def save_board(board, path: str | Path, skip_settings: bool = False) -> None:
    """Save a board with KiCad, which writes beside the file and swaps too (seen in 10.0.9), and says False when it
    could not. skip_settings: leave the project file alone."""
    import pcbnew
    if not pcbnew.SaveBoard(str(path), board, skip_settings):
        raise OSError(errno.EIO, "KiCad could not save the board (is the disk full, or the file open or read-only?); "
                      "the file is as it was", str(path))
