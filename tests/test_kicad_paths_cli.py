"""kicad_mcp/kicad/paths.py (where KiCad is, its library tables) and kicad/cli.py (the one kicad-cli runner
and the one launcher of Python workers that run pcbnew).

Why: KiCad was found, its library tables parsed and kicad-cli run in many places, each a little
differently (plan section 4, finding 2); the pcbnew workers' KiCad-series guard read an env var nothing
set, so it never fired; and the explore workers failed on Windows, where KiCad's python ignores
PYTHONPATH and could not import kicad_mcp in the child."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp.kicad import cli, paths

ROOT = Path(__file__).resolve().parents[1]


def _fresh_paths(monkeypatch, name="paths_copy", **env):
    """A new copy of paths.py, its module-level values computed under env (None: unset)."""
    for k, v in env.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(name, ROOT / "kicad_mcp" / "kicad" / "paths.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class _Done:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


class _Recorder:
    """Stands in for subprocess.run: records each call, answers from a list (or raises an exception in it)."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, BaseException):
            raise a
        return a


# ----------------------------------------------------------------------------- the package boundary
def test_kicad_package_imports_neither_app_nor_pcbnew():
    """catches: kicad_mcp/kicad/ reaching back into the server (app) or loading pcbnew outside _pcbnew.py."""
    for f in sorted((ROOT / "kicad_mcp" / "kicad").glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in n.names] if isinstance(n, ast.Import)
                     else [f"{'.' * n.level}{n.module or ''}"] + [a.name for a in n.names]
                     if isinstance(n, ast.ImportFrom) else [])
            assert not any("app" in x.split(".") for x in names), (f.name, names)
            if f.name != "_pcbnew.py":
                assert not any("pcbnew" in x.split(".") for x in names), (f.name, names)


# ----------------------------------------------------------------------------- paths: where KiCad is
def test_config_dir_on_each_platform():
    """catches: a platform sent to another platform's settings folder, KICAD_CONFIG_HOME not winning on
    every platform, or the version folder missing."""
    home = Path("~").expanduser()
    assert paths.config_dir({"APPDATA": "/appdata"}, "win32") == Path("/appdata/kicad/10.0")
    assert paths.config_dir({}, "win32") == home / "kicad" / "10.0"
    assert paths.config_dir({}, "darwin") == home / "Library/Preferences/kicad/10.0"
    assert paths.config_dir({"XDG_CONFIG_HOME": "/xdg"}, "darwin") == home / "Library/Preferences/kicad/10.0"
    assert paths.config_dir({}, "linux") == home / ".config/kicad/10.0"
    assert paths.config_dir({"XDG_CONFIG_HOME": "/xdg"}, "linux") == Path("/xdg/kicad/10.0")
    for plat in ("win32", "darwin", "linux"):
        assert paths.config_dir({"KICAD_CONFIG_HOME": "/cfg", "APPDATA": "/a", "XDG_CONFIG_HOME": "/x"},
                                plat) == Path("/cfg/10.0")
    assert paths.config_dir({"KICAD_CONFIG_HOME": "~/k"}, "linux") == home / "k" / "10.0"


def test_env_overrides_and_defaults(monkeypatch, work):
    """catches: KICAD_BIN / KICAD_SHARE / KICAD_FOOTPRINT_DIR / KICAD_SYMBOL_DIR not taking effect, or the
    defaults not following them (share beside bin, libraries in share)."""
    m = _fresh_paths(monkeypatch, KICAD_BIN=str(work / "bin"), KICAD_SHARE=None, KICAD_FOOTPRINT_DIR=None,
                     KICAD_SYMBOL_DIR=None, KICAD_CONFIG_HOME=str(work / "cfg"))
    assert m.KICAD_BIN == work / "bin"
    assert m.KICAD_SHARE == work / "share" / "kicad"
    assert m.KICAD_CLI == work / "bin" / ("kicad-cli.exe" if os.name == "nt" else "kicad-cli")
    assert m.FOOTPRINT_DIR == work / "share" / "kicad" / "footprints"
    assert m.SYMBOL_DIR == work / "share" / "kicad" / "symbols"
    assert m.KICAD_CONFIG == work / "cfg" / "10.0"
    m = _fresh_paths(monkeypatch, KICAD_SHARE=str(work / "s"), KICAD_FOOTPRINT_DIR=str(work / "fp"),
                     KICAD_SYMBOL_DIR=str(work / "sym"))
    assert (m.KICAD_SHARE, m.FOOTPRINT_DIR, m.SYMBOL_DIR) == (work / "s", work / "fp", work / "sym")


