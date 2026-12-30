#!/usr/bin/env python3
"""Installs what boardman needs, from the list in dependencies.json. Any Python from 3.9 on can run it; it needs nothing else.

    python3 install.py                    for using boardman: boards and simulation
    python3 install.py dev                for working on boardman: all that its tests need too
    python3 install.py all                everything; or name groups and single items: python3 install.py firmware chips
    python3 install.py --check            changes nothing: says what is there, too old or missing, and what that blocks
    python3 install.py --dry-run          changes nothing: says what would be installed, how large it is and where it goes

It shows the plan and asks first. What is there and good enough stays as it is, so it can be run again at any time. One that fails
doesn't stop the others and is named at the end. No program's name, version or address is written here: they are all in
dependencies.json, and docs/setup.md says what the words in there mean.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import glob
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIST = HERE / "dependencies.json"
SETTINGS = "environment.json"       # in the tools folder: what boardman adds to its environment when it starts (kicad_mcp/installed.py)
TRIES, WAIT_S = 3, 5                # for all that comes over the network
APT_GET = ["apt-get", "-o", "DPkg::Lock::Timeout=300", "-o", f"Acquire::Retries={TRIES}"]
VERSION = r"(\d+(?:\.\d+)+)"
LAST_LINES = 12                     # of what a failed command said

UNSATISFIED = """import json, sys
from importlib.metadata import version, PackageNotFoundError
from pip._vendor.packaging.requirements import Requirement
bad = []
for r in map(Requirement, json.loads(sys.argv[1])):
    try:
        v = version(r.name)
    except PackageNotFoundError:
        v = None
    if v is None or not r.specifier.contains(v, prereleases=True):
        bad.append(f"{r.name} {v or 'missing'}")
print(json.dumps(bad))"""


class Failed(Exception):
    """An item that can't be installed; the message says why and what to do."""


class Refused(Failed):
    """The same, when another try can't change it."""


# ----------------------------------------------------------------------------- which computer this is
def os_release() -> dict:
    try:
        lines = Path("/etc/os-release").read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    return {k: v.strip('"') for k, _, v in (ln.partition("=") for ln in lines) if v}


def system_names(system: str = "", machine: str = "", release: dict | None = None) -> list[str]:
    """What dependencies.json may call this computer, the narrowest name first: ubuntu-24.04-x86_64, ubuntu-24.04, ubuntu, debian, linux."""
    system = system or platform.system()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get((machine or platform.machine()).lower(), (machine or platform.machine()).lower())
    names = [{"Windows": "windows", "Darwin": "macos"}.get(system, system.lower())]
    if system == "Linux":
        r = os_release() if release is None else release
        ids = [r.get("ID", ""), *r.get("ID_LIKE", "").split()]
        names = [f"{ids[0]}-{r.get('VERSION_ID', '')}", *ids, *names]
    return [n for name in names if name.strip("-") for n in (f"{name}-{machine}", name)]


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def said(text: str) -> str:
    return "\n".join([ln for ln in text.splitlines() if ln.strip()][-LAST_LINES:])


# ----------------------------------------------------------------------------- the list, for this computer
class Dependencies:
    """dependencies.json as it applies here: its items with this system's own fields, its folders, and where each item was found."""

    def __init__(self, data: dict, systems: list[str], env: dict, here: Path = HERE):
        self.systems, self.env, self.here = systems, dict(env), here
        self.groups, self.next = data["groups"], data["next"]
        self.items = {name: self._for_here(name, d) for name, d in data["items"].items()}
        self.folders = {"here": [str(here)], "this_python": [sys.executable], "codename": [self._codename()]}
        for name, by_system in data["folders"].items():
            ways = next((by_system[s] for s in [*systems, "any"] if s in by_system), [])
            found = [p for p in map(self._from_env, ways) if p]
            self.folders[name] = found[:1] if by_system.get("first") else found
        self.tools = Path(self.folders["tools"][0])
        self.first_path = self.env.get("PATH", "")
        self.added = self._added()          # what an earlier run found out
        self.found: dict[str, str] = {}

    def _for_here(self, name: str, d: dict) -> dict:
        on = d.get("on")
        own = next((on[s] for s in self.systems if s in on), None) if on else {}
        return {"name": name, "needs": [], **{k: v for k, v in d.items() if k != "on"}, **(own or {})}

    def _codename(self) -> str:
        r = os_release()
        return r.get("UBUNTU_CODENAME") or r.get("VERSION_CODENAME", "")

    def _from_env(self, path: str) -> str | None:
        """The path with its $NAMES filled in, or None if one of them isn't set."""
        names = re.findall(r"\$(?:\{([^}]+)\}|(\w+))", path)
        values = {a or b: self.env.get(a or b) or self.env.get((a or b).upper()) for a, b in names}      # Windows writes them in capitals here
        if not all(values.values()):
            return None
        path = re.sub(r"\$(?:\{([^}]+)\}|(\w+))", lambda m: values[m[1] or m[2]].replace("\\", "/"), path)
        return os.path.expanduser(path).replace("\\", "/") if path.startswith("~") else path

    def _added(self) -> dict:
        try:
            d = json.loads((self.tools / SETTINGS).read_text(encoding="utf-8"))
            return {"set": {k: v for k, v in d["set"].items() if os.path.exists(v)}, "path": [p for p in d["path"] if os.path.isdir(p)]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"set": {}, "path": []}

    def fill(self, text: str, **more) -> list[str]:
        """The text with every {name} filled in: a folder of the list, or where an item was found ({name:dir}: the folder that is in).
        A folder can be in several places, so the answer is a list; empty if one of the names isn't known here."""
        out = [str(text)]
        for whole, name, part in re.findall(r"(\{([\w.+-]+)(:dir)?\})", str(text)):
            if name in more:
                values = [more[name]]
            elif name in self.folders:
                values = self.folders[name]
            else:
                values = [self.found.get(name, "")]
            values = [(str(Path(v).parent) if part else str(v)) for v in values if v]
            out = [o.replace(whole, v) for o in out for v in values]
        return out

    def one(self, text: str, **more) -> str:
        """The one of fill()'s that is there, or else the first, for what is written or run."""
        if not (ways := self.fill(text, **more)):
            raise Failed(f"{text}: not known yet, because what it names isn't installed")
        return next((w for w in ways if os.path.exists(w)), ways[0])

    def places(self, patterns: list[str]) -> list[str]:
        """What is there of the paths, the newest version of each first. They may have * in them."""
        out = []
        for p in patterns:
            for way in self.fill(p):
                out += sorted(glob.glob(way), key=numbers, reverse=True) if re.search(r"[*?\[]", way) else [way] * os.path.exists(way)
        return [os.path.normpath(p) for p in out]

    def chosen(self, names: list[str], without: list[str] = ()) -> list[dict]:
        """The items of these groups, or by their own name, each after the ones it needs."""
        known = [*self.groups, *self.items]
        if bad := [n for n in [*names, *without] if n not in [*known, "all"]]:
            raise SystemExit(f"no group or item {', '.join(bad)}. Groups: {', '.join(self.groups)}. Items: {', '.join(self.items)}")
        names = names or [g for g, d in self.groups.items() if d.get("default")]
        names = [n for name in names for n in (name, *self.groups.get(name, {}).get("with", []))]
        out: dict[str, dict] = {}

        def add(item: dict):
            if item["name"] in out or not set(item.get("only", self.systems)) & set(self.systems) or {item["name"], item["group"]} & set(without):
                return
            for n in item["needs"]:
                add(self.items[n])
            out[item["name"]] = item
        for item in self.items.values():
            if "all" in names or {item["name"], item["group"]} & set(names):
                add(item)
        return list(out.values())


