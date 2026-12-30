"""Compiles a firmware project's folder, whatever it is built with, and reads the result: errors by file and line, how much of
the chip's flash and RAM is taken, and the ELF. run_firmware uses it when it is given a folder.

The kind is told by a file at the top of the folder, in this order:
  boardman.json    a project of create(firmware=...) for an STM32 or an AVR (it names the compiler): the compiler alone, on
                   every source in src/ and vendor/, with the flags of cc.flags and ld.flags
  platformio.ini   PlatformIO         target: an environment
  CMakeLists.txt   CMake              target: a configure preset, or else a target of the build
  Makefile         make               target: a target
  *.ino            arduino-cli        target: the board (arduino:avr:uno), unless sketch.yaml has it

Any other build system, or another way to call one of these: `command`. The ELF is then the one that the command left in the folder.

A Makefile, a CMakeLists.txt and the like are programs: building runs what they say, with the user's rights. So only the
folder that the call names is built, never one found above or below it, and `files` writes program sources alone.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Annotated

from pydantic import Field
from typing_extensions import TypedDict

from . import fw_tools
from .elf_info import Elf
from .fwsim import EM_AVR, elf_image

BUILD_S = 300.0                 # wall seconds a build may take
SOURCES = (".c", ".cc", ".cpp", ".cxx", ".s", ".S", ".h", ".hh", ".hpp", ".ino")
COMPILED = (".c", ".cc", ".cpp", ".cxx", ".s", ".S")
CPP = (".cc", ".cpp", ".cxx")
OWN = "boardman.json"
LOG = "boardman-build.log"      # in the project's folder: all that the last build printed
TAIL = 25                       # lines of output shown when no error in it was understood
PC = {3, 6, 62, 183}            # ELF machines of a computer: x86, x86-64, ARM64

_FILE = r"(?P<file>(?:[A-Za-z]:)?[^:\n*?\"<>|]+)"
_DIAG = re.compile(rf"^{_FILE}:(?P<line>\d+):(?:(?P<col>\d+):)?\s+(?P<kind>fatal error|error|warning):\s+(?P<text>.*?)(?:\s+\[(?P<flag>-W[^\]]+)\])?$", re.I)
_LINK = re.compile(rf"^(?:.*?\bld(?:\.exe)?:\s+)?{_FILE}:(?:(?P<line>\d+):)?(?:\([^)]*\):)?\s*(?P<text>(?:undefined reference to|multiple definition of|more undefined).*)$")
_LD = re.compile(r"^\S.*?\bld(?:\.exe)?:\s+(?P<text>(?!.*(?:in function|warning:|(?i:note:))).*)$")
_LD_WARN = re.compile(r"^\S.*?\bld(?:\.exe)?:\s+(?:.*?\s)?warning:\s+(?P<text>.*)$")
_DRIVER = re.compile(r"^(?:.*?[-\\/])?(?:gcc|g\+\+|cc1|cc1plus)(?:\.exe)?:\s+(?:fatal )?error:\s+(?P<text>.*)$", re.I)
_CMAKE = re.compile(r"^CMake (?P<kind>Error|Warning)(?: \(dev\))?(?: at (?P<file>.+?):(?P<line>\d+)(?: \([^)]*\))?)?:\s*(?P<text>.*)$")
_MAKE = re.compile(rf"^(?:{_FILE}:(?P<line>\d+): )?\*\*\* (?P<text>.*?)(?:\s+Stop\.)?$")
_MAKE_END = re.compile(r"^(?:.*?make(?:\.exe)?(?:\[\d+\])?|ninja): (?:\*\*\* |error: )(?P<text>.*?)(?:\s+Stop\.)?$", re.I)     # C:\...\make.EXE


class Options(TypedDict, total=False):
    """How run_firmware compiles a folder."""
    __pydantic_config__ = {"extra": "forbid"}
    files: Annotated[dict[str, str], Field(description="program sources written first: {'src/main.c': its whole new text}")]
    target: Annotated[str, Field(description="make or CMake target, CMake preset, PlatformIO environment, or Arduino board (arduino:avr:uno)")]
    args: Annotated[list[str], Field(description="more arguments for the build program")]
    command: Annotated[list[str], Field(description="build with this instead, run in the folder: ['west', 'build', '-b', 'nucleo_f411re']")]
    compiler: Annotated[str, Field(description="for create(firmware=...)'s projects: another GCC, by path or name")]
    only: Annotated[bool, Field(description="compile, don't run")]
    timeout_s: float


TYPES = {"files": dict, "target": str, "args": list, "command": list, "compiler": str, "only": bool, "timeout_s": (int, float)}


class Kind:
    """How one sort of project is built: another sort is another entry in KINDS. compiler: where such a project names its compiler."""
    def __init__(self, name: str, marks: tuple, build, compiler: str | None = None):
        self.name, self.marks, self.build, self.compiler = name, marks, build, compiler


def own_facts(folder: Path) -> dict:
    """What create(firmware=...) noted of its project in boardman.json; {} for another's."""
    try:
        d = json.loads((folder / OWN).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as e:
        raise ValueError(f"{folder / OWN} is not valid JSON: {e}") from None
    return d if isinstance(d, dict) else {}


def kind_of(folder: Path) -> Kind:
    if own_facts(folder).get("compiler"):
        return KINDS[0]
    for kind in KINDS[1:]:
        if any(next(folder.glob(m), None) for m in kind.marks):
            return kind
    below = sorted({p.parent.relative_to(folder).as_posix() for k in KINDS for m in k.marks for p in folder.glob(f"*/{m}")})
    raise ValueError(f"{folder} holds nothing that says how to build it: "
                     + ", ".join(m for k in KINDS for m in k.marks) + " (at its top)"
                     + (f". Such a file is in {', '.join(below[:5])}: name that folder if it is the one" if below else
                        ". An STM32CubeIDE, Keil or IAR project: have CubeMX generate it for CMake or Makefile. For a new one: create(firmware=...)"))


# ----------------------------------------------------------------------------- running a build
class Run:
    """The programs of one build: their output together, and the wall time they share."""
    def __init__(self, folder: Path, timeout_s: float):
        self.folder, self.output, self.env = folder, "", fw_tools.environment()
        self.ends, self.limit = time.monotonic() + timeout_s, timeout_s
        self.failed: str | None = None

    def __call__(self, *cmd) -> bool:
        cmd = [str(c) for c in cmd]
        own = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        self.output += f"> {subprocess.list2cmdline(cmd)}\n"
        with subprocess.Popen(cmd, cwd=self.folder, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, **own) as p:
            try:
                text, _ = p.communicate(timeout=max(1.0, self.ends - time.monotonic()))
            except BaseException as e:
                _stop(p)
                text, _ = p.communicate()
                if not isinstance(e, subprocess.TimeoutExpired):
                    raise
                self.failed = f"stopped after {self.limit:g} s (build={{'timeout_s': ...}} allows more)"
            self.output += text.decode("utf-8", errors="replace").replace("\r\n", "\n")
            if p.returncode and not self.failed:
                self.failed = f"{Path(cmd[0]).stem} ended with code {p.returncode}"
        return self.failed is None


def _stop(p: subprocess.Popen) -> None:
    """End a build with everything it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


# ----------------------------------------------------------------------------- the kinds
def _own(run: Run, target: str | None, args: list, compiler: str | None) -> list[Path]:
    if target:
        raise ValueError("a project of create(firmware=...) has one target: leave target out")
    folder = run.folder
    usual = own_facts(folder)["compiler"]
    if usual not in ("arm-none-eabi-gcc", "avr-gcc"):
        raise ValueError(f"{OWN}: compiler must be arm-none-eabi-gcc or avr-gcc, got {usual!r}. For another give build={{'compiler': ...}}")
    gcc = fw_tools.need(compiler or usual)
    src = [p.relative_to(folder).as_posix() for top in ("src", "vendor") for p in sorted((folder / top).rglob("*"))
           if p.suffix in COMPILED and p.is_file()]
    if not src:
        raise ValueError(f"{folder / 'src'} has no C or C++ source")
    (folder / "build").mkdir(exist_ok=True)
    elf = folder / "build" / "firmware.elf"
    elf.unlink(missing_ok=True)
    cpp = ["-lstdc++"] if usual.startswith("arm") and any(s.endswith(CPP) for s in src) else []
    return [elf] if run(gcc, "@cc.flags", *args, *src, "@ld.flags", *cpp, "-o", "build/firmware.elf") else []


def _presets(folder: Path) -> list[str]:
    out = []
    for name in ("CMakePresets.json", "CMakeUserPresets.json"):
        if (folder / name).is_file():
            d = json.loads((folder / name).read_text(encoding="utf-8-sig"))
            out += [p["name"] for p in d.get("configurePresets", []) if not p.get("hidden")]
    return out


def _cmake(run: Run, target: str | None, args: list) -> list[Path]:
    folder, presets = run.folder, _presets(run.folder)
    if (re.search(r"pico_sdk_i(?:nit|mport)", (folder / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")) and not presets
            and not any("PICO_SDK" in str(a) for a in args) and "PICO_SDK_FETCH_FROM_GIT" not in run.env):
        fw_tools.need_pico_sdk()                # first: it brings CMake along
    cmake = fw_tools.need("cmake")
    preset = target if target in presets else presets[0] if presets else None
    out = folder / "build" / preset if preset else folder / "build"
    ask = out / ".cmake" / "api" / "v1"
    (ask / "query").mkdir(parents=True, exist_ok=True)
    (ask / "query" / "codemodel-v2").touch()        # CMake answers with its targets and their files
    how = ["--preset", preset] if preset else []
    if not preset and not (out / "CMakeCache.txt").is_file() and "-G" not in args:
        if not fw_tools.find("ninja") and os.name == "nt":
            fw_tools.need("ninja")                  # else CMake takes Visual Studio, which can't compile this
        how = ["-G", "Ninja"] if fw_tools.find("ninja") else []
    if not run(cmake, "-S", ".", "-B", out, *how, *args):
        return []
    if not run(cmake, "--build", out, "--parallel", *(["--target", target] if target and target != preset else [])):
        return []
    elfs = []
    for index in sorted((ask / "reply").glob("index-*.json"))[-1:]:
        model = json.loads(index.read_text(encoding="utf-8"))["reply"]["codemodel-v2"]["jsonFile"]
        for t in json.loads((ask / "reply" / model).read_text(encoding="utf-8"))["configurations"][0]["targets"]:
            d = json.loads((ask / "reply" / t["jsonFile"]).read_text(encoding="utf-8"))
            if d["type"] == "EXECUTABLE" and not Path(d["paths"]["source"]).is_absolute():     # the project's own, not its SDK's
                elfs += [(out / a["path"]) for a in d.get("artifacts", []) if not a["path"].endswith((".map", ".pdb"))]
    return elfs or _made(run.folder)


def _made(folder: Path, since: float = 0.0) -> list[Path]:
    """The ELF files in the folder: those newer than `since`, or all when none is (the build had nothing to do)."""
    every = [p for p in folder.rglob("*") if p.suffix.lower() in (".elf", ".axf", ".out") and p.is_file()]
    return [p for p in every if p.stat().st_mtime >= since] or every


def _make(run: Run, target: str | None, args: list) -> list[Path]:
    since = time.time() - 2                         # a file's time may be coarser than the clock
    return _made(run.folder, since) if run(fw_tools.need("make"), f"-j{os.cpu_count() or 1}", *args, *([target] if target else [])) else []


def _platformio(run: Run, target: str | None, args: list) -> list[Path]:
    since = time.time() - 2
    ok = run(fw_tools.need("pio"), "run", "-d", ".", *(["-e", target] if target else []), *args)
    out = run.folder / ".pio" / "build"
    return ([out / target / "firmware.elf"] if target else _made(out, since)) if ok else []


def _arduino(run: Run, target: str | None, args: list) -> list[Path]:
    sketch = run.folder / "sketch.yaml"
    if not target and not (sketch.is_file() and re.search(r"^default_(fqbn|profile):", sketch.read_text(encoding="utf-8"), re.M)):
        raise ValueError("an Arduino sketch needs its board: build={'target': 'arduino:avr:uno'} (or default_fqbn in sketch.yaml)")
    if not (run.folder / f"{run.folder.name}.ino").is_file():
        raise ValueError(f"Arduino wants the sketch named like its folder: {run.folder.name}.ino")
    out = run.folder / "build"
    ok = run(fw_tools.need("arduino-cli"), "compile", *(["--fqbn", target] if target else []), "--build-path", out, "--warnings", "default", *args, ".")
    return [p for p in out.glob("*.elf")] if ok else []


KINDS = [Kind("boardman", (OWN,), _own), Kind("PlatformIO", ("platformio.ini",), _platformio, "platform_packages in platformio.ini"),
         Kind("CMake", ("CMakeLists.txt",), _cmake, "a preset or args ['-DCMAKE_TOOLCHAIN_FILE=...'], in a build folder of its own"),
         Kind("make", ("Makefile", "makefile", "GNUmakefile"), _make, "args, where the Makefile has a variable for it: ['CC=/opt/arm/bin/arm-none-eabi-gcc']"),
         Kind("Arduino", ("*.ino",), _arduino, "the board's core")]


def _command(run: Run, cmd: list) -> list[Path]:
    exe = shutil.which(cmd[0], path=run.env["PATH"]) or shutil.which(str(run.folder / cmd[0]))
    if not exe:
        raise FileNotFoundError(f"build: command: no program {cmd[0]} on PATH or in {run.folder}")
    since = time.time() - 2
    return _made(run.folder, since) if run(exe, *cmd[1:]) else []


# ----------------------------------------------------------------------------- what the compiler said
def read_messages(text: str, folder: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """(errors, warnings, and where make or ninja only says that something failed) of a build's output: {file, line, col, text, flag},
    each once."""
    errors, warnings, ends = [], [], []
    lines = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).replace("\u2018", "'").replace("\u2019", "'").replace("`", "'").splitlines()

    def add(to, m, said):
        d = m.groupdict()
        row = {"file": _short(d["file"], folder) if d.get("file") else None, "line": int(d["line"]) if d.get("line") else None,
               "col": int(d["col"]) if d.get("col") else None, "text": said.strip(), "flag": d.get("flag")}
        row = {k: v for k, v in row.items() if v}
        if row not in to:
            to.append(row)
    for i, ln in enumerate(lines):
        ln = ln.rstrip()
        if ln.startswith("> "):
            continue
        if m := _DIAG.match(ln):
            add(warnings if m["kind"].lower() == "warning" else errors, m, m["text"])
        elif m := _LINK.match(ln) or _DRIVER.match(ln):
            add(errors, m, m["text"])
        elif m := _CMAKE.match(ln):
            said = [m["text"]]
            for more in lines[i + 1:i + 12]:            # its message is indented on the lines below
                if more.strip() and not more.startswith("  ") or more.startswith("Call Stack"):
                    break
                said.append(more.strip())
            add(errors if m["kind"] == "Error" else warnings, m, " ".join(x for x in said if x))
        elif m := _LD_WARN.match(ln):
            add(warnings, m, m["text"])
        elif m := _LD.match(ln):
            add(errors, m, m["text"])
        elif (m := _MAKE_END.match(ln)) or (m := _MAKE.match(ln)):
            add(ends, m, m["text"])
    return errors, warnings, ends


def _short(name: str, folder: Path) -> str:
    """A file's name as seen from the project."""
    p = Path(name.strip())
    try:
        p = (folder / p).resolve()
        return p.relative_to(folder.resolve()).as_posix()
    except (ValueError, OSError):
        return name.strip().replace("\\", "/")


# ----------------------------------------------------------------------------- the result
def sizes(elf: Path, limits: dict | None) -> dict:
    """{flash: {used, of, percent}, ram: ...} in bytes; without `of` where the chip's size isn't known."""
    e = Elf(elf)
    used = {"flash": e.flash, "ram": e.ram}
    if e.machine == EM_AVR:                         # its EEPROM and fuses are sections of the ELF as well
        used["flash"] = sum(len(s["data"]) for s in elf_image(str(elf))["segments"] if s["space"] == "flash")
    return {k: {"used": n, **({"of": limits[k], "percent": round(100 * n / limits[k], 1)} if (limits or {}).get(k) else {})} for k, n in used.items()}


def write_files(folder: Path, files: dict) -> None:
    """The caller's sources, into the project. All are checked before the first is written."""
    todo = []
    for name, text in files.items():
        path = (folder / str(name)).resolve()
        if not path.is_relative_to(folder.resolve()) or Path(str(name)).is_absolute():
            raise ValueError(f"files: {name!r} is outside {folder}")
        if path.suffix not in SOURCES:
            raise ValueError(f"files: {name!r}: only program sources are written here ({', '.join(SOURCES)}); what says how to build is yours to edit")
        if not isinstance(text, str):
            raise TypeError(f"files: {name!r}: the whole text of the file")
        todo.append((path, text))
    # make on Windows compares whole seconds: a source written in the second of the last build looks no newer, and the old program runs
    last = max((p.stat().st_mtime for p in _made(folder)), default=0.0) if todo else 0.0
    if last - 1 < (now := time.time()) < int(last) + 1:         # its clock is coarser than a file's time: the last build can look later than now
        time.sleep(int(last) + 1.02 - now)
    for path, text in todo:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def check_options(options: dict | None) -> dict:
    options = dict(options or {})
    for k, v in options.items():
        if k not in TYPES:
            raise ValueError(f"build: unknown key {k!r}; it takes {', '.join(TYPES)}")
        if not isinstance(v, TYPES[k]) or isinstance(v, bool) != (k == "only"):
            raise TypeError(f"build: {k} is of the wrong type: {v!r}")
    if not 0 < options.get("timeout_s", BUILD_S) <= 3600:
        raise ValueError("build: timeout_s must be in (0, 3600]")
    for k in ("args", "command"):
        if any(not isinstance(a, str) for a in options.get(k, [])):
            raise TypeError(f"build: {k} is a list of texts")
    if "command" in options and (beside := {"target", "args", "compiler"} & {*options}) or options.get("command") == []:
        raise ValueError(f"build: command is the whole build: {', '.join(sorted(beside)) or 'nothing'} can't go with it" if options["command"] else "build: command is empty")
    return options


def build(project: str, options: dict | None = None, limits: dict | None = None) -> dict:
    """Compile the project in this folder. options: {files, target, args, timeout_s}; limits: the chip's {flash, ram} in bytes.
    Returns {ok, kind, elf (a list when there are several), flash, ram, errors, warnings, log, seconds}."""
    options, folder = check_options(options), Path(project).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"No folder {folder}")
    kind = Kind("command", (), None) if "command" in options else kind_of(folder)
    if kind.compiler and options.get("compiler"):
        raise ValueError(f"build: compiler isn't supported for a {kind.name} folder, which names its own: {kind.compiler}")
    write_files(folder, options.get("files") or {})
    run, t = Run(folder, options.get("timeout_s", BUILD_S)), time.monotonic()
    if kind.build is None:
        elfs = _command(run, options["command"])
    else:
        own = {"compiler": options.get("compiler")} if kind is KINDS[0] else {}
        elfs = kind.build(run, options.get("target"), options.get("args") or [], **own)
    elfs = [p for p in elfs if p.is_file() and p.read_bytes()[:4] == b"\x7fELF"]
    chips = [p for p in elfs if Elf(p).machine not in PC]
    log = folder / LOG
    log.write_text(run.output, encoding="utf-8")
    errors, warnings, ends = read_messages(run.output, folder)
    out = {"ok": run.failed is None and bool(chips), "kind": kind.name, "elf": None}
    if out["ok"]:
        out["elf"] = str(chips[0]) if len(chips) == 1 else [str(p) for p in chips]
        if len(chips) == 1:
            out |= sizes(chips[0], limits)
        errors = []                                 # make -k and the like: it was built all the same
    else:
        out["why"] = run.failed or ("it was compiled for this computer, not for a chip: the project needs its cross-compiler named (CMake: a "
                                    "preset or a toolchain file)" if elfs else "the build ended well, but there is no ELF file in the folder")
        if lib := fw_tools.missing_library(run.output):
            out["why"] += f": {lib}"
        if not errors:
            errors = ends
            out["output"] = run.output.splitlines()[-TAIL:]
    return {**out, "errors": errors, "warnings": warnings, "log": str(log), "seconds": round(time.monotonic() - t, 1)}