@pytest.mark.skipif(os.name == "nt", reason="PATH lookup is for platforms other than Windows")
def test_kicad_bin_from_path_else_the_windows_default(monkeypatch, work):
    """catches: kicad-cli on PATH not found when KICAD_BIN is unset, or no default at all without it."""
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: str(work / "x" / name) if name == "kicad-cli" else None)
    assert _fresh_paths(monkeypatch, KICAD_BIN=None).KICAD_BIN == work / "x"
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert _fresh_paths(monkeypatch, KICAD_BIN=None).KICAD_BIN == Path(r"C:\Program Files\KiCad\10.0\bin")


def test_kicad_vars(work, monkeypatch):
    """catches: path variables from KiCad's Preferences not read, or a broken kicad_common.json raising
    instead of reading as no variables."""
    f = work / "kicad_common.json"
    f.write_text(json.dumps({"environment": {"vars": {"MY": "/m", "N": 3}}}), encoding="utf-8")
    assert paths.kicad_vars(work) == {"MY": "/m", "N": "3"}
    monkeypatch.setattr(paths, "KICAD_CONFIG", work)
    assert paths.kicad_vars() == {"MY": "/m", "N": "3"}            # default folder read at call time
    for bad in ("{not json", "[]", '{"environment": {}}', '{"environment": {"vars": null}}',
                '{"environment": {"vars": ["a"]}}', '{"environment": 5}'):
        f.write_text(bad, encoding="utf-8")
        assert paths.kicad_vars(work) == {}, bad
    assert paths.kicad_vars(work / "missing") == {}


def test_open_in_gui_and_check_not_open(work, monkeypatch):
    """catches: a file KiCad has open (its ~name.lck beside it) being written, or the override ignored."""
    b = work / "a.kicad_pcb"
    b.write_text("", encoding="utf-8")
    monkeypatch.delenv("KICAD_MCP_ALLOW_OPEN", raising=False)
    assert not paths.open_in_gui(b)
    paths.check_not_open(b)
    (work / "~a.kicad_pcb.lck").write_text("", encoding="utf-8")
    assert paths.open_in_gui(str(b))
    with pytest.raises(RuntimeError, match="a.kicad_pcb is open in KiCad"):
        paths.check_not_open(b)
    monkeypatch.setenv("KICAD_MCP_ALLOW_OPEN", "1")
    paths.check_not_open(b)


def test_gui_exe(monkeypatch, work):
    """catches: a board or schematic opened in the wrong KiCad program."""
    monkeypatch.setattr(paths, "KICAD_BIN", work)
    assert paths.gui_exe("x/a.kicad_pcb") == work / "pcbnew.exe"
    assert paths.gui_exe("a.kicad_sch") == work / "eeschema.exe"
    assert paths.gui_exe("a.kicad_pro") == work / "kicad.exe"


# ----------------------------------------------------------------------------- paths: library tables
def _table(path: Path, kind: str, *rows):
    body = "".join(f'  (lib (name "{n}")(type "KiCad")(uri "{u}")(options "")(descr ""))\n' for n, u in rows)
    path.write_text(f"({kind}_lib_table\n  (version 7)\n{body})\n", encoding="utf-8")
    return path


