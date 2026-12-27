"""Installing a PCM package from a .zip then uninstalling it leaves KiCad's settings and 3rd-party
folder exactly as they were; a bad package is refused before anything is written.

The PCM writes KiCad's global library tables and the user's 3rd-party folder: a half-install, a
zip entry escaping its folder ('../'), a library left in the global table after uninstall, or a
test touching the real user's KiCad config would all be hard to notice and hard to undo.
"""
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

from quality import properties as P

from kicad_mcp.lib import pcm as M

ALLOWED = (ValueError, KeyError, FileNotFoundError, PermissionError)


def _env(work):
    """Point the module at temp copies of KiCad's folders; return them and a restore function."""
    st, tp = Path(work) / "settings", Path(work) / "3rdparty"
    st.mkdir(exist_ok=True)
    tp.mkdir(exist_ok=True)
    (st / "kicad.json").write_text(json.dumps({"pcm": {"lib_auto_add": True, "lib_prefix": "PCM_", "repositories": [
        {"name": "KiCad official repository", "url": "https://repository.kicad.org/repository.json"}]}}))
    (st / "fp-lib-table").write_text('(fp_lib_table\n\t(version 7)\n\t(lib (name "A") (type "KiCad") (uri "x") '
                                     '(options "") (descr ""))\n)\n')
    (st / "sym-lib-table").write_text("(sym_lib_table\n\t(version 7)\n)\n")
    old = {k: os.environ.get(k) for k in ("KICAD_MCP_PCM_SETTINGS", "KICAD_MCP_PCM_3RDPARTY")}
    os.environ["KICAD_MCP_PCM_SETTINGS"], os.environ["KICAD_MCP_PCM_3RDPARTY"] = str(st), str(tp)

    def restore():
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return st, tp, restore


def _snap(*dirs):
    return {f.relative_to(d.parent).as_posix(): f.read_bytes() for d in dirs for f in sorted(d.rglob("*")) if f.is_file()}


def _meta(ident="com.example.parts", type="library", kicad="8.0", kmax=None, **kw):
    v = {"version": "1.2.0", "status": "stable", "kicad_version": kicad}
    if kmax:
        v["kicad_version_max"] = kmax
    m = {"$schema": "https://go.kicad.org/pcm/schemas/v1", "name": "Example", "description": "Example parts",
         "description_full": "x", "identifier": ident, "type": type, "author": {"name": "A"},
         "license": "MIT", "resources": {}, "versions": [v]}
    m.update(kw)
    return m


def _zip(path, meta, files):
    with zipfile.ZipFile(path, "w") as z:
        if meta is not None:
            z.writestr("metadata.json", meta if isinstance(meta, str) else json.dumps(meta))
        for n, data in files.items():
            z.writestr(n, data)
    return str(path)


def _gen_pkg(rng):
    """A library or plugin package with 0-3 footprint libs, 0-2 symbol libs and some extras."""
    files = {}
    for i in range(rng.randint(0, 3)):
        files[f"footprints/L{i}.pretty/F{i}.kicad_mod"] = "(footprint x)"
    for i in range(rng.randint(0, 2)):
        files[f"symbols/S{i}.kicad_sym"] = "(kicad_symbol_lib)"
    if rng.random() < 0.5:
        files["3dmodels/m.step"] = "solid"
    if rng.random() < 0.5:
        files["plugins/__init__.py"] = "# plugin"
    files["README.md"] = "ignored by KiCad"
    return {"type": rng.choice(["library", "plugin"]), "files": files, "id": rng.choice(["com.a.b", "org.x-y.z9"])}


