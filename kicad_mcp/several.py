"""One call of a family with several things in it: move(footprint=[{...}, {...}]), or add(track={...}, via=[{...}, {...}]).

They run in the order given and answer one by one. What the caller wrote is checked as a whole before the first one runs. A later one may
leave out the file, which is then that of the one before it.

When one fails:
    a family that changes files (PUT_BACK)      every file is put back as it was, so the call did all of it or nothing
    a family that only looks (LOOKS)            its row says why, the others answer all the same
    any other (live, renode, export ...)        what is done can't be taken back: it stops there and says what is done and what isn't"""
from __future__ import annotations

import json
from pathlib import Path

from . import app as _app
from .installed import offers
from .kicad.files import write_bytes

LOOKS = {"calc", "list", "get", "check", "search"}
PUT_BACK = {"add", "set", "delete", "edit", "move", "place", "route", "connect", "tidy", "copy", "import", "library", "sym", "fp"}


def jobs_of(kw: dict) -> list[tuple[str, dict]]:
    """[(kind, its arguments), ...] in the order the caller gave them. A list may arrive as its JSON text."""
    out = []
    for kind, given in kw.items():
        if isinstance(given, str) and given.lstrip()[:1] in ("[", "{"):
            try:
                given = json.loads(given)
            except ValueError:
                pass
        out += [(kind, a) for a in given] if isinstance(given, list) else [(kind, given)] if given is not None else []
    return out


def _with_the_file(jobs: list, kinds: dict) -> list[tuple[str, dict]]:
    """The jobs, each that names no file taking the one before it, where it is of the kind that the job wants."""
    out, last = [], []
    for kind, args in jobs:
        if isinstance(args, dict):
            fields = _app._member_meta(kinds[kind]).arg_model.model_fields
            open_ = [n for n, f in fields.items() if n in _app.THE_FILE and f.is_required()]
            if open_ and not any(k in _app.THE_FILE for k in args):
                want = _app.THE_FILE[open_[0]]
                if hit := next((f for f in reversed(last) if want is None or str(f).lower().endswith(want)), None):
                    args = {open_[0]: hit, **args}
            last += [v for k, v in args.items() if k in _app.THE_FILE and isinstance(v, str)]
        out.append((kind, args))
    return out


def _files(jobs: list) -> dict[Path, bytes]:
    """The design files that the jobs may write, with what is in them now: all of a project's where the file named belongs to one."""
    from .design.checkpoints import _tracked, project_dir
    out: dict = {}
    for _, args in jobs:
        for k, v in args.items():
            if not isinstance(v, str) or k not in (*_app.THE_FILE, "library", "library_path", "footprint"):
                continue
            p = Path(v)
            try:
                if not p.exists() or p.resolve() in out:
                    continue
                pd = project_dir(v)
                found = [pd / f for f in _tracked(pd)]
            except (OSError, ValueError):
                found = []
            for f in (*found, *([p.resolve()] if p.is_file() else [])):
                out.setdefault(f, f.read_bytes())
    return out


def _put_back(was: dict[Path, bytes]) -> None:
    for f, data in was.items():
        if not f.exists() or f.read_bytes() != data:
            write_bytes(f, data)
    _app.forget()


def run(family: str, kinds: dict, jobs: list) -> list:
    """The answers, a row each: [{kind: its answer}, ...]. Pictures come as they are, after a row that names them."""
    jobs = _with_the_file(jobs, kinds)
    ready = []
    for i, (kind, args) in enumerate(jobs, 1):
        try:
            ready.append((kind, kinds[kind], _app._member_args(kinds[kind], args)))
        except (ValueError, TypeError) as e:
            raise ValueError(f"{family}.{kind}, {i} of {len(jobs)}: {e}. Nothing was run.") from e
    was = _files([(k, a) for k, _, a in ready]) if family in PUT_BACK else {}
    out: list = []
    for i, (kind, member, args) in enumerate(ready, 1):
        _app.progress(f"{family}.{kind}, {i} of {len(ready)}")
        try:
            got = _app._briefly(member, _app._ALL[member][0](**args))
        except Exception as e:  # noqa: BLE001 - whatever a tool raises, said with which of them it was
            said = _app.now_names(str(e.args[0]) if isinstance(e, KeyError) and e.args else str(e)).rstrip(".")
            if offers(said) and (family in LOOKS or i == 1):
                raise                   # the user is asked for what is missing, and then the call is made again
            if family in LOOKS:
                out.append({kind: {"error": said}})
                continue
            if family in PUT_BACK:
                _put_back(was)
                raise ValueError(f"{family}.{kind}, {i} of {len(ready)}: {said}. Nothing was changed"
                                 + (": what came before it was taken back." if i > 1 else ".")) from e
            out.append({kind: {"error": said, "done_before_it": i - 1, "not_run": len(ready) - i}})
            break
        out += [{kind: "below"}, *got] if _pictures(got) else [{kind: got}]
    return out


def _pictures(got) -> bool:
    from mcp.server.fastmcp.utilities.types import Audio, Image
    from mcp.types import ContentBlock
    return isinstance(got, (list, tuple)) and any(isinstance(g, (ContentBlock, Image, Audio)) for g in got)