def test_expand_uri(monkeypatch, work):
    """catches: ${KIPRJMOD} or a KiCad 8/9/10 library folder variable left unexpanded, the process
    environment read when the caller said not to, or an unknown variable dropped."""
    monkeypatch.setattr(paths, "FOOTPRINT_DIR", work / "fp")
    monkeypatch.setattr(paths, "SYMBOL_DIR", work / "sym")
    monkeypatch.setenv("TW_TEST_LIBS", "/libs")
    monkeypatch.delenv("TW_TEST_NOPE", raising=False)
    for v in ("10", "9", "8"):
        assert paths.expand_uri(f"${{KICAD{v}_FOOTPRINT_DIR}}/A.pretty") == work / "fp" / "A.pretty"
        assert paths.expand_uri(f"${{KICAD{v}_SYMBOL_DIR}}/A.kicad_sym") == work / "sym" / "A.kicad_sym"
    assert paths.expand_uri("${KIPRJMOD}/L.pretty", work / "p") == work / "p" / "L.pretty"
    assert paths.expand_uri("${TW_TEST_LIBS}/L.pretty") == Path("/libs/L.pretty")
    assert paths.expand_uri("${TW_TEST_LIBS}/L.pretty", environ=False) == Path("${TW_TEST_LIBS}/L.pretty")
    assert paths.expand_uri("${TW_TEST_NOPE}/L.pretty") == Path("${TW_TEST_NOPE}/L.pretty")
    # only the kinds asked for: a footprint table's ${KICAD10_SYMBOL_DIR} stays as written
    assert paths.expand_uri("${KICAD10_SYMBOL_DIR}/x", kinds=("fp",), environ=False) == Path("${KICAD10_SYMBOL_DIR}/x")


def test_lib_table_and_project_override(monkeypatch, work):
    """catches: a library table misread, the project's table not winning over the global one, or a
    missing table raising."""
    cfg, proj = work / "cfg", work / "proj"
    cfg.mkdir()
    proj.mkdir()
    monkeypatch.setattr(paths, "KICAD_CONFIG", cfg)
    monkeypatch.setattr(paths, "FOOTPRINT_DIR", work / "fp")
    monkeypatch.setattr(paths, "SYMBOL_DIR", work / "sym")
    assert paths.lib_table(cfg / "fp-lib-table") == {}
    assert paths.lib_tables("fp", proj) == {}
    _table(cfg / "fp-lib-table", "fp", ("A", "${KICAD10_FOOTPRINT_DIR}/A.pretty"), ("B", "/g/B.pretty"))
    _table(proj / "fp-lib-table", "fp", ("B", "${KIPRJMOD}/B.pretty"), ("C", "${KIPRJMOD}/C.pretty"))
    assert paths.lib_table(cfg / "fp-lib-table") == {"A": work / "fp" / "A.pretty", "B": Path("/g/B.pretty")}
    assert paths.lib_tables("fp") == {"A": work / "fp" / "A.pretty", "B": Path("/g/B.pretty")}
    assert paths.lib_tables("fp", proj) == {"A": work / "fp" / "A.pretty", "B": proj / "B.pretty",
                                            "C": proj / "C.pretty"}
    _table(cfg / "sym-lib-table", "sym", ("Device", "${KICAD9_SYMBOL_DIR}/Device.kicad_sym"))
    _table(proj / "sym-lib-table", "sym", ("Mine", "${KIPRJMOD}/Mine.kicad_sym"))
    assert paths.lib_tables("sym", proj, environ=False) == {"Device": work / "sym" / "Device.kicad_sym",
                                                            "Mine": proj / "Mine.kicad_sym"}


def test_resolve_fp_lib(monkeypatch, work):
    """catches: a .pretty path, a table nickname or a stock library not found, a table entry whose folder
    is gone hiding the stock library, or a missing library not named."""
    cfg, proj, fp = work / "cfg", work / "proj", work / "fp"
    for d in (cfg, proj / "Mine.pretty", fp / "Stock.pretty", work / "Loose.pretty"):
        d.mkdir(parents=True)
    monkeypatch.setattr(paths, "KICAD_CONFIG", cfg)
    monkeypatch.setattr(paths, "FOOTPRINT_DIR", fp)
    _table(cfg / "fp-lib-table", "fp", ("Stock", "/gone/Stock.pretty"))
    _table(proj / "fp-lib-table", "fp", ("Mine", "${KIPRJMOD}/Mine.pretty"))
    assert paths.resolve_fp_lib(str(work / "Loose.pretty")) == work / "Loose.pretty"
    assert paths.resolve_fp_lib("Mine", proj) == proj / "Mine.pretty"
    assert paths.resolve_fp_lib("Stock") == fp / "Stock.pretty"
    with pytest.raises(FileNotFoundError, match="'Mine' not found"):
        paths.resolve_fp_lib("Mine")                                # no project: its table is not read