# ----------------------------------------------------------------------------- what is there
class State:
    """How an item stands: ok, missing, old, new, broken (there, but it doesn't work), untold (boardman wasn't told where it is), or
    unsupported (missing, and no way to install it here is known). hidden: a good one is there too, but the bad one comes first on PATH."""

    def __init__(self, how: str, version: str = "", note: str = "", hidden: bool = False):
        self.how, self.version, self.note, self.hidden = how, version, note, hidden
        self.ok = how == "ok"


def run_quietly(cmd: list[str], env: dict | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _which(deps: Dependencies, name: str, folders: list[str], on_path: bool = True) -> str | None:
    """A program by its name, or by a whole path in the list. name may hold others it goes by: make|gmake."""
    for n in name.split("|"):
        if "{" in n or "/" in n:
            if there := deps.places([n]):
                return there[0]
        for path in [deps.first_path if on_path else "", os.pathsep.join([*folders, *deps.added["path"]])]:
            if path and (w := shutil.which(n, path=path)):
                return os.path.abspath(w)
    return None


def _usable(item: dict, v: str | None) -> str | None:
    """What an earlier run wrote down, if the item is still there."""
    if v and "program" in item:
        first = item["program"] if isinstance(item["program"], str) else item["program"][0]
        return v if (os.path.isfile(v) or any(shutil.which(n, path=v) for n in first.split("|"))) else None
    return v if v and os.path.exists(os.path.join(v, item.get("has", "."))) else None


def _look(deps: Dependencies, item: dict, on_path: bool = True) -> tuple[str | None, str]:
    """(where the item is, what is missing of it). A variable that names it wins, as it does in boardman."""
    env = item.get("env")
    theirs = deps.env.get(env) if env else None
    v = theirs or _usable(item, deps.added["set"].get(env) if env else None)
    if "program" in item:
        wanted = item["program"] if isinstance(item["program"], list) else [item["program"]]
        inside = deps.places([*item.get("in", []), *item.get("known", [])])
        if v:
            at = next((w for n in wanted[0].split("|") if (w := shutil.which(n, path=v) if os.path.isdir(v) else shutil.which(v))), None)
            if not at:
                return None, f"{env}={v}: nothing there. Correct it or take it away"
            inside, wanted = [v if os.path.isdir(v) else os.path.dirname(v), *inside], [at.replace(os.sep, "/"), *wanted[1:]]
            if item.get("path") is False and os.path.isdir(v):
                on_path, inside = False, [v]        # boardman looks for all of them in that folder alone
        at = [_which(deps, n, inside, on_path) for n in wanted]
        if gone := [n.split("|")[0] for n, w in zip(wanted, at) if not w]:
            return None, f"no {', '.join(gone)}" if len(wanted) > 1 else ""
        where = at[0]
    elif "folder" in item:
        there = [v] if v else deps.places([*item["folder"], *item.get("known", [])])
        where = next((p for p in there if os.path.exists(os.path.join(p, item.get("has", ".")))), None)
        if v and not where:
            return None, f"{env}={v}: no {item.get('has') or 'folder'} there. Correct it or take it away"
    else:
        where = v or ""
    if "file" in item and not theirs:
        each = [deps.places([f]) for f in item["file"]]
        if not (all(each) if item.get("all") else any(each)):
            return None, f"no {(deps.fill(next(f for f, e in zip(item['file'], each) if not e)) or ['?'])[0]}" if where or item.get("all") else ""
        where = where or next(e[0] for e in each if e)
    return where or None, ""


def check(deps: Dependencies, item: dict) -> State:
    """How the item stands on this computer. Changes nothing but deps.found."""
    s = _check(deps, item)
    if s.how in ("old", "new", "broken") and ("in" in item or "known" in item) and not deps.env.get(item.get("env")):
        bad = deps.found.get(item["name"])
        if (other := _check(deps, item, on_path=False)).ok:
            if "env" in item:
                return other            # its variable names the good one, whatever comes first on PATH
            good = deps.found.pop(item["name"])
            return State(s.how, s.version, f"{s.note}. A good one is there too, {good}, but the other comes first on PATH: take that off PATH", hidden=True)
        if bad:
            deps.found[item["name"]] = bad
    if s.how == "missing" and not {"get", "packages", "comes_with"} & set(item):
        s.how = "unsupported"
    return s


def _check(deps: Dependencies, item: dict, on_path: bool = True) -> State:
    deps.found.pop(item["name"], None)
    if not {"packages", "program", "folder", "file"} & set(item):
        return State("missing")
    if "packages" in item:
        python = deps.found.get("python")
        if not python:
            return State("missing")
        code, out = run_quietly([python, "-c", UNSATISFIED, json.dumps(item["packages"])])
        if code:
            return State("broken", note=said(out))
        if bad := json.loads(out.splitlines()[-1]):
            return State("missing", note=", ".join(bad))
        deps.found[item["name"]] = python
        return State("ok")
    where, note = _look(deps, item, on_path)
    if not where:
        return State("broken" if "Correct it" in note else "missing", note=note)
    version = ""
    if "version" in item:
        code, out = run_quietly([where, *item["version"]])
        m = re.search(item.get("version_is", VERSION), out)
        if not m:
            return State("broken", note=f"{where} doesn't say its version: {said(out) or f'exit code {code}'}")
        version = m[1]
        if "min" in item and numbers(version) < numbers(item["min"]):
            return State("old", version, f"needs {item['min']} or newer; this one is {where}")
        if "below" in item and numbers(version) >= numbers(item["below"]):
            return State("new", version, f"needs one before {item['below']}; this one is {where}")
    if "code" in item:
        code, out = run_quietly([where, "-c", deps.one(item["code"])])
        if code:
            return State(item.get("code_fails", "broken"), version, f"{where}: {said(out).splitlines()[-1]}" if said(out) else "")
    deps.found[item["name"]] = where
    return State("ok", version)


# ----------------------------------------------------------------------------- how it is installed
class Installer:
    """The ways to install something. Each is a method named get_<way>, and gets what dependencies.json says under that name."""

    MANAGERS = {"apt": "apt-get", "deb": "apt-get", "winget": "winget", "choco": "choco", "brew": "brew"}      # way: its program
    ADMIN = ("apt", "deb", "choco")

    def __init__(self, deps: Dependencies, verbose: bool = False):
        self.deps, self.verbose = deps, verbose
        self.log = deps.tools / "install.log"
        self.apt_is_fresh = False

    # what the plan needs to know
    def way(self, item: dict) -> dict | None:
        """The first of the item's ways that this computer has the program for."""
        return next((g for g in item.get("get", []) if all(w not in g or shutil.which(p) for w, p in self.MANAGERS.items())), None)

    def by(self, way: dict) -> str:
        return next(w for w in way if hasattr(self, f"get_{w}"))

    def needs_admin(self, way: dict) -> bool:
        return bool(way.get("admin")) or self.by(way) in self.ADMIN

    def where(self, way: dict) -> str:
        by = self.by(way)
        to = way.get("to") or (way[by] if by == "venv" else "")
        return (self.deps.fill(to) or [""])[0] if to else {"pip": ".venv", "run": ""}.get(by, "the system")

    # doing it
    def install(self, item: dict, way: dict):
        by = self.by(way)
        self.deps.added["set"].pop(item.get("env"), None)       # an earlier run's, which isn't good enough
        self.tried(lambda: getattr(self, f"get_{by}")(way[by], way, item), by in ("run", "pip", "venv", "choco", "brew"))
        if by in ("winget", "choco"):
            self.path_from_registry()
        if then := way.get("then") or item.get("then"):
            # what `then` makes isn't there yet, so only the item itself is looked for
            self.deps.found[item["name"]] = _look(self.deps, {k: v for k, v in item.items() if k not in ("file", "has")})[0] or ""
            for cmd in then:
                self.tried(lambda: self.run([self.deps.one(c, to=self.where(way)) for c in cmd]))

    def tried(self, do, again: bool = True):
        for n in range(TRIES if again else 1):
            try:
                return do()
            except Failed as e:
                if n == TRIES - 1 or not again or isinstance(e, Refused):
                    raise
                time.sleep(WAIT_S * (n + 1))

    def run(self, cmd: list[str], admin: bool = False, cwd: str | None = None):
        if admin and os.name != "nt" and os.geteuid() != 0:
            if not shutil.which("sudo"):
                raise Failed(f"needs administrator rights, and there is no sudo. As root: {' '.join(cmd)}")
            cmd = ["sudo", "env", "DEBIAN_FRONTEND=noninteractive", *cmd]
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "PATH": os.pathsep.join(
            [os.environ.get("PATH", ""), *settings(self.deps, list(self.deps.items.values()))["path"], *self.deps.added["path"]])}
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "ab") as log:
            log.write(f"\n$ {' '.join(cmd)}\n".encode())
            log.flush()
            start = log.tell()
            try:
                code = subprocess.run(cmd, cwd=cwd, env=env, stdout=None if self.verbose else log, stderr=None if self.verbose else subprocess.STDOUT).returncode
            except OSError as e:
                raise Failed(f"{cmd[0]}: {e}") from None
        if code:
            with open(self.log, "rb") as log:
                log.seek(start)
                out = said(log.read().decode("utf-8", "replace"))
            raise Failed(f"`{' '.join(cmd)[:200]}` ended with code {code}" + (f":\n{out}" if out else ""))

    def fetch(self, url: str, want: str, to: Path) -> Path:
        """The file at this address, if it is the one with that hash (sha256:... or md5:..., as its maker publishes it)."""
        kind, _, digest = want.partition(":")
        file = to / url.rsplit("/", 1)[-1]

        def once():
            h = hashlib.new(kind)
            try:
                ask = urllib.request.Request(url, headers={"User-Agent": "boardman-install"})
                with urllib.request.urlopen(ask, timeout=60) as r, open(file, "wb") as f:
                    size, got = int(r.headers.get("Content-Length") or 0), 0
                    while block := r.read(1 << 20):
                        h.update(block)
                        f.write(block)
                        got += len(block)
                        if sys.stdout.isatty() and size:
                            print(f"\r    {got >> 20} of {size >> 20} MB", end="", flush=True)
                    if sys.stdout.isatty() and size:
                        print("\r" + " " * 40 + "\r", end="", flush=True)
            except OSError as e:
                raise Failed(f"{url}: {e}") from None
            if size and got != size:
                raise Failed(f"{url}: the download broke off")
            if h.hexdigest() != digest:
                raise Refused(f"{url} is not the file that dependencies.json names (its {kind} is {h.hexdigest()}): not used")
        self.tried(once)
        return file

    def get_download(self, url: str, way: dict, item: dict):
        """An archive, unpacked into its own folder. strip: how many folders around its content to leave out (1). leave: what of it not to unpack."""
        to = Path(self.deps.one(way["to"]))
        to.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=to.parent, prefix=".part-") as tmp:
            file = self.fetch(url, way["hash"], Path(tmp))
            out = Path(tmp) / "out"
            unpack(file, out, *([way["leave"]] if "leave" in way else []))
            for _ in range(way.get("strip", 1)):
                inside = list(out.iterdir())
                if len(inside) == 1 and inside[0].is_dir():
                    out = inside[0]
            self.put(out, to)

    def put(self, made: Path, to: Path):
        """The finished folder in its place, so that a run that was broken off leaves no half of one."""
        if to.exists():
            shutil.rmtree(to)       # ours: named after the item and its version, and check() found it incomplete
        os.replace(made, to)

    def get_git(self, url: str, way: dict, item: dict):
        """One commit or tag of a repository, without its history."""
        to = Path(self.deps.one(way["to"]))
        to.parent.mkdir(parents=True, exist_ok=True)
        git = [self.deps.found.get("git") or "git", "-c", "core.longpaths=true", "-c", "advice.detachedHead=false"]
        with tempfile.TemporaryDirectory(dir=to.parent, prefix=".part-") as tmp:
            at = Path(tmp) / "out"
            self.run([*git, "init", "-q", str(at)])
            self.tried(lambda: self.run([*git, "-C", str(at), "fetch", "-q", "--depth", "1", url, way["at"]]))
            self.run([*git, "-C", str(at), "checkout", "-q", "FETCH_HEAD"])
            if parts := way.get("submodules"):
                self.tried(lambda: self.run([*git, "-C", str(at), "submodule", "update", "-q", "--init", "--depth", "1", "--", *parts]))
            self.put(at, to)

    def get_apt(self, packages: list[str], way: dict, item: dict):
        self.apt_ready(way, item)
        self.apt_install(packages)

    def apt_ready(self, way: dict, item: dict):
        """Adds the source of the item's own, and stops when apt's version is one that boardman can't use."""
        if repository := way.get("repository"):
            self.add_repository(repository)
        self.apt_refresh()
        m = re.search(r"Candidate:\s*(?:\d+:)?(\d\S*)", run_quietly(["apt-cache", "policy", way["apt"][0]], {**os.environ, "LC_ALL": "C"})[1])
        if m and "min" in item and numbers(m[1]) < numbers(item["min"]):
            raise Refused(f"apt has only {way['apt'][0]} {m[1]} here, and it must be {item['min']} or newer")

    def apt_refresh(self):
        if not self.apt_is_fresh:
            with contextlib.suppress(Failed):       # one bad source of the user's own; what can't be installed then says so itself
                self.run([*APT_GET, "update"], admin=True)
            self.apt_is_fresh = True

    def apt_install(self, packages: list[str]):
        self.apt_refresh()
        self.run([*APT_GET, "install", "-y", "--no-install-recommends", *packages], admin=True)

    def add_repository(self, r: dict):
        """A maker's own package source with its key, unless this computer has it already. One that doesn't work is taken away again: apt
        would stop at it from then on, for the user's own packages too."""
        if any(s in ln for s in r["same_as"] for ln in apt_sources()):
            return
        suite, key = self.deps.one(r["suite"]), f"/usr/share/keyrings/boardman-{r['name']}.gpg"
        source = f"/etc/apt/sources.list.d/boardman-{r['name']}.list"
        try:
            with urllib.request.urlopen(f"{r['url']}/dists/{suite}/InRelease", timeout=60):
                pass
        except urllib.error.HTTPError as e:
            raise Refused(f"{r['url']} has nothing for this system ({suite}): it answers {e.code}") from None
        except OSError as e:
            raise Failed(f"{r['url']}: {e}") from None
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "key").write_bytes(base64.b64decode(r["key"]))
            (Path(tmp) / "list").write_text(f"deb [signed-by={key}] {r['url']} {suite} {r['parts']}\n", encoding="utf-8")
            self.run(["install", "-m", "644", f"{tmp}/key", key], admin=True)
            self.run(["install", "-m", "644", f"{tmp}/list", source], admin=True)
        try:
            # this source alone, so that another one's trouble isn't taken for its own
            self.run([*APT_GET, "update", "-o", f"Dir::Etc::sourcelist={source}", "-o", "Dir::Etc::sourceparts=-", "-o", "APT::Get::List-Cleanup=0", "--error-on=any"], admin=True)
        except Failed:
            self.run(["rm", "-f", source, key], admin=True)
            raise

    def get_deb(self, url: str, way: dict, item: dict):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755)        # apt reads it as a user of its own
            file = self.fetch(url, way["hash"], Path(tmp))
            self.apt_install([str(file)])

    def get_winget(self, name: str, way: dict, item: dict):
        self.run(["winget", "install", "--exact", "--id", name, *(["--version", way["version"]] if "version" in way else []), "--source", "winget",
                  "--silent", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"])

    def get_choco(self, packages: list[str], way: dict, item: dict):
        self.run(["choco", "install", "-y", "--no-progress", *packages, *([f"--version={way['version']}"] if "version" in way else [])])

    def get_brew(self, words: list[str], way: dict, item: dict):
        self.run(["brew", "install", *words])

    def get_venv(self, folder: str, way: dict, item: dict):
        """A Python environment: made with the first of the Pythons in `from` that can run `must`, then `pip` into it."""
        at = Path(self.deps.one(folder))
        python, must = at / ("Scripts/python.exe" if os.name == "nt" else "bin/python"), way.get("must", "")
        if not python.exists() or run_quietly([str(python), "-c", "import pip"])[0]:        # none, or one that was broken off
            if at.exists() and any(at.iterdir()) and not (at / "pyvenv.cfg").exists():
                raise Failed(f"{at} is there and isn't a Python environment: move it away and run this again")
            tried = []
            for base in self.deps.places(way["from"]):
                code, out = run_quietly([base, "-c", must])
                if not code:
                    break
                tried.append(f"{base}: {(said(out).splitlines() or ['?'])[-1]}")
            else:
                raise Failed(f"no Python that can run `{must}`. " + ("; ".join(tried) or f"None at {', '.join(way['from'])}"))
            self.run([base, "-m", "venv", *(["--system-site-packages"] if way.get("system_packages") else []), str(at)])
        elif run_quietly([str(python), "-c", must])[0]:
            raise Failed(f"{at} is there, but its Python can't run `{must}`: it was made with another one. Move it away and run this again")
        if "pip" in way:
            self.run([str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check", *way["pip"]])

    def get_pip(self, packages: list[str], way: dict, item: dict):
        self.run([self.deps.one("{python}"), "-m", "pip", "install", "-q", "--disable-pip-version-check", *packages])

    def get_copy(self, files: str, way: dict, item: dict):
        """Files that are missing at `to`; one that is there stays."""
        to = Path(self.deps.one(way["to"]))
        there = self.deps.places([files])
        if not there:
            raise Failed(f"no {files} on this computer")
        to.mkdir(parents=True, exist_ok=True)
        for f in there:
            if not (to / Path(f).name).exists():
                shutil.copy(f, to)

    def get_run(self, commands: list[list[str]], way: dict, item: dict):
        for cmd in commands:
            self.run([self.deps.one(c) for c in cmd], cwd=str(self.deps.here))

    def path_from_registry(self):
        """What a Windows installer has just added to PATH, which a program that runs already doesn't see."""
        if os.name != "nt":
            return
        import winreg
        for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(root, key) as k:
                    now = os.path.expandvars(winreg.QueryValueEx(k, "Path")[0])
            except OSError:
                continue
            self.deps.added["path"] += [p for p in now.split(os.pathsep) if p and p not in self.deps.added["path"] and p not in self.deps.first_path.split(os.pathsep)]


def apt_sources() -> list[str]:
    """The lines of the package sources that apt uses."""
    out = []
    for p in [Path("/etc/apt/sources.list"), *Path("/etc/apt/sources.list.d").glob("*.list"), *Path("/etc/apt/sources.list.d").glob("*.sources")]:
        with contextlib.suppress(OSError):
            text = p.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"(?im)^Enabled:\s*no", text):
                out += [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    return out


def unpack(file: Path, to: Path, leave: str = r"\Z."):
    """leave: a pattern of the names in the archive that nobody here needs."""
    out = re.compile(leave).search
    if os.name == "nt":
        to = Path("\\\\?\\" + os.path.abspath(to))        # else Windows stops at paths of 260 characters
    to.mkdir()
    if file.suffix == ".zip":
        with zipfile.ZipFile(file) as z:
            z.extractall(to, [n for n in z.namelist() if not out(n)])       # leaves out .. and drive names by itself
        return
    with tarfile.open(file) as t:
        members = [m for m in t.getmembers() if not out(m.name)]
        if hasattr(tarfile, "data_filter"):
            t.extractall(to, members, filter="data")
        else:
            root = to.resolve()
            if bad := [m.name for m in members if root not in [(root / m.name).resolve(), *(root / m.name).resolve().parents]]:
                raise Failed(f"{file.name} would write outside its folder: {bad[0]}")
            t.extractall(to, members)


# ----------------------------------------------------------------------------- what boardman is told
def _same(path: str) -> str:
    """A folder in the one way of writing it that can be compared."""
    return os.path.normcase(os.path.normpath(path))


def settings(deps: Dependencies, items: list[dict]) -> dict:
    """What boardman has to know to find the items: variables, and folders for PATH. What is on PATH already needs neither."""
    out = {"set": {}, "path": []}
    on_path = {_same(p) for p in deps.first_path.split(os.pathsep) if p}
    for item in items:
        where = deps.found.get(item["name"])
        if not where:
            continue
        folder = os.path.dirname(where) if "program" in item else where
        if _same(folder) in {_same(p) for p in deps.places(item.get("known", []))} or "program" in item and item.get("by_path", True) and _same(folder) in on_path:
            continue                    # boardman looks there itself
        if "env" in item and not deps.env.get(item["env"]):
            out["set"][item["env"]] = where
        for name, value in item.get("set", {}).items():
            if not deps.env.get(name):
                out["set"][name] = os.path.normpath(deps.one(value))
        if "program" in item and item.get("path", True) and folder not in out["path"]:
            out["path"].append(folder)
    return out


def told(deps: Dependencies, item: dict) -> bool:
    """Whether what boardman has been told is enough for it to find this one."""
    new = settings(deps, [item])
    same = {k: os.path.normcase(v) for k, v in deps.added["set"].items()}
    return all(same.get(k) == os.path.normcase(v) for k, v in new["set"].items()) and all(p in deps.added["path"] for p in new["path"])


def write_settings(deps: Dependencies, new: dict) -> Path:
    """Beside what earlier runs wrote there, as far as that still exists."""
    old = deps._added()
    both = {"set": {**old["set"], **new["set"]}, "path": list(dict.fromkeys([*new["path"], *old["path"]]))}
    deps.tools.mkdir(parents=True, exist_ok=True)
    at = deps.tools / SETTINGS
    part = at.with_name(at.name + ".part")
    part.write_text(json.dumps(both, indent=1) + "\n", encoding="utf-8")
    os.replace(part, at)
    return at


def for_github(new: dict):
    """The same for the later steps of a GitHub workflow."""
    for name, lines in (("GITHUB_ENV", [f"{k}={v}" for k, v in new["set"].items()]), ("GITHUB_PATH", new["path"])):
        with open(os.environ[name], "a", encoding="utf-8") as f:
            f.writelines(f"{ln}\n" for ln in lines)


# ----------------------------------------------------------------------------- what the person sees
def size(mb: float) -> str:
    return f"{mb / 1000:.1f} GB" if mb >= 1000 else f"{math.ceil(mb) if mb < 1 else round(mb)} MB"


def sizes(items: list[dict]) -> tuple[float, float]:
    """(MB to download, MB on the disk) of these together."""
    return sum(i.get("down", 0) for i in items), sum(i.get("mb", 0) for i in items)


def plain(text: str) -> str:
    return text.replace("`", "")


def short(item: dict) -> str:
    return re.split(r"[:,(]", plain(item["title"]))[0].strip()


WORDS = {"ok": "ok", "missing": "missing", "old": "too old", "new": "too new", "broken": "not working", "untold": "not told", "unsupported": "not here"}


def show(deps: Dependencies, items: list[dict], states: dict[str, State]):
    for group in dict.fromkeys(i["group"] for i in items):
        print(f"\n{group}: {plain(deps.groups[group]['for'])}")
        for i in (i for i in items if i["group"] == group):
            s = states[i["name"]]
            version = f" ({s.version}{f', tested with ' + i['tested'] if 'tested' in i and not s.version.startswith(i['tested']) else ''})" if s.version else ""
            print(f"  {WORDS[s.how]:<12}{plain(i['title'])}{version}")
            if not s.ok:
                print(f"{'':14}blocks: {plain(i['for'])}")
                if s.note:
                    print("".join(f"{'':14}{ln}\n" for ln in s.note.splitlines()), end="")
                if s.how == "unsupported":
                    print(f"{'':14}no way to install it on this system is known here" + (f". By hand: {i['site']}" if "site" in i else ""))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", help="groups or items; `all`; without any, the usual groups")
    ap.add_argument("--without", nargs="+", default=[], metavar="WHAT", help="groups or items to leave out")
    ap.add_argument("--check", action="store_true", help="only say what is there; exit code 1 if something isn't")
    ap.add_argument("--dry-run", action="store_true", help="only say what would be installed")
    ap.add_argument("--yes", action="store_true", help="don't ask")
    ap.add_argument("--no-admin", action="store_true", help="skip what needs administrator rights")
    ap.add_argument("--verbose", action="store_true", help="show what the installers say")
    ap.add_argument("--github", action="store_true", help="also write the settings for the later steps of a GitHub workflow")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")        # what an installer says may hold letters that this screen can't show
    deps = Dependencies(json.loads(LIST.read_text(encoding="utf-8")), system_names(), dict(os.environ))
    items = deps.chosen(a.what or (["all"] if a.check else []), a.without)
    states = {i["name"]: check(deps, i) for i in items}
    if a.check:
        for i in items:
            if states[i["name"]].ok and not told(deps, i):
                states[i["name"]] = State("untold", states[i["name"]].version, f"it is there, {deps.found[i['name']]}, but boardman doesn't know that yet")
    print(f"boardman's dependencies on {os_release().get('PRETTY_NAME') or platform.platform()}")
    show(deps, items, states)
    return finish(deps, items, states, a)


def ways_for(deps: Dependencies, todo: list[dict], states: dict[str, State], installer: Installer, no_admin: bool = False) -> tuple[dict, dict]:
    """How each of these can be installed here, {name: way}, and why the others can't, {name: why}."""
    ways, left = {}, {}
    for i in todo:
        way = {"pip": i["packages"]} if "packages" in i else installer.way(i)
        # one that comes with another is not there yet either, but will be
        never = [d for d in i["needs"] if d in left and deps.items[d].get("comes_with") not in ways or d in states and states[d].how == "unsupported"]
        if never and "comes_with" not in i:
            left[i["name"]] = f"needs {', '.join(short(deps.items[d]) for d in never)} first"
        elif states[i["name"]].hidden:
            left[i["name"]] = states[i["name"]].note
        elif deps.env.get(i.get("env")):
            left[i["name"]] = f"{i['env']} is set to {deps.env[i['env']]}. {states[i['name']].note}"
        elif not way:
            left[i["name"]] = f"it comes with {short(deps.items[i['comes_with']])}, but isn't in the one on this computer" if "comes_with" in i else \
                f"none of {', '.join(sorted({installer.by(g) for g in i['get']}))} is on this computer"
        elif no_admin and installer.needs_admin(way):
            left[i["name"]] = "needs administrator rights"
        else:
            ways[i["name"]] = way
    return ways, left


def names() -> list[str]:
    d = json.loads(LIST.read_text(encoding="utf-8"))
    return [*d["items"], *d["groups"]]


def missing(what: list[str], env: dict) -> tuple[list[dict], list[str]]:
    """For boardman itself: what of this isn't here, [{name, title, down, mb, by, admin}], and why any of it can't be installed here."""
    deps = Dependencies(json.loads(LIST.read_text(encoding="utf-8")), system_names(), env)
    items = deps.chosen(what)
    states = {i["name"]: check(deps, i) for i in items}
    todo, installer = [i for i in items if not states[i["name"]].ok], Installer(deps)
    ways, left = ways_for(deps, [i for i in todo if states[i["name"]].how != "unsupported"], states, installer)
    never = [f"no way to install {short(i)} on this system is known" + (f": {i['site']}" if "site" in i else "") for i in todo if states[i["name"]].how == "unsupported"]
    return ([{"name": i["name"], "title": short(i), "down": i.get("down", 0), "mb": i.get("mb", 0), "by": installer.by(w), "admin": installer.needs_admin(w)}
             for i in todo if (w := ways.get(i["name"]))],
            never + [f"{short(i)}: {left[i['name']]}" for i in todo if i["name"] in left and deps.items[i["name"]].get("comes_with") not in ways])


def finish(deps: Dependencies, items: list[dict], states: dict[str, State], a) -> int:
    todo = [i for i in items if not states[i["name"]].ok and states[i["name"]].how != "unsupported"]
    if a.check:
        gone = [i for i in items if not states[i["name"]].ok]
        print(f"\n{len(items) - len(gone)} of {len(items)} are there." + (f" To add the rest: {command('all' if not a.what else ' '.join(a.what))}" if todo else ""))
        return 1 if gone else 0
    installer = Installer(deps, a.verbose)
    ways, left = ways_for(deps, todo, states, installer, a.no_admin)
    plan(deps, [i for i in todo if i["name"] in ways], ways, installer)
    more = {g: [i for i in deps.chosen([g]) if i["name"] not in states and (i.get("get") or "requirements" in i)]      # what this system can add
            for g in deps.groups if g not in {i["group"] for i in items}}
    if others := [g for g in more if more[g]]:
        print(f"\nNot asked for. To add one: {command(others[0])}")
        print(f"  {'':<13}{'download':>8}{'on disk':>9}")
        for g in others:
            down, mb = sizes(more[g])
            print(f"  {g:<13}{size(down):>8}{size(mb):>9}  {plain(deps.groups[g]['for'])}")
    if a.dry_run:
        return 0
    if ways and not a.yes and not agreed(ways, installer, left):
        return 1
    if ways:
        carry_out(deps, [i for i in todo if i["name"] in ways], ways, installer, states, left)
        for i in todo:
            if "comes_with" in i:               # its other half has only now been installed
                states[i["name"]] = check(deps, i)
                if states[i["name"]].ok:
                    left.pop(i["name"])
                elif i["comes_with"] in states and not states[i["comes_with"]].ok:
                    left[i["name"]] = f"needs {short(deps.items[i['comes_with']])} first"
    new = settings(deps, items)
    at = write_settings(deps, new)
    if a.github:
        for_github(new)
    return tell(deps, items, states, left, at)


def command(what: str = "") -> str:
    here = os.path.realpath(sys.executable)
    name = next((n for n in ("python3", "python") if (w := shutil.which(n)) and os.path.normcase(os.path.realpath(w)) == os.path.normcase(here)), sys.executable)
    return f"{name} {Path(__file__).name} {what}".strip()


def plan(deps: Dependencies, items: list[dict], ways: dict, installer: Installer):
    if not items:
        print("\nNothing to install.")
        return
    print(f"\nTo install:\n  {'':<44}{'download':>8}{'on disk':>9}")
    for i in items:
        way = ways[i["name"]]
        where = installer.where(way)
        print(f"  {short(i):<44}{size(i.get('down', 0)):>8}{size(i.get('mb', 0)):>9}  {installer.by(way)}{f' to {where}' if where else ''}"
              + (", as administrator" if installer.needs_admin(way) else ""))
    down, total = sizes(items)
    free = shutil.disk_usage(next(p for p in [deps.tools, *deps.tools.parents] if p.exists())).free / 1e6
    print(f"  About {size(down)} to download, {size(total)} on the disk, which has {size(free)} free." + (" THAT IS NOT ENOUGH." if free < total * 1.2 else ""))


def agreed(ways: dict, installer: Installer, left: dict) -> bool:
    admin = [n for n, w in ways.items() if installer.needs_admin(w)]
    try:
        said_ = "" if not sys.stdin.isatty() else input("\nInstall these? [y]es, " + ("[w]ithout those that need administrator rights, " if admin else "") + "[n]o: ").strip().lower() or "n"
    except EOFError:            # Windows takes an input that is nothing at all for a terminal
        said_ = ""
    if not said_:
        print("\nNobody is here to say yes: run it with --yes.")
        return False
    if said_.startswith("w") and admin:
        for n in admin:
            del ways[n]
            left[n] = "needs administrator rights"
        return True
    return said_.startswith("y")


def carry_out(deps: Dependencies, items: list[dict], ways: dict, installer: Installer, states: dict, left: dict):
    print(f"\nWhat the installers say goes to {installer.log}")
    deps.tools.mkdir(parents=True, exist_ok=True)
    together(items, ways, installer, states, deps)
    for n, i in enumerate(items, 1):
        name = i["name"]
        if states[name].ok:
            continue
        for d in i["needs"]:
            if d in states and not states[d].ok and "comes_with" in deps.items[d]:
                states[d] = check(deps, deps.items[d])      # what it comes with may have been installed by now
        if lacks := [d for d in i["needs"] if d in states and not states[d].ok]:
            left[name] = f"needs {', '.join(short(deps.items[d]) for d in lacks)} first"
            continue
        print(f"[{n}/{len(items)}] {short(i)} ...", flush=True)
        free = shutil.disk_usage(deps.tools).free
        try:
            if not check(deps, i).ok:           # another item may have brought it
                installer.install(i, ways[name])
                with open(installer.log, "a", encoding="utf-8") as log:
                    log.write(f"\n{name} took {(free - shutil.disk_usage(deps.tools).free) / 1e6:.0f} MB\n")
        except Failed as e:
            left[name] = str(e)
        except Exception as e:      # whatever goes wrong with one, the others are still installed
            left[name] = f"{type(e).__name__}: {e}"
        states[name] = check(deps, i)
        write_settings(deps, settings(deps, [i]))       # at once: a run that is broken off leaves nothing that boardman can't find
        if states[name].ok:
            left.pop(name, None)
        elif name not in left:
            left[name] = f"installed, but {WORDS[states[name].how]}" + (f": {states[name].note}" if states[name].note else "")


def together(items: list[dict], ways: dict, installer: Installer, states: dict, deps: Dependencies):
    """All of apt's packages in one go, which is much faster. If that fails, each item is tried by itself."""
    mine, refused = [], set()
    for i in items:
        if refused & set(i["needs"]):
            refused.add(i["name"])
        elif installer.by(ways[i["name"]]) == "apt":
            try:
                installer.apt_ready(ways[i["name"]], i)
                mine.append(i)
            except Failed:              # it is tried again by itself, and says then what is wrong
                refused.add(i["name"])
    if len(mine) > 1:
        packages = [p for i in mine for p in ways[i["name"]]["apt"]]
        print(f"{len(packages)} packages with apt ...", flush=True)
        try:
            installer.apt_install(packages)
        except Failed as e:
            print(f"  not all at once ({str(e).splitlines()[-1][:150]}): one after the other")
            return
        for i in mine:
            states[i["name"]] = check(deps, i)


def tell(deps: Dependencies, items: list[dict], states: dict, left: dict, at: Path) -> int:
    done = [i for i in items if states[i["name"]].ok]
    print(f"\n{len(done)} of {len(items)} are there. boardman finds them through {at}")
    for i in items:
        if i["name"] in left:
            print(f"\nNOT DONE: {short(i)}\n  blocks: {plain(i['for'])}")
            print("\n".join(f"  {ln}" for ln in left[i["name"]].splitlines()))
            if "site" in i:
                print(f"  By hand: {i['site']}")
    other = [short(i) for i in items if states[i["name"]].how == "unsupported"]
    if other:
        print(f"\nNOT HERE: {', '.join(other)}. No way to install these on this system is known: see above what that blocks.")
    if left:
        print(f"\nRun it again when that is put right: what is done stays done. All of the installers' output: {deps.tools / 'install.log'}")
    if deps.found.get("packages"):
        for n in deps.next:
            print(f"\n{n['for']}:\n  {deps.one(n['run'])}")
    return 1 if left or other else 0


if __name__ == "__main__":
    sys.exit(main())