def test_install_then_uninstall_restores_everything(work):
    """Catches: libraries missing from (or left in) the global tables, files left in 3rdparty,
    the installed list out of step, libraries registered for a plugin package."""
    st, tp, restore = _env(work)
    try:
        assert M.paths() == {"settings": st, "third_party": tp}
        n = [0]

        def check(case):
            n[0] += 1
            before = _snap(st, tp)
            z = _zip(Path(work) / f"p{n[0]}.zip", _meta(case["id"], case["type"]), case["files"])
            r = M.pcm_install_from_zip(z)
            got = M.pcm_list_installed()
            assert [(e["id"], e["version"]) for e in got] == [(case["id"], "1.2.0")], got
            clean = case["id"].replace(".", "_")
            for name in case["files"]:
                top, _, rest = name.partition("/")
                if top in M.FOLDERS:
                    assert (tp / M.FOLDERS[top] / clean / rest).is_file(), f"{name} not extracted"
            assert not (tp / "README.md").exists()
            fp_tab, sym_tab = (st / "fp-lib-table").read_text(), (st / "sym-lib-table").read_text()
            want_fp = {Path(n).parts[1][:-len(".pretty")] for n in case["files"] if n.startswith("footprints/")}
            want_sym = {Path(n).stem for n in case["files"] if n.startswith("symbols/")}
            if case["type"] != "library":
                want_fp, want_sym = set(), set()
            for lib in want_fp:
                assert f'(name "PCM_{lib}")' in fp_tab and f"${{KICAD10_3RD_PARTY}}/footprints/{clean}/{lib}.pretty" in fp_tab
            for lib in want_sym:
                assert f'(name "PCM_{lib}")' in sym_tab
            assert sorted(r["libs"]) == sorted([f"PCM_{x}" for x in want_fp | want_sym]), r
            assert '(name "A")' in fp_tab
            M.pcm_uninstall(case["id"])
            assert M.pcm_list_installed() == []
            after = _snap(st, tp)
            after.pop("settings/installed_packages.json", None)
            before.pop("settings/installed_packages.json", None)
            assert after == before, f"uninstall left {set(after) ^ set(before)} or changed tables"
            assert not [d for d in tp.rglob(clean)], "package folders left behind"
            return True

        P.for_all(_gen_pkg, check, seeds=range(10))
    finally:
        restore()


BAD = [
    ("no metadata", None, {}),
    ("bad json", "{nope", {}),
    ("bad id", _meta("1bad"), {}),
    ("bad type", _meta(type="game"), {}),
    ("missing license", {k: v for k, v in _meta().items() if k != "license"}, {}),
    ("future kicad", _meta(kicad="11.0"), {}),
    ("old only", _meta(kicad="6.0", kmax="7.0"), {}),
    ("escape", _meta(), {"footprints/../../evil.txt": "x", "footprints/L.pretty/a.kicad_mod": "(footprint a)"}),
    ("absolute", _meta(), {"symbols//abs.kicad_sym": "x", "symbols/C:/x.kicad_sym": "x"}),
]


def test_bad_packages_refused_nothing_written(work):
    """Catches: extracting before validating, a '../' entry escaping the 3rd-party folder, a
    package for another KiCad accepted, installing the same package twice."""
    st, tp, restore = _env(work)
    try:
        before = _snap(st, tp)
        for i, (what, meta, files) in enumerate(BAD):
            z = _zip(Path(work) / f"bad{i}.zip", meta, files)
            try:
                M.pcm_install_from_zip(z)
            except ALLOWED:
                pass
            else:
                raise AssertionError(f"{what}: accepted")
            assert _snap(st, tp) == before, f"{what}: wrote files"
            assert not (Path(work) / "evil.txt").exists()
        z = _zip(Path(work) / "ok.zip", _meta(), {"symbols/S.kicad_sym": "(kicad_symbol_lib)"})
        M.pcm_install_from_zip(z)
        mid = _snap(st, tp)
        try:
            M.pcm_install_from_zip(z)
        except ValueError as e:
            assert "already installed" in str(e)
        else:
            raise AssertionError("installed twice")
        assert _snap(st, tp) == mid
        for bad in ("com.nope", ""):
            try:
                M.pcm_uninstall(bad)
            except ALLOWED:
                pass
            else:
                raise AssertionError(f"uninstalled {bad!r}")
        assert _snap(st, tp) == mid
    finally:
        restore()


def test_repositories_and_search_gate(work):
    """Catches: repositories not read from kicad.json; pcm_search reaching the network without
    allow_network=True."""
    st, tp, restore = _env(work)
    try:
        assert M.pcm_repositories() == [{"name": "KiCad official repository",
                                         "url": "https://repository.kicad.org/repository.json"}]
        for kw in ({}, {"allow_network": False}, {"allow_network": "yes"}):
            try:
                M.pcm_search("logo", **kw)
            except PermissionError as e:
                assert "allow_network" in str(e)
            else:
                raise AssertionError(f"searched with {kw}")
    finally:
        restore()