# ----------------------------------------------------------------------------- cli: kicad-cli
def test_run_passes_its_arguments(monkeypatch, work):
    """catches: kicad-cli started without its own hidden console, with a terminal stdin, without the
    caller's timeout, or not decoding as UTF-8 when asked."""
    monkeypatch.setattr(paths, "KICAD_CLI", work / "kicad-cli")
    rec = _Recorder(_Done(0, "ok"))
    monkeypatch.setattr(cli.subprocess, "run", rec)
    assert cli.run("pcb", "drc", "x", timeout=7).stdout == "ok"
    cmd, kw = rec.calls[0]
    assert cmd == [str(work / "kicad-cli"), "pcb", "drc", "x"]
    assert kw == {"capture_output": True, "text": True, "timeout": 7, "stdin": subprocess.DEVNULL,
                  "creationflags": cli.NO_WINDOW}
    cli.run("version", utf8=True)
    assert rec.calls[1][1]["encoding"] == "utf-8" and rec.calls[1][1]["errors"] == "replace"
    assert rec.calls[1][1]["timeout"] == 300


def test_run_retries_only_a_start_that_was_stopped(monkeypatch):
    """catches: a kicad-cli stopped while starting (0xC000013A, no output) reported as a failure, a real
    failure retried, or retrying forever."""
    stopped = _Done(cli.STOPPED)
    rec = _Recorder(stopped, stopped, _Done(0, "done"))
    monkeypatch.setattr(cli.subprocess, "run", rec)
    assert cli.run("version").stdout == "done" and len(rec.calls) == 3
    rec = _Recorder(stopped)
    monkeypatch.setattr(cli.subprocess, "run", rec)
    assert cli.run("version").returncode == cli.STOPPED and len(rec.calls) == 3
    rec = _Recorder(_Done(cli.STOPPED, "", "real error"))
    monkeypatch.setattr(cli.subprocess, "run", rec)
    assert cli.run("version").stderr == "real error" and len(rec.calls) == 1
    rec = _Recorder(_Done(1))
    monkeypatch.setattr(cli.subprocess, "run", rec)
    assert cli.run("version").returncode == 1 and len(rec.calls) == 1


def test_run_timeout_and_missing_kicad_cli(monkeypatch, work):
    """catches: a hung kicad-cli not stopped at the timeout, or a missing kicad-cli surfacing as a bare
    OS error."""
    real = subprocess.run
    monkeypatch.setattr(cli.subprocess, "run", _Recorder(subprocess.TimeoutExpired(["kicad-cli"], 5)))
    with pytest.raises(subprocess.TimeoutExpired):
        cli.run("version", timeout=5)
    monkeypatch.setattr(cli.subprocess, "run", real)
    monkeypatch.setattr(paths, "KICAD_CLI", work / "no-such-kicad-cli")
    with pytest.raises(FileNotFoundError, match="kicad-cli not found at .*no-such-kicad-cli.*KICAD_BIN"):
        cli.run("version")


def test_output(monkeypatch):
    """catches: kicad-cli's message lost, or its failure passing as success."""
    monkeypatch.setattr(cli.subprocess, "run", _Recorder(_Done(0, " out\n", "err \n")))
    assert cli.output("version") == "out\nerr"
    monkeypatch.setattr(cli.subprocess, "run", _Recorder(_Done(2, "", "bad board")))
    with pytest.raises(RuntimeError, match=r"kicad-cli pcb drc a failed \(2\): bad board"):
        cli.output("pcb", "drc", "a", "b")


def test_output_from_the_real_kicad_cli():
    assert cli.output("version")[:3] == "10."


# ----------------------------------------------------------------------------- cli: the worker launcher
def test_series(monkeypatch):
    """catches: the series misread from kicad-cli's version, or a missing kicad-cli raising."""
    for text, want in (("10.0.9\n", "10.0"), ("  9.0.3-rc1", "9.0"), ("garbage", ""), ("", "")):
        cli.series.cache_clear()
        monkeypatch.setattr(cli.subprocess, "run", _Recorder(_Done(0, text)))
        assert cli.series() == want, text
    cli.series.cache_clear()
    monkeypatch.setattr(cli.subprocess, "run", _Recorder(FileNotFoundError()))
    assert cli.series() == ""
    cli.series.cache_clear()


def test_python_launcher_arguments_and_env(monkeypatch):
    """catches: a worker started without the KiCad series its guard checks, a series the caller set
    overwritten, the caller's arguments or keywords changed, or the env not defaulting to ours."""
    monkeypatch.setattr(cli, "series", lambda: "10.0")
    rec = _Recorder(_Done(0))
    monkeypatch.setattr(cli.subprocess, "run", rec)
    monkeypatch.setenv("TW_TEST_MARK", "1")
    cli.python(["-X", "utf8", "w.py"], input="{}", timeout=9, cwd="/c")
    cmd, kw = rec.calls[0]
    assert cmd == [sys.executable, "-X", "utf8", "w.py"]
    assert kw["input"] == "{}" and kw["timeout"] == 9 and kw["cwd"] == "/c"
    assert kw["env"]["TW_TEST_MARK"] == "1" and kw["env"][cli.SERIES_VAR] == "10.0"
    assert cli.SERIES_VAR not in os.environ                     # ours is not changed
    given = {"A": "b", cli.SERIES_VAR: "9.0"}
    cli.python(["w.py"], env=given)
    assert rec.calls[1][1]["env"] == {"A": "b", cli.SERIES_VAR: "9.0"} and given == {"A": "b", cli.SERIES_VAR: "9.0"}
    monkeypatch.setattr(cli, "series", lambda: "")
    cli.python(["w.py"], env={"A": "b"})
    assert rec.calls[2][1]["env"] == {"A": "b"}                   # no kicad-cli: no series to check
    cli.python(["s.json", "r.json"], module="kicad_mcp.explore_core")
    cmd = rec.calls[3][0]
    assert cmd[:2] == [sys.executable, "-c"] and cmd[3:] == ["s.json", "r.json"]
    assert repr(cli.ROOT) in cmd[2] and "'kicad_mcp.explore_core'" in cmd[2] and "alter_sys=True" in cmd[2]


def test_kiguard_sees_the_series_the_launcher_sets(monkeypatch, work):
    """catches: the pcbnew workers' engine guard never firing because nothing set what it reads (a pcbnew
    of another KiCad series would then write a board kicad-cli reads differently)."""
    monkeypatch.setattr(cli, "series", lambda: "10.0")
    monkeypatch.delenv(cli.SERIES_VAR, raising=False)
    guard = ROOT / "kicad_mcp" / "_copper" / "pcb" / "workers"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import _kiguard\n"
            "class P:\n    @staticmethod\n    def Version(): return sys.argv[2]\n"
            "print(_kiguard.mismatch(P))")
    r = cli.python(["-c", code, str(guard), "9.0.4"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                   timeout=120, cwd=str(work))
    assert r.stdout.strip() == "pcbnew is KiCad 9.0 but kicad-cli is KiCad 10.0", r.stdout + r.stderr
    r = cli.python(["-c", code, str(guard), "10.0.9"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                   timeout=120, cwd=str(work))
    assert r.stdout.strip() == "None", r.stdout + r.stderr


def test_real_series():
    """catches: the series of this machine's kicad-cli not read (the guard would never fire)."""
    cli.series.cache_clear()
    assert cli.series() == "10.0"


def test_module_runs_without_pythonpath(work):
    """catches: a module worker that only starts when PYTHONPATH names this checkout (KiCad's Windows python
    ignores PYTHONPATH: every explore worker failed there)."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = cli.python([], env=env, module="site", capture_output=True, text=True, stdin=subprocess.DEVNULL,
                   timeout=120, cwd=str(work))
    assert r.returncode == 0, r.stderr
    first = r.stdout.split("[", 1)[1].split(",", 1)[0].strip()
    assert first == repr(cli.ROOT), r.stdout
    r = cli.python([], env=env, module="kicad_mcp.kicad.paths", capture_output=True, text=True,
                   stdin=subprocess.DEVNULL, timeout=300, cwd=str(work))
    assert r.returncode == 0, r.stderr[-1500:]
